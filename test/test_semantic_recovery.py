"""Real-source replay and new counterexamples; simulated dispatch tests are NOT LLM quality."""
import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from initiative_store import open_store, import_snapshot, metrics, add_initiative, add_detail, add_followup, _put, context_anchor
from semantic_batch import batch_request, recover_batch
from semantic_contract import Detail, validate
from semantic_resolution import followup_request, recover_followups
from semantic_pilot import recover_original, run, NOVEL, SPECIMENS, ACTOR

ROOT=Path(__file__).resolve().parents[1]
ORIGINAL=ROOT/'docs/corpus_review_evidence/semantic_pilot/BankAI_Semantic_Pilot_Results.zip'
REVIEWER='Developer review, not autonomous model or independent Gold'

def ev(req,fid):
    p=next(p for p in req['packets'] if p['fact']['id']==fid)
    return [dict(ref=k,quote=req['refs'][k]['text']) for k in p['refs'].values() if req['refs'][k]['type']=='anchor']
def context(req,fid,needle):
    p=next(p for p in req['packets'] if p['fact']['id']==fid)
    hits=[k for k in p['refs'].values() if req['refs'][k]['type']=='block' and req['refs'][k]['text'].count(needle)==1]
    if len(hits)!=1:raise AssertionError((needle,hits))
    return dict(ref=hits[0],quote=needle)
def new(req,fid,initiative,statement,*,kind='DEPLOYMENT',feature=None,extra=(),**detail):
    return dict(fact_id=fid,action='NEW_DETAIL',reason='Developer reviewed the source claim.',evidence=ev(req,fid)+list(extra),initiative=initiative,feature=feature,detail=dict(kind=kind,modality='OBSERVED',statement=statement,**detail))
def ident(req,fid,name,scope,extra=()):
    return dict(name=name,scope=scope,reason='Source scope reviewed.',evidence=ev(req,fid)+list(extra))
def apply(db,r,ds):return recover_batch(db,r,dict(request_id=r['request_id'],decisions=ds),reviewer=REVIEWER)

