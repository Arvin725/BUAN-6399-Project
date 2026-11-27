import copy,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'code'))
from corpus_integration import rebuild,load_result,literal_candidates,REL,RESULT,REVIEW,SNAPSHOT,QUALIFICATION,canonical,sha
from research_archive import load,render
from test_ui import WidgetDouble

class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=load_result(ROOT,load(ROOT)[0]);cls.s=cls.data['summary'];cls.f={x['fact_id']:x for x in cls.data['fact_rows']};cls.g={x['group_id']:x for x in cls.data['groups']}
    def test_replay(self):
        self.assertEqual(rebuild(ROOT),json.loads((ROOT/REL/RESULT).read_bytes()))
    def test_complete_screening(self):
        self.assertEqual((len(self.f),len(self.data['original_id_rows']),self.data['normalized_name_buckets'],self.data['sources'],self.data['anchors_replayed']),(1021,252,154,25,1520))
        self.assertEqual(self.s['candidate_grouped_facts']+self.s['unassigned_facts'],1021)
        self.assertEqual(self.s['originally_linked_facts'],252)
        self.assertEqual(len({i['initiative_id'] for i in self.data['original_id_rows']}),252)
        self.assertTrue(all(len(i['fact_ids'])==1 for i in self.data['original_id_rows']))
    def test_group_membership(self):
        linked=[f for g in self.g.values() for f in g['fact_ids']]
        self.assertEqual(len(linked),len(set(linked)))
        self.assertEqual(set(linked),{k for k,v in self.f.items() if v['group_id']})
        for g in self.g.values():
            self.assertTrue(all(self.f[k]['issuer_id']==g['issuer_id'] and self.f[k]['group_id']==g['group_id'] for k in g['fact_ids']))
    def test_counts_and_chronology(self):
        p=self.data['reviewed_pairs'];self.assertEqual(len(p),16);self.assertEqual(len({x['earlier_fact_id'] for x in p}),15);self.assertEqual(len({x['group_id'] for x in p}),10)
        self.assertEqual(sum(self.g[k]['scope']=='AI' for k in {x['group_id'] for x in p}),7)
        for x in p:
            f=self.f[x['earlier_fact_id']];self.assertEqual(f['group_id'],x['group_id']);self.assertNotEqual(f['file_sha256'],x['later_anchor']['file_sha256']);self.assertLess(x['earlier_source_date']['latest'],x['later_source_date']['earliest']);self.assertFalse(x['formal_pair'])
        self.assertEqual(self.data['formal_samples_added'],0)
    def test_alias_scope(self):
        idx={'Wells_Fargo':{'fargo':'f'},'Bank_of_America':{'erica':'e','erica for employees':'ee'}}
        self.assertEqual(literal_candidates('Wells_Fargo','Wells Fargo reports growth',idx),[])
        self.assertEqual(literal_candidates('Wells_Fargo','Wells Fargo introduced Fargo',idx),['f'])
        self.assertEqual(literal_candidates('Bank_of_America','Erica for Employees',idx),['ee'])
        self.assertEqual(literal_candidates('Bank_of_America','Erica and Erica for Employees',idx),['e','ee'])
    def test_reject_unrelated_origins(self):
        used={x['earlier_fact_id'][-8:] for x in self.data['reviewed_pairs']}
        self.assertFalse({'28f09c2e','df0b8ee3'} & used)
    def test_tampered_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/REL;p.mkdir(parents=True)
            for name in (REVIEW,SNAPSHOT,QUALIFICATION):(p/name).write_bytes((ROOT/REL/name).read_bytes())
            x=json.loads((ROOT/REL/RESULT).read_bytes());x['result']['summary']['facts_screened']=1;(p/RESULT).write_text(json.dumps(x))
            with self.assertRaises(ValueError):load_result(tmp)
    def test_integration_view_bilingual(self):
        for lang in ('zh','en'):
            st=WidgetDouble({'research_lane_results':'integration'});render(st,lang,None,ROOT,None,'results',lambda *a:self.fail('unexpected formal'))
            self.assertEqual([a[1] for n,a,k in st.seen if n=='metric'],[56,10,15]);self.assertFalse(any(n=='error' for n,a,k in st.seen))
