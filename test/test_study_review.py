import copy, json, sys, unittest
from pathlib import Path
from datetime import date
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'code'))
from study_review import build, add_months, read

class StudyReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=ROOT/'docs/corpus_review_evidence';cls.plan=read(cls.root/'study_review_plan.json');cls.result=build(cls.root,cls.plan)
    def test_reproduce(self): self.assertEqual(self.result,read(self.root/'study_review_result.json'))
    def test_never_approve(self):
        self.assertEqual(self.result['summary']['formal_rows'],0)
        for r in self.result['rows']:
            self.assertFalse(r['formal_eligible']);self.assertIsNone(r['positive_value_signal']);self.assertEqual(len(r['coding']),6)
            self.assertTrue(all(not l['formal_pair'] for l in r['followups']))
    def test_coverage(self):
        self.assertEqual(len(self.result['dispositions']),78);self.assertEqual(len({x['fact_id'] for x in self.result['dispositions']}),78)
    def test_wrong_hash(self):
        p=copy.deepcopy(self.plan);p['context_sha256']='0'*64
        with self.assertRaises(ValueError):build(self.root,p)
    def test_duplicate(self):
        p=copy.deepcopy(self.plan);p['cases'].append(p['cases'][0])
        with self.assertRaises(ValueError):build(self.root,p)
    def test_bad_span(self):
        p=copy.deepcopy(self.plan);p['cases'][0]['selections'][0]['quote']='wrong'
        with self.assertRaises(ValueError):build(self.root,p)
    def test_bad_index(self):
        p=copy.deepcopy(self.plan);p['cases'][0]['codes']['specificity']['selection_indices']=[-1]
        with self.assertRaises(ValueError):build(self.root,p)
    def test_cross_source(self):
        p=copy.deepcopy(self.plan);p['cases'][0]['selections'][0]=copy.deepcopy(p['cases'][1]['selections'][0])
        with self.assertRaises(ValueError):build(self.root,p)
    def test_months(self): self.assertEqual(add_months(date(2024,2,29),12),date(2025,2,28))
    def test_groups_disjoint(self):
        p=copy.deepcopy(self.plan);p['groups'][0]['fact_ids'].append(p['cases'][0]['origin_fact_id'])
        with self.assertRaises(ValueError):build(self.root,p)
if __name__=='__main__':unittest.main()
