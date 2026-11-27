"""Real USB receipts and source blocks; all new LLM outputs are test fixtures."""
import json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from initiative_store import open_store,import_snapshot,metrics
from semantic_resolution import digest,canonical
import semantic_corpus as c
ROOT=Path(__file__).resolve().parents[1]

class Advance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=open_store();cls.imp=import_snapshot(cls.db,ROOT);cls.base=open_store();cls.db.backup(cls.base)
        hist,_=c.history(ROOT,cls.db);_,reads=c.p.history(ROOT);ids,prior,qs,gaps=c.plan(cls.db,c.BANK,reads[c.BANK]);cls.saved,cls.records=c.append_history(ROOT,hist,ROOT/c.EVIDENCE/c.USB_RESULT,c.USB_SHA)
        cls.rb,cls.gb,scanned=c.replay_usb_reading(cls.db,qs,gaps,prior,cls.saved,cls.records);cls.cards=[x for r in cls.rb+cls.gb for x in r['cards']];cls.extra=c.nearby_blocks(cls.db,cls.cards)-scanned
    @classmethod
    def tearDownClass(cls):cls.db.close();cls.base.close()
    def store(self):
        db=open_store();self.base.backup(db);return db
    def test_source_gap_and_next_bank_plan(self):
        self.assertEqual(len(self.extra),19)
        qs=c.s.gap_requests(self.db,c.BANK,extra_blocks=self.extra,only_extra=True)
        self.assertEqual(len(qs),1)
        text=' '.join(x['text'] for q in qs for x in q['payload']['blocks']);self.assertIn('2.5 million',text);self.assertIn('contact center agents',text)
        ids,prior,qs,gaps=c.plan(self.db,'Citi',None);self.assertEqual((len(ids),len(qs),len(gaps)),(305,51,9))
        self.assertEqual(c.p.old.wire_for(c.b.flat_identity_request(self.db,self.cards,wide=True),'fixture')['max_output_tokens'],32000)
    def test_annual_status_source_positive_and_negatives(self):
        cards=self.cards;assign=self.saved['identity'];all_groups=[g for r in self.saved['dedup_batches'] for g in r['groups']]
        with open_store() as db:
            self.db.backup(db)
            # Original paid grouping, not a new model outcome.
            c.s.apply_grouping(db,dict(binding=dict(cards=cards),issuer=c.BANK),dict(groups=all_groups,uncertain=[x['slot'] for x in assign['dispositions'] if x['status']!='IDENTIFIED']))
            iid=db.execute("SELECT id FROM initiative WHERE name='AI for developer productivity'").fetchone()[0]
            q=c.s.report_track_request(db,c.BANK,[iid]);rows=q['payload']['details']
            a=next(x['slot'] for x in rows if x['detail']['modality']=='PROSPECTIVE')
            b=next(x['slot'] for x in rows if x['detail']['kind']=='OPERATIONAL_VALUE')
            link=dict(earlier=a,later=b,kind='REPORTED_BENEFIT',time_basis='ANNUAL_STATUS_SEQUENCE',reason='Later report discloses an actual benefit for developer productivity; exact dates and causal impact not inferred.',population_relation='SAME',population_reason='Developer productivity and the bank’s engineers writing and reviewing code describe the same internal code work.',earlier_population_quote='developer productivity',later_population_quote='our engineers can',scope_reason='Both concern internal code work; later code-review assistant reports a concrete benefit.',earlier_scope_quote='increase developer productivity with faster code development and',later_scope_quote='assistant reduces review time by 75%')
            def apply(x):return c.s.apply_tracking(db,q,dict(links=[x],no_link=[]))['links'][0]
            self.assertEqual(apply(dict(link,earlier_scope_quote='made-up quote'))['status'],'QUARANTINED')
            self.assertEqual(apply(dict(link,population_relation=None,population_reason=None,earlier_population_quote=None,later_population_quote=None))['status'],'QUARANTINED')
            self.assertEqual(apply(dict(link,earlier=b,later=a))['status'],'QUARANTINED')
            self.assertEqual(apply(dict(link,kind='REPORTED_METRIC_SERIES'))['status'],'QUARANTINED')
            result=apply(link);self.assertEqual(result['status'],'LINKED',result)
            self.assertEqual(metrics(db,issuer=c.BANK)['followed_details'],1)
    def test_usb_resume_and_citi_fixture(self):
        calls=[];seq=[r['provider'] for _,q,r in self.records if q['request']['stage']=='IDENTITY_FLAT'][0]
        def send(wire):
            v=json.loads(wire['input']);stage=wire['text']['format']['name'].removeprefix('bankai_source_');calls.append(stage)
            if stage=='read_bound':
                # Test control flow, not relevance. Keep one exact source to allow downstream stages.
                rows=[]
                for x in v['cards']:
                    a=x['original'][0];q=dict(ref=a['ref'],quote=a['text']);claims=[]
                    if calls.count('read_bound')==1 and x['slot']==1:
                        detail={k:None for k in c.s.BoundDetail.model_fields};detail.update(kind='CAPABILITY',modality='OBSERVED',statement=a['text']);claims=[dict(scope='DIGITAL',initiative='Fixture only',feature=None,reason='test fixture',scope_support=[q],claim_support=[q],context=[],detail=detail)]
                    rows.append(dict(slot=x['slot'],disposition='KEEP' if claims else 'EXCLUDE',reason='fixture only',basis=[q],claims=claims))
                response=dict(readings=rows)
            elif stage=='gap_scan':response=dict(blocks=[dict(slot=x['slot'],claims=[]) for x in v['blocks']])
            elif stage=='identity_flat':
                if v['bank']==c.BANK:response=json.loads(seq['raw'])
                else:response=dict(assignments=[dict(slot=x['slot'],status='IDENTIFIED',initiative='Fixture only',feature=None,reason='fixture only') for x in v['claims']])
            elif stage=='dedup':response=dict(duplicates=[],distinct=[x['slot'] for x in v['claims']],uncertain=[])
            elif stage=='track_report':response=dict(links=[],no_link=[dict(slot=x['slot'],reason='fixture only') for x in v['details']])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='advance-fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        with tempfile.TemporaryDirectory() as td, patch.object(c,'import_snapshot',return_value=self.imp):
            u=c.run(ROOT,Path(td)/c.USB_NEXT,'fixture',send,cap=24,next_version=True,db_factory=self.store)
            with zipfile.ZipFile(u) as z:r=json.loads(z.read('summary.json'))
            self.assertEqual(r['status'],'PROPOSALS_PROCESSED_NOT_APPROVED',r.get('error'));self.assertEqual(r['neighbor_scan']['block_count'],19);self.assertNotIn('read_bound',calls)
            self.assertEqual(c.run(ROOT,Path(td)/c.USB_NEXT,'fixture',send,cap=24,next_version=True,db_factory=self.store),u)
            n=len(calls);v=c.run(ROOT,Path(td)/c.CITI_NEXT,'fixture',send,cap=100,bank='Citi',next_version=True,prior_extra=u,db_factory=self.store)
            with zipfile.ZipFile(v) as z:r=json.loads(z.read('summary.json'))
            self.assertEqual(calls[n:n+51],['read_bound']*51);self.assertEqual(r['bank_fact_count'],305);self.assertEqual(r['status'],'PROPOSALS_PROCESSED_NOT_APPROVED',r.get('error'))
if __name__=='__main__':unittest.main()
