import copy,unittest
from semantic_reviewed_pair import validate_preauthorization

class Policy(unittest.TestCase):
    def setUp(self):
        self.plan={'document':'doc','group':{'request_id':'r','wire_sha':'w','source_documents':['a','b']},'max_new_attempts':2,'planning_ceiling_usd':'0.10'}
        self.auth={'kind':'OWNER_PREAUTHORIZED_ROUTINE_PAIR','owner_instruction':'explicit scoped owner instruction','recorded_date':'2026-11-27','document':'doc','model':'gpt-6-luna','request_id':'r','wire_sha':'w','max_new_attempts':2,'planning_ceiling_usd':'0.10','approved_source_ids':['a','b','c']}
    def test_valid(self):self.assertEqual(validate_preauthorization(self.plan,['a','b'],self.auth),self.auth)
    def test_missing(self):
        with self.assertRaises(ValueError):validate_preauthorization(self.plan,['a','b'],None)
    def test_reject_scope(self):
        for k,v in [('document','other'),('model','other'),('wire_sha','other'),('request_id','other'),('max_new_attempts',3),('planning_ceiling_usd','0.11'),('approved_source_ids',['a'])]:
            with self.subTest(k=k),self.assertRaises(ValueError):validate_preauthorization(self.plan,['a','b'],dict(self.auth,**{k:v}))
        with self.assertRaises(ValueError):validate_preauthorization(self.plan,['a','c'],self.auth)
    def test_plan_cap(self):
        with self.assertRaises(ValueError):validate_preauthorization(dict(self.plan,max_new_attempts=3),['a','b'],self.auth)

if __name__=='__main__':unittest.main()
