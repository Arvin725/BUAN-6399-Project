"""Real receipts and explicitly simulated dispatch: not a new model result."""
import json,unittest,zipfile,tempfile,shutil
from pathlib import Path
from unittest.mock import patch
from initiative_store import open_store,import_snapshot
import semantic_intake as s
import semantic_bank as b
import semantic_bank_pilot as p
ROOT=Path(__file__).resolve().parents[1]

class BankScale(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=open_store();cls.imp=import_snapshot(cls.db,ROOT);cls.hist,cls.reads=p.history(ROOT)
    @classmethod
    def tearDownClass(cls):cls.db.close()
    def store(self):
        db=open_store();self.db.backup(db);return db
    def old_group(self,n):
        with zipfile.ZipFile(ROOT/p.old.EVIDENCE/p.PREVIOUS) as z:return json.loads(json.loads(z.read(f'receipts/{n:02}.json'))['provider']['raw'])
    def test_real_conflicts_preserved(self):
        with self.store() as db:
            q,r,_=self.reads['US_Bancorp'];cards=s.validate_readings(db,q,r)['cards'];g,d=b.legacy_partition(self.old_group(3));identity=b.identities(cards,g);result=b.duplicate_decisions(cards,identity['groups'],d)
            self.assertEqual(result['pending'],[1,2,4,5,6,7,8]);self.assertEqual(len(result['audit']),3)
            projected=s.apply_grouping(db,dict(binding=dict(cards=cards),issuer='US_Bancorp'),dict(groups=result['groups'],uncertain=g['uncertain']))
            self.assertEqual(sum(x['status']=='GROUPED' for x in projected['dispositions']),9)
            self.assertEqual(sum(x['status']=='UNCERTAIN' for x in projected['dispositions']),2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM detail').fetchone()[0],9)
    def test_true_duplicate_and_cross_feature_negative(self):
        with self.store() as db:
            q,r,_=self.reads['Wells_Fargo'];cards=s.validate_readings(db,q,r)['cards'];c=cards[0];cards=[c,c,c];groups=[dict(name='same proposed identity',reason='fixture',features=[dict(name='one feature',members=[1,2]),dict(name='other feature',members=[3])])]
            valid=b.duplicate_decisions(cards,groups,dict(duplicates=[dict(members=[1,2],reason='same source repeated')],distinct=[3],uncertain=[]));self.assertFalse(valid['pending']);self.assertEqual(valid['groups'][0]['features'][0]['details'][0]['members'],[1,2])
            wrong=b.duplicate_decisions(cards,groups,dict(duplicates=[dict(members=[1,3],reason='invalid cross-feature')],distinct=[2],uncertain=[]));self.assertEqual(wrong['pending'],[1,3]);self.assertEqual(len(wrong['audit']),1)
            wrong=b.duplicate_decisions(cards,groups,dict(duplicates=[dict(members=[1,2],reason='invalid repeated member')],distinct=[2,3],uncertain=[]));self.assertEqual(wrong['pending'],[1,2])
    def test_real_read_plan_and_simulated_full_bank(self):
        with self.store() as db:
            ids,qs=p.plan(db,self.reads[p.BANK]);self.assertEqual(len(ids),165);self.assertEqual(len(qs),13);self.assertEqual(sum(len(q['binding']['facts']) for q in qs),153)
        g,d=b.legacy_partition(self.old_group(1));calls=[]
        def send(wire):
            payload=json.loads(wire['input']);stage=wire['text']['format']['name'].removeprefix('bankai_source_');calls.append(stage)
            if stage=='read':response=dict(readings=[dict(slot=x['slot'],disposition='EXCLUDE',reason='SIMULATED test only; not semantic evaluation',claims=[]) for x in payload['facts']])
            elif stage=='identity':response=g
            elif stage=='dedup':response=d
            elif stage=='track':response=dict(links=[],no_link=[dict(slot=x['slot'],reason='SIMULATED test only') for x in payload['details']])
            else:raise AssertionError(stage)
            return dict(status='completed',raw=json.dumps(response),provider_response_id='fixture-'+str(len(calls)),reported_model='fixture',usage=dict(input_tokens=1,output_tokens=1,total_tokens=2),seconds=0)
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/p.OUT
            # The DB copy has already been imported; the mocked import returns
            # exact real snapshot metadata, not invented data.
            with patch.object(p,'import_snapshot',return_value=self.imp):
                result=p.run(ROOT,out,'fixture',send,db_factory=self.store)
                self.assertEqual(calls,['read']*13+['identity','dedup','track']);self.assertEqual(p.run(ROOT,out,'fixture',send,db_factory=self.store),result)
            with zipfile.ZipFile(result) as z:
                self.assertIsNone(z.testzip());v=json.loads(z.read('summary.json'));self.assertEqual(sum(len(r['dispositions']) for r in v['read_batches']),165);self.assertEqual(len(v['attempts']),16);self.assertEqual(v['status'],'PARTIAL_PROPOSALS')
    def test_unknown_dispatch_never_resent(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td);(out/'requests').mkdir();(out/'receipts').mkdir();q=self.reads[p.BANK][0];wire=p.old.wire_for(q,'fixture');sig=p.digest(wire);p.write_new(out/'requests/01.json',dict(request_sha256=sig,request=q,wire=wire));summary={'attempts':[]}
            def forbidden(w):raise AssertionError('must not dispatch')
            j=p.Journal(out,'fixture',2,[],summary,forbidden)
            with self.assertRaisesRegex(p.old.Halt,'UNKNOWN_DISPATCH'):j.request(q)
    def test_filtered_counts(self):
        v=dict(pending_duplicate_detail_ids=['d2'],projection=dict(initiative=[dict(id='i',scope='AI')],detail=[dict(id='d1',initiative_id='i'),dict(id='d2',initiative_id='i')],followup=[dict(earlier_id='d1',later_id='d2')]))
        self.assertEqual(p.filtered_metrics(v)['AI'],dict(initiatives=1,details=1,followed_initiatives=0,followed_details=0))

if __name__=='__main__':unittest.main()
