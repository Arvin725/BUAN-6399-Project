"""Tests from immutable paid evidence; injected responses never claim model quality."""
import json,tempfile,unittest,zipfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from initiative_store import open_store,import_snapshot
import semantic_intake as s
import semantic_bank as b
import semantic_bank_pilot as p
from semantic_resolution import digest,canonical
ROOT=Path(__file__).resolve().parents[1]
class BankIntegrated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=open_store();cls.imp=import_snapshot(cls.db,ROOT)
        cls.hist,cls.ids,cls.replayed=p.reviewed_bank_history(ROOT,cls.db)
        cls.prior,cls.retry,cls.qs,cls.audit=p.source_bound_plan(cls.db,cls.replayed)
        cls.history,cls.readings=p.recover_paid_bound_history(ROOT,cls.db,cls.hist,cls.ids,cls.prior,cls.retry,cls.qs)
        cls.cards=[c for r in cls.readings for c in r['cards']]
    @classmethod
    def tearDownClass(cls):cls.db.close()
    def store(self):
        db=open_store();self.db.backup(db);return db
    def test_actual_paid_history_and_source_recovery(self):
        self.assertEqual(len(self.history),46);self.assertEqual(len(self.cards),99)
        self.assertEqual(Counter(x['status'] for r in self.readings for x in r['dispositions']),{'KEEP':98,'EXCLUDE':66,'UNCERTAIN':1})
        self.assertEqual(sum(x['status']=='RECOVERED_SOURCE_PROPOSAL' for r in self.readings for x in r.get('recovery_audit',[])),20)
        self.assertEqual(len([x for x in self.cards if x.get('original_value_missing')]),1)
        self.assertEqual(p.sha_file(ROOT/p.old.EVIDENCE/p.BOUND_RESULT),p.BOUND_SHA)
    def test_unrelated_context_not_recovered(self):
        q=self.qs[0];c=q['payload']['cards'][0];f=q['binding']['source_facts'][0]
        block_ids={s._lookup(q['binding']['refs'],x)['block_id'] for x in f['original_refs']}
        ref=next(x for x in c['context'] if s._lookup(q['binding']['refs'],x['ref'])['block_id'] not in block_ids and x['text'].strip())
        raw=dict(readings=[dict(slot=c['slot'],disposition='EXCLUDE',reason='negative fixture',basis=[dict(ref=ref['ref'],quote=ref['text'])],claims=[])])
        with self.store() as db:
            r=s.recover_bound_context(db,q,raw);self.assertEqual(r['dispositions'][0]['status'],'QUARANTINED')
            self.assertEqual(r['recovery_audit'][0]['status'],'STILL_UNRESOLVED')
    def test_flat_conflicts_local_and_numeric_gap(self):
        cards=[dict(scope='AI'),dict(scope='AI'),dict(scope='AI'),dict(scope='AI',original_value_missing=True),dict(scope='DIGITAL')]
        def row(n,name='Program'):return dict(slot=n,status='IDENTIFIED',initiative=name,feature=None,reason='fixture')
        r=b.flat_identities(cards,dict(assignments=[row(1),row(2),row(2,'Other'),row(3),row(4),row(5,'Digital program')]))
        self.assertEqual([x['status'] for x in r['dispositions']],['IDENTIFIED','UNRESOLVED','IDENTIFIED','CONTEXT_ONLY','IDENTIFIED'])
        self.assertEqual(b.members(r['groups'][0]),[1,3]);self.assertEqual(b.members(r['groups'][1]),[5])
    def test_actual_prior_projection_replay(self):
        # Replaying already-paid output, not invoking the model.
        calls=[]
        with zipfile.ZipFile(ROOT/p.old.EVIDENCE/p.BOUND_RESULT) as z:
            records=[(json.loads(z.read(f'requests/{i:02}.json')),json.loads(z.read(f'receipts/{i:02}.json'))) for i in range(1,14)]
            saved=json.loads(z.read('summary.json'))
        def send(wire):
            q,r=records[len(calls)];self.assertEqual(digest(wire),q['request_sha256']);calls.append(q['request']['stage']);return r['provider']
        with tempfile.TemporaryDirectory() as td:
            with patch.object(p,'import_snapshot',return_value=self.imp):
                result=p.run_source_bound(ROOT,Path(td)/p.REVIEW_OUT,'gpt-6-luna',send,cap=20,db_factory=self.store)
            with zipfile.ZipFile(result) as z:r=json.loads(z.read('summary.json'))
        self.assertEqual(len(calls),13);self.assertEqual(r['metrics_provisional'],saved['metrics_provisional']);self.assertEqual(r['projection']['followup'],saved['projection']['followup']);self.assertEqual(r['status'],saved['status'])
    def test_gap_discovery_and_qualitative_usage(self):
        # Real source, developer-designed answer fixture, not a paid discovery.
        from initiative_store import metrics
        with self.store() as db:
            qs=s.gap_requests(db,'Wells_Fargo');self.assertEqual(sum(len(q['payload']['blocks']) for q in qs),118)
            q,block=next((q,x) for q in qs for x in q['payload']['blocks'] if 'nearly 600 million autonomous' in x['text'])
            quote='our virtual assistant Fargo, which handled nearly 600 million autonomous customer interactions in 2025'
            scope='AI models are embedded in our risk and marketing analytics, our relationship management systems providing client insights, and our virtual assistant Fargo'
            detail=dict(kind='ADOPTION',modality='OBSERVED',statement='Fargo handled nearly 600 million autonomous customer interactions in 2025.',event_when=None,measurement_start='2025',measurement_end='2025',observation_when=None,measurement_basis='PERIOD',cumulative_since=None,period_grain='YEAR',population='Customers',metric='Autonomous customer interactions',metric_definition='Autonomous customer interactions handled by Fargo',unit='interactions',value='nearly 600 million')
            claim=dict(scope='AI',initiative='Fargo',feature=None,reason='actual source fixture',claim_quote=quote,scope_quotes=[scope],detail=detail)
            response=dict(blocks=[dict(slot=x['slot'],claims=[claim] if x['slot']==block['slot'] else []) for x in q['payload']['blocks']])
            r=s.apply_gap_scan(db,q,response);self.assertEqual(len(r['cards']),1,str(r['rejected']));gap=r['cards'][0];self.assertTrue(gap['supplemental'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM raw_fact').fetchone()[0],1022)
            # A covered quote must not become a new fact.
            duplicate=dict(claim,claim_quote=block['covered'][0]);r2=s.apply_gap_scan(db,q,dict(blocks=[dict(slot=x['slot'],claims=[duplicate] if x['slot']==block['slot'] else []) for x in q['payload']['blocks']]))
            self.assertEqual(len(r2['cards']),0);self.assertTrue(r2['rejected'])
            earlier=next(c for c in self.cards if c['fact_id']=='r2f_314a1be78cd3bc3d5166');cards=[earlier,gap]
            grouped=dict(groups=[dict(name='Fargo',reason='actual source fixture',features=[dict(name=None,details=[dict(members=[1],reason='launch'),dict(members=[2],reason='later use')])])],uncertain=[])
            gr=s.apply_grouping(db,dict(binding=dict(cards=cards),issuer='Wells_Fargo'),grouped);self.assertTrue(all(x['status']=='GROUPED' for x in gr['dispositions']),gr)
            tr=s.track_request(db,'Wells_Fargo',rich_context=True);slots={x['detail']['kind']:x['slot'] for x in tr['payload']['details']};a,b=slots['DEPLOYMENT'],slots['ADOPTION']
            link=dict(earlier=a,later=b,kind='OBSERVED_USAGE',time_basis='DISCLOSED_PROGRESS',reason='actual source fixture: later disclosed customer use after April 2023 introduction, no quantitative comparison',population_relation='SAME',population_reason='The introduction paragraph explicitly describes consumers using Fargo and the later paragraph identifies customer interactions.',earlier_population_quote='Consumers interacted over 21 million times last year with Fargo',later_population_quote='customer interactions in 2025')
            invalid=dict(link,earlier_population_quote='fabricated population evidence');reject=s.apply_tracking(db,tr,dict(links=[invalid],no_link=[]));self.assertEqual(reject['links'][0]['status'],'QUARANTINED')
            v=s.apply_tracking(db,tr,dict(links=[link],no_link=[]));self.assertEqual(v['links'][0]['status'],'LINKED',v);self.assertEqual(metrics(db,issuer='Wells_Fargo')['followed_details'],1)
            bad_series=dict(link,kind='REPORTED_METRIC_SERIES',time_basis='OBSERVATION_INTERVAL');self.assertEqual(s.apply_tracking(db,tr,dict(links=[bad_series],no_link=[]))['links'][0]['status'],'QUARANTINED')
    def test_new_run_reuses_all_paid_reads(self):
        calls=[]
        def send(wire):
            v=json.loads(wire['input']);stage=wire['text']['format']['name'].removeprefix('bankai_source_');calls.append(stage)
            if stage=='gap_scan':response=dict(blocks=[dict(slot=x['slot'],claims=[]) for x in v['blocks']])
            elif stage=='identity_flat':
                response=dict(assignments=[dict(slot=x['slot'],status='IDENTIFIED' if x['scope']!='UNVERIFIED' else 'UNCERTAIN',initiative='Fixture '+str(x['slot']) if x['scope']!='UNVERIFIED' else None,feature=None,reason='simulated only') for x in v['claims']])
            elif stage=='dedup':response=dict(duplicates=[],distinct=[x['slot'] for x in v['claims']],uncertain=[])
            elif stage=='track':response=dict(links=[],no_link=[dict(slot=x['slot'],reason='simulated only') for x in v['details']])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='bank-integrated-fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/p.RECOVERED_OUT
            with patch.object(p,'import_snapshot',return_value=self.imp):
                result=p.run_source_bound(ROOT,out,'fixture',send,cap=14,db_factory=self.store,recover_paid=True)
                self.assertEqual(p.run_source_bound(ROOT,out,'fixture',send,cap=14,db_factory=self.store,recover_paid=True),result)
            with zipfile.ZipFile(result) as z:self.assertIsNone(z.testzip());r=json.loads(z.read('summary.json'))
        self.assertEqual(calls[:5],['gap_scan']*5);self.assertEqual(calls[5],'identity_flat');self.assertNotIn('read_bound',calls);self.assertIn('dedup',calls);self.assertIn('track',calls)
        self.assertEqual(len(r['history']),46);self.assertEqual(sum(len(r['dispositions']) for r in r['read_batches']),165);self.assertEqual(r['status'],'PARTIAL_PROPOSALS')
        self.assertNotEqual(r['identity']['dispositions'][next(i for i,c in enumerate(self.cards) if c.get('original_value_missing'))]['status'],'IDENTIFIED')
if __name__=='__main__':unittest.main()
