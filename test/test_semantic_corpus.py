"""Real source/receipt replay; all newly generated responses are test fixtures."""
import json,tempfile,unittest,zipfile
from pathlib import Path
from initiative_store import open_store,import_snapshot,metrics
from semantic_resolution import digest
import semantic_corpus as c
ROOT=Path(__file__).resolve().parents[1]

class Corpus(unittest.TestCase):
    def test_real_replay_and_preserve_agreed_link(self):
        _,prev,pr=c.evidence_records(ROOT/c.EVIDENCE/c.p.BOUND_RESULT,c.p.BOUND_SHA)
        _,latest,rs=c.evidence_records(ROOT/c.EVIDENCE/c.LATEST,c.LATEST_SHA)
        with tempfile.TemporaryDirectory() as td:
            td=Path(td)
            for label,saved,records,recover in [('prior',prev,pr,False),('latest',latest,rs,True)]:
                calls=[]
                def send(wire):
                    _,q,r=records[len(calls)];self.assertEqual(digest(wire),q['request_sha256']);calls.append(q['request']['stage']);return r['provider']
                path=td/(label+'.sqlite');res=c.p.run_source_bound(ROOT,td/label,'gpt-6-luna',send,cap=14 if recover else 20,recover_paid=recover,db_factory=lambda:open_store(path))
                with zipfile.ZipFile(res) as z:replay=json.loads(z.read('summary.json'))
                self.assertEqual(len(calls),len(records));self.assertEqual(replay['metrics_provisional'],saved['metrics_provisional']);self.assertEqual(replay['projection']['followup'],saved['projection']['followup'])
            with open_store(td/'latest.sqlite') as db:
                self.assertEqual(metrics(db,issuer='Wells_Fargo')['followed_details'],1)
                a=c.retain_prior_agreement(db,prev,pr,[]);self.assertEqual(a[0]['status'],'PENDING_NO_CURRENT_AGREEMENT')
                self.assertEqual(metrics(db,issuer='Wells_Fargo')['followed_details'],1)
                a=c.retain_prior_agreement(db,prev,pr,latest['tracking_batches']);self.assertEqual(a[0]['status'],'REPLAYED_AGREEMENT')
                self.assertEqual(metrics(db,issuer='Wells_Fargo')['followed_details'],2)
                a=c.retain_prior_agreement(db,prev,pr,latest['tracking_batches']);self.assertEqual(a[0]['status'],'ALREADY_PRESENT')
                self.assertEqual(metrics(db,issuer='Wells_Fargo')['followed_details'],2)
    def test_next_bank_actual_plan_and_mocked_execution(self):
        with open_store() as db:
            import_snapshot(db,ROOT);hist,_=c.history(ROOT,db);_,reads=c.p.history(ROOT);ids,prior,qs,gaps=c.plan(db,c.BANK,reads[c.BANK]);self.assertEqual(len(hist),56);self.assertEqual(len(ids),169);self.assertEqual(len(prior['dispositions']),11);self.assertEqual(len(qs),27);self.assertEqual(sum(len(q['payload']['blocks']) for q in gaps),113)
        calls=[]
        def send(wire):
            v=json.loads(wire['input']);stage=wire['text']['format']['name'].removeprefix('bankai_source_');calls.append(stage)
            if stage=='read_bound':response=dict(readings=[dict(slot=x['slot'],disposition='EXCLUDE',reason='simulated only',basis=[dict(ref=x['original'][0]['ref'],quote=x['original'][0]['text'])],claims=[]) for x in v['cards']])
            elif stage=='gap_scan':response=dict(blocks=[dict(slot=x['slot'],claims=[]) for x in v['blocks']])
            elif stage=='identity_flat':
                response=dict(assignments=[dict(slot=x['slot'],status='IDENTIFIED',initiative='Fixture shared identity' if x['slot'] in (4,6,8) else 'Fixture '+str(x['slot']),feature=None,reason='simulated only') for x in v['claims']])
            elif stage=='dedup':response=dict(duplicates=[],distinct=[x['slot'] for x in v['claims']],uncertain=[])
            elif stage=='track':response=dict(links=[],no_link=[dict(slot=x['slot'],reason='simulated only') for x in v['details']])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='corpus-fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/c.OUT;res=c.run(ROOT,out,'fixture',send,cap=48)
            self.assertEqual(c.run(ROOT,out,'fixture',send,cap=48),res)
            with zipfile.ZipFile(res) as z:self.assertIsNone(z.testzip());summary=json.loads(z.read('summary.json'))
        self.assertEqual(calls[:27],['read_bound']*27);self.assertEqual(calls[27:32],['gap_scan']*5);self.assertEqual(calls[32],'identity_flat');self.assertIn('track',calls)
        self.assertEqual(summary['status'],'PROPOSALS_PROCESSED_NOT_APPROVED',summary.get('error'));self.assertEqual(sum(len(r['dispositions']) for r in summary['read_batches']),169);self.assertEqual(len(summary['history']),56)
        self.assertEqual(len(summary['tracking_coverage']['reviewed_detail_ids'])+len(summary['tracking_coverage']['not_reviewed_detail_ids']),len(summary['projection']['detail']))
if __name__=='__main__':unittest.main()