class RecoveryRealSources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.base=Path(cls.tmp.name)/'base.sqlite'
        with closing(open_store(cls.base)) as db:import_snapshot(db,ROOT)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def setUp(self):
        self.db=open_store()
        with closing(sqlite3.connect(self.base)) as src:src.backup(self.db)
    def tearDown(self):self.db.close()
    def test_original_paid_receipt_rejected_then_reviewed_recovery(self):
        r=recover_original(self.db,ROOT,ORIGINAL)
        self.assertIn('scope',r['original_rejection']);self.assertIn('event_start',r['original_rejection'])
        self.assertEqual(len(r['applied']),6);self.assertEqual(metrics(self.db)['details'],4);self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],4)
        rows=[dict(x) for x in self.db.execute("SELECT * FROM detail WHERE measurement_basis='CUMULATIVE'")]
        self.assertEqual(len(rows),2);self.assertTrue(all(x['event_start'] is None and x['observation_end'] is None for x in rows));self.assertIsNone(next(x for x in rows if '3.2' in x['value'])['metric_definition'])
        rows=[dict(x) for x in self.db.execute("SELECT * FROM detail WHERE measurement_basis='PERIOD'")];self.assertEqual(len(rows),4);self.assertTrue(all(x['measurement_start']=='2023-10-01' and x['event_start'] is None for x in rows))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM followup').fetchone()[0],0)
    def test_novel_flex_duplicate_and_safe_suffix_recovery(self):
        a,b,c=NOVEL[1][:3];r=batch_request(self.db,[a,b,c]);extra=context(r,a,'in the fourth quarter we launched Flex Loan')
        first=new(r,a,ident(r,a,'Flex Loan','DIGITAL'), 'Flex Loan launched in Q4 2022.',extra=[extra],event_start='2022-10-01',event_end='2022-12-31')
        bad=dict(fact_id=b,action='SAME_EVENT',reason='Repeated launch',evidence=ev(r,b),existing_detail_id='local:missing')
        third=new(r,c,ident(r,c,'Consumer mobile app','DIGITAL'),'New consumer mobile app rollout.')
        ds=[first,bad,third];o=apply(self.db,r,ds);self.assertEqual([x['status'] for x in o],['APPLIED','QUARANTINED','BLOCKED_BY_PRIOR_FACT']);self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],1)
        self.assertEqual(apply(self.db,r,ds),o) # no repeated writes
        did=o[0]['parts'][0]['detail_id'];rr=batch_request(self.db,[b,c]);extra2=context(rr,b,'In the fourth quarter of 2022, we launched Flex Loan')
        dup=dict(fact_id=b,action='SAME_EVENT',reason='2023 annual report explicitly repeats Q4 2022 launch, not a second launch.',evidence=ev(rr,b)+[extra2],existing_detail_id=did)
        second=new(rr,c,ident(rr,c,'Consumer mobile app','DIGITAL'),'New consumer mobile app rollout.')
        self.assertTrue(all(x['status']=='APPLIED' for x in apply(self.db,rr,[dup,second])))
        self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],2);self.assertEqual(self.db.execute('SELECT COUNT(DISTINCT fact_id) FROM detail_evidence WHERE detail_id=?',(did,)).fetchone()[0],2)
    def test_novel_avvance_scope_and_features(self):
        a,b,c,d,e,f=NOVEL[0];r=batch_request(self.db,[a,b,c,d,e,f]);
        i=ident(r,a,'Avvance','DIGITAL');first=new(r,a,i,'Embedded point-of-sale lending solution launched October 24, 2023.',event_start='2023-10-24',event_end='2023-10-24')
        feature=dict(name='Developer portal integration',reason='Partner integration is a specific function.',evidence=ev(r,b));second=new(r,b,dict(existing_id='local:'+a),'Partner developer portal offers API-based integration.',kind='CAPABILITY',feature=feature,population='partner institutions')
        # Same API feature discussed in same release, not a new deployment; defer narrow ambiguous raw span.
        third=dict(fact_id=c,action='DEFER',reason='Short API fragment needs event/claim disambiguation, not new product.',evidence=ev(r,c))
        ctx=context(r,d,'dedicated merchant portal with all the Avvance functionalities');fourth=new(r,d,dict(existing_id='local:'+a),'Dedicated merchant portal is available.',feature=dict(name='Merchant portal',reason='Distinct merchant-facing functionality.',evidence=ev(r,d)+[ctx]),extra=[ctx],population='merchants')
        fifth=new(r,e,ident(r,e,'AI-assisted software development','AI'),'Engineers use AI tools to write/review code and automate processes.',kind='ADOPTION',population='engineers')
        sixth=dict(fact_id=f,action='OUT_OF_SCOPE',reason='General technology risk and expense, no specific initiative.',evidence=ev(r,f))
        out=apply(self.db,r,[first,second,third,fourth,fifth,sixth]);self.assertTrue(all(x['status']=='APPLIED' for x in out),out)
        self.assertEqual(metrics(self.db,scope='DIGITAL')['initiatives'],1);self.assertEqual(metrics(self.db)['initiatives'],1)
        iid=self.db.execute("SELECT id FROM initiative WHERE name='Avvance'").fetchone()[0];self.assertEqual(self.db.execute('SELECT COUNT(*) FROM feature WHERE initiative_id=?',(iid,)).fetchone()[0],2)
        self.assertEqual(followup_request(self.db,iid)['pairs'],[]) # sibling feature scopes cannot be assigned to whole-product launch
        self.assertEqual(metrics(self.db,scope='DIGITAL')['details'],3)
    def test_unknown_dispatch_never_repeated(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'trial';calls=[]
            def interrupt(*args):calls.append(1);raise KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):run(ROOT,out,ORIGINAL,'gpt-6-luna',2,interrupt)
            self.assertTrue((out/'requests/02.json').is_file());self.assertFalse((out/'receipts/02.json').exists())
            result=run(ROOT,out,ORIGINAL,'gpt-6-luna',2,lambda *a:self.fail('Unknown dispatch was repeated'))
            self.assertTrue(result.is_file());self.assertEqual(len(calls),1);self.assertEqual(json.loads((out/'summary.json').read_text())['status'],'UNKNOWN_DISPATCH')
    def test_completed_receipt_reused_after_interruption(self):
        # Simulated response deliberately uses simple dispositions for transport test only.
        import semantic_pilot
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'trial';calls=[];real=semantic_pilot.recover_batch
            def dispatch(model,instructions,payload,max_tokens):
                calls.append(1);r=payload
                d=[dict(fact_id=f,action='DEFER',reason='Transport simulation only.',evidence=ev(r,f)) for f in r['fact_ids']]
                return dict(status='completed',raw=json.dumps(dict(request_id=r['request_id'],decisions=d)),provider_response_id='simulated-not-paid',reported_model=model,usage={'input_tokens':1,'output_tokens':1,'total_tokens':2},seconds=0)
            def interrupted(db,req,resp,*,reviewer):
                if reviewer==ACTOR:raise KeyboardInterrupt
                return real(db,req,resp,reviewer=reviewer)
            with patch.object(semantic_pilot,'recover_batch',interrupted):
                with self.assertRaises(KeyboardInterrupt):run(ROOT,out,ORIGINAL,'gpt-6-luna',2,dispatch)
            self.assertTrue((out/'receipts/02.json').is_file())
            run(ROOT,out,ORIGINAL,'gpt-6-luna',2,lambda *a:self.fail('Completed receipt was repeated'))
            self.assertEqual(len(calls),1);summary=json.loads((out/'summary.json').read_text());self.assertEqual(summary['status'],'BUDGET_LIMIT_REACHED');self.assertEqual(len(summary['attempts']),2)

