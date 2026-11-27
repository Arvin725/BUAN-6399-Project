"""Replay actual paid history and exercise source-bound decisions with fixtures."""
import json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from initiative_store import open_store,import_snapshot
import semantic_intake as s
import semantic_bank_pilot as p
ROOT=Path(__file__).resolve().parents[1]
class SourceBound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=open_store();cls.imp=import_snapshot(cls.db,ROOT)
        cls.hist,cls.ids,cls.replayed=p.reviewed_bank_history(ROOT,cls.db)
        cls.keep,cls.retry,cls.qs,cls.audit=p.source_bound_plan(cls.db,cls.replayed)
    @classmethod
    def tearDownClass(cls):cls.db.close()
    def store(self):
        db=open_store();self.db.backup(db);return db
    def test_paid_replay_and_selective_plan(self):
        self.assertEqual(len(self.hist),33);self.assertEqual(len(self.ids),165)
        self.assertEqual(len(self.retry),52);self.assertEqual(len(self.qs),9)
        self.assertEqual(sum(a['batch_source_mismatch'] for a in self.audit),3)
        statuses=[d['status'] for r in self.keep for d in r['dispositions']]
        self.assertEqual(statuses.count('KEEP'),61);self.assertEqual(statuses.count('EXCLUDE'),52)
    def test_wrong_exclusion_and_valid_neighbor(self):
        with self.store() as db:
            q=self.qs[0];a=q['payload']['cards'][0]
            b=next(c for c in q['payload']['cards'][1:] if c['original'][0]['ref'] not in {r['ref'] for r in a['original']})
            def response(c,source):
                ref=source['original'][0]
                return dict(slot=c['slot'],disposition='EXCLUDE',reason='fixture only',basis=[dict(ref=ref['ref'],quote=ref['text'])],claims=[])
            r=s.validate_bound_readings(db,q,dict(readings=[response(a,b),response(b,b)]));v={x['fact_id']:x for x in r['dispositions']}
            lookup=lambda c:p.s._lookup(q['binding']['facts'],c['slot'])
            self.assertEqual(v[lookup(a)]['status'],'QUARANTINED');self.assertEqual(v[lookup(b)]['status'],'EXCLUDE')
    def test_calendar_precision(self):
        self.assertEqual(s.calendar_bounds('2022-Q4'),('2022-10-01','2022-12-31'))
        self.assertEqual(s.calendar_bounds('2024-02'),('2024-02-01','2024-02-29'))
        self.assertEqual(s.calendar_bounds(None),(None,None))
        with self.assertRaises(ValueError):s.calendar_bounds('2025-Q5')
    def test_real_source_keep_with_quarter(self):
        with self.store() as db:
            q,c=next((q,c) for q in self.qs for c in q['payload']['cards'] if any('In the fourth quarter of 2022, we launched Flex Loan' in x['text'] for x in c['context']) and any('we launched Flex Loan' in x['text'] for x in c['original']))
            a=c['original'][0];ctx=next(x for x in c['context'] if 'In the fourth quarter of 2022, we launched Flex Loan' in x['text'])
            basis=[dict(ref=a['ref'],quote=a['text'])]
            detail=dict(kind='DEPLOYMENT',modality='OBSERVED',statement='Flex Loan launched in the fourth quarter of 2022',event_when='2022-Q4',measurement_start=None,measurement_end=None,observation_when=None,measurement_basis=None,cumulative_since=None,period_grain=None,population=None,metric=None,metric_definition=None,unit=None,value=None)
            claim=dict(scope='DIGITAL',initiative='Flex Loan',feature=None,reason='fixture: explicit digital-only launch',scope_support=basis,claim_support=basis,context=[dict(ref=ctx['ref'],quote='In the fourth quarter of 2022, we launched Flex Loan')],detail=detail)
            r=s.validate_bound_readings(db,q,dict(readings=[dict(slot=c['slot'],disposition='KEEP',reason='fixture only',basis=basis,claims=[claim])]))
            self.assertEqual(len(r['cards']),1);d=r['cards'][0]['detail'];self.assertEqual((d['event_start'],d['event_end']),('2022-10-01','2022-12-31'));self.assertEqual(r['cards'][0]['scope'],'DIGITAL')
    def test_simulated_runner_no_repeat(self):
        calls=[]
        def send(wire):
            v=json.loads(wire['input']);stage=wire['text']['format']['name'].removeprefix('bankai_source_');calls.append(stage)
            if stage=='read_bound':
                response=dict(readings=[dict(slot=c['slot'],disposition='EXCLUDE',reason='simulated only',basis=[dict(ref=c['original'][0]['ref'],quote=c['original'][0]['text'])],claims=[]) for c in v['cards']])
            elif stage=='identity':response=dict(groups=[dict(name='fixture singleton '+str(x['slot']),reason='simulated only',features=[dict(name=None,members=[x['slot']])]) for x in v['claims'] if x['scope']!='UNVERIFIED'],uncertain=[x['slot'] for x in v['claims'] if x['scope']=='UNVERIFIED'])
            elif stage=='dedup':response=dict(duplicates=[],distinct=[x['slot'] for x in v['claims']],uncertain=[])
            elif stage=='track':response=dict(links=[],no_link=[dict(slot=x['slot'],reason='simulated only') for x in v['details']])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='source-bound-fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/p.REVIEW_OUT
            with patch.object(p,'import_snapshot',return_value=self.imp):
                result=p.run_source_bound(ROOT,out,'fixture',send,cap=20,db_factory=self.store)
                self.assertEqual(p.run_source_bound(ROOT,out,'fixture',send,cap=20,db_factory=self.store),result)
            with zipfile.ZipFile(result) as z:
                self.assertIsNone(z.testzip());v=json.loads(z.read('summary.json'))
            self.assertEqual(calls[:10],['read_bound']*9+['identity']);self.assertIn('dedup',calls);self.assertIn('track',calls);self.assertEqual(sum(len(r['dispositions']) for r in v['read_batches']),165);self.assertEqual(v['status'],'PARTIAL_PROPOSALS')
if __name__=='__main__':unittest.main()
