import copy,json,unittest
from pathlib import Path
import semantic_evidence as e
ROOT=Path(__file__).resolve().parents[1]
class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=e.replay(ROOT);cls.ledger=json.loads((ROOT/e.r.u.c.EVIDENCE/e.LEDGER).read_text(encoding='utf-8'));cls.out=e.project(cls.base,cls.ledger)
    def test_real_replay_and_review_projection(self):
        self.assertEqual(len(self.base['decisions']),478);self.assertEqual(self.base['receipt_count'],366)
        self.assertEqual(self.out,json.loads((ROOT/e.OUTPUT).read_text(encoding='utf-8')))
        self.assertEqual(self.out['review_counts'],{'PROGRAM_HISTORY':11,'DEFER':16,'DETAIL_FOLLOWUP':8,'PROGRAM_PROGRESS':2,'NOT_SUPPORTED':6})
        self.assertEqual(sum(len(x['earlier_detail_ids_with_followup']) for x in self.out['programs']),7)
        self.assertEqual(len(self.out['programs']),5)
        self.assertFalse(any(x['bank']=='Citi' for x in self.out['programs']))
        self.assertEqual({x['candidate_id'] for x in self.out['reviewed_relations'] if x['verdict']=='NOT_SUPPORTED'},{153,390,391,402,465,466})
    def test_fail_closed(self):
        bad=copy.deepcopy(self.ledger);bad['decisions'].pop();self.assertRaises(ValueError,e.project,self.base,bad)
        bad=copy.deepcopy(self.ledger);bad['decisions'][0]['candidate_id']=2;self.assertRaises(ValueError,e.project,self.base,bad)
        bad=copy.deepcopy(self.ledger);row=next(x for x in bad['decisions'] if x['candidate_id']==2);row.update(verdict='DETAIL_FOLLOWUP',program='Invented');self.assertRaises(ValueError,e.project,self.base,bad)
    def test_scoped_contract_no_promotion(self):
        pair=self.base['pairs'][370];q=next(e.r.requests(self.base['nodes'],[pair]));q=e.scoped_request(q)
        x=q['payload']['pairs'][0];ans=dict(decisions=[dict(slot=1,verdict='DETAIL_FOLLOWUP',left_concrete='YES',right_concrete='YES',left_quote=x['left']['evidence'][0]['quote'],right_quote=x['right']['evidence'][0]['quote'],reason='Developer fixture: supported feature realization.')])
        self.assertEqual(e.evaluate_scoped(q,ans)[0]['status'],'UNAPPROVED_PROPOSAL')
        bad=copy.deepcopy(ans);bad['decisions'][0]['left_quote']='invented claim';self.assertEqual(e.evaluate_scoped(q,bad)[0]['status'],'UNRESOLVED')
        bad=copy.deepcopy(q);bad['binding']['candidates'][0]['ordered']=False;self.assertEqual(e.evaluate_scoped(bad,ans)[0]['status'],'UNRESOLVED')
        bad=copy.deepcopy(ans);bad['decisions'][0]['left_concrete']='NO';self.assertEqual(e.evaluate_scoped(q,bad)[0]['status'],'UNRESOLVED')
if __name__=='__main__':unittest.main()