class ContractAndChronology(unittest.TestCase):
    def test_wrong_fields_and_dates(self):
        for changes in (dict(event_start='2024'),dict(observation_start='2025-02-30',observation_end='2025-02-30'),dict(measurement_start='2025-12-31',measurement_end='2025-01-01'),dict(kind='invented'),dict(value=12),dict(typo='field')):
            with self.subTest(changes=changes),self.assertRaises(ValueError):Detail.model_validate(dict(dict(kind='ADOPTION',modality='OBSERVED',statement='x'),**changes))
    def test_cumulative_overlap_and_scope_counterexamples(self):
        # Synthetic source rows: explicit cutoffs and populations are invented ONLY
        # for this deterministic invariant test, not research or provider inputs.
        for mismatch in (None,'metric_definition','unit','population','measurement_origin','observation','feature'):
            with self.subTest(mismatch=mismatch),closing(open_store()) as db:
                aids=[]
                for n,day in enumerate(('2024-06-30','2025-06-30')):
                    doc=f'doc{n}';fid=f'fact{n}';text=f'As of {day}, Atlas customer interactions since launch total {n+1} million.'
                    _put(db,'document',dict(id=doc,issuer='Unseen_Bank',path=doc));_put(db,'source_block',dict(document_id=doc,block_id='b',block_sha=__import__('hashlib').sha256(text.encode()).hexdigest(),ordinal=0,page=1,kind='paragraph',parent_id=None,bbox=None,locator='p1',text=text));aid=context_anchor(db,doc,'b',0,len(text));aids.append(aid)
                    _put(db,'raw_fact',dict(id=fid,issuer='Unseen_Bank',payload=json.dumps(dict(kind='ADOPTION',modality='OBSERVED')),raw_identity_id=None));_put(db,'fact_anchor',dict(fact_id=fid,anchor_id=aid))
                add_initiative(db,'i','Unseen_Bank','Atlas','AI',actor=REVIEWER,reason='Synthetic fixture',evidence=aids)
                if mismatch=='feature':
                    from initiative_store import add_feature
                    add_feature(db,'feat','i','Other function',actor=REVIEWER,reason='Fixture',evidence=[aids[1]])
                for n,day in enumerate(('2024-06-30','2025-06-30')):
                    kw=dict(metric='interactions',metric_definition='Customer interactions since launch',unit='count',population='customers',measurement_basis='CUMULATIVE',measurement_origin='since launch',measurement_start='2023-01-01',measurement_end=day,observation_start=day,observation_end=day,value=str((n+1)*1000000))
                    if n and mismatch in ('metric_definition','unit','population','measurement_origin'):kw[mismatch]='different'
                    if n and mismatch=='observation':kw.update(observation_start=None,observation_end=None)
                    if n and mismatch=='feature':kw['feature_id']='feat'
                    add_detail(db,f'd{n}','i','ADOPTION','OBSERVED','Synthetic measurement',[f'fact{n}'],actor=REVIEWER,reason='fixture',evidence=[aids[n]],**kw)
                if mismatch:
                    with self.assertRaises(ValueError):add_followup(db,'d0','d1','REPORTED_METRIC_SERIES',actor=REVIEWER,reason='fixture',evidence=aids,time_basis='OBSERVATION_INTERVAL')
                    self.assertEqual(metrics(db)['followed_details'],0)
                else:
                    add_followup(db,'d0','d1','REPORTED_METRIC_SERIES',actor=REVIEWER,reason='fixture',evidence=aids,time_basis='OBSERVATION_INTERVAL');self.assertEqual(metrics(db)['followed_details'],1)

if __name__=='__main__':unittest.main()
