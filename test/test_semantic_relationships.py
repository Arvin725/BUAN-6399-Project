"""Actual frozen source/receipt check and mock transport, not model accuracy."""
import json,tempfile,unittest,zipfile
from pathlib import Path
import semantic_relationships as r
ROOT=Path(__file__).resolve().parents[1]
class Relationships(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s,cls.h,cls.a,cls.sha=r.load(ROOT);cls.nodes,cls.pairs,cls.coverage,cls.missing=r.prepare(cls.s,cls.a);cls.qs=list(r.requests(cls.nodes,cls.pairs))
    def test_real_evidence_and_retrieval(self):
        self.assertEqual(len(self.h),337);self.assertEqual(len(self.a),450);self.assertEqual(len(self.nodes),182);self.assertEqual(len(self.pairs),478);self.assertEqual(len(self.qs),29)
        for bank,a,b in [('Wells_Fargo','Spanish-language','communicate with it in Spanish'),('Wells_Fargo','introduced Fargo','600 million'),('US_Bancorp','faster code development','75%'),('Citi','140,000','182,000'),('Bank_of_America','Erica was added to CashPro','43%')]:
            x={k for k,v in self.nodes.items() if v['bank']==bank and a.lower() in v['statement'].lower()};y={k for k,v in self.nodes.items() if v['bank']==bank and b.lower() in v['statement'].lower()}
            self.assertTrue(any(p['left'] in x and p['right'] in y for p in self.pairs),(bank,a,b))
        for p in self.pairs:self.assertEqual(self.nodes[p['left']]['bank'],self.nodes[p['right']]['bank'])
    def answer(self,q,relation='UNCERTAIN'):
        return dict(decisions=[dict(slot=x['slot'],relation=relation,left_concrete='UNCERTAIN',right_concrete='UNCERTAIN',left_quote=x['left']['evidence'][0]['quote'],right_quote=x['right']['evidence'][0]['quote'],reason='Fixture; no semantic claim.') for x in q['payload']['pairs']])
    def test_guards(self):
        q=next(q for q in self.qs if any(not p['ordered'] for p in q['binding']['candidates']));resp=self.answer(q);first=resp['decisions'][0];first['left_quote']='invented source text not in the document';self.assertEqual(r.evaluate(q,resp)[0]['status'],'UNRESOLVED')
        resp=self.answer(q);resp['decisions'].append(resp['decisions'][0]);self.assertEqual(r.evaluate(q,resp)[0]['status'],'UNRESOLVED')
        resp=self.answer(q);n=next(i for i,x in enumerate(q['binding']['candidates']) if not x['ordered']);resp['decisions'][n].update(relation='FOLLOWUP_DISCLOSURE',left_concrete='YES',right_concrete='YES');self.assertEqual(r.evaluate(q,resp)[n]['status'],'UNRESOLVED')
        resp=self.answer(q);resp['decisions'][0].update(relation='SAME_EVENT',left_concrete='NO');self.assertEqual(r.evaluate(q,resp)[0]['status'],'UNRESOLVED')
    def test_real_positive_fixture_not_promotion(self):
        q=next(q for q in self.qs if any('Spanish-language' in self.nodes[x['left']]['statement'] and 'communicate with it in Spanish' in self.nodes[x['right']]['statement'] for x in q['binding']['candidates']))
        n=next(i for i,x in enumerate(q['binding']['candidates']) if 'Spanish-language' in self.nodes[x['left']]['statement'] and 'communicate with it in Spanish' in self.nodes[x['right']]['statement'])
        resp=self.answer(q);resp['decisions'][n].update(relation='FOLLOWUP_DISCLOSURE',left_concrete='YES',right_concrete='YES',reason='Source-supported Spanish-language plan and reported realization; fixture only.')
        x=r.evaluate(q,resp)[n];self.assertEqual(x['status'],'UNAPPROVED_PROPOSAL');self.assertEqual(x['relation'],'FOLLOWUP_DISCLOSURE')
    def test_complete_mock_and_no_repeat(self):
        calls=[];orig=r.sha_file(ROOT/r.u.TARGET)
        def send(wire):
            data=json.loads(wire['input']);calls.append(wire);return dict(status='completed',raw=json.dumps(self.answer({'payload':data})),provider_response_id='mock-'+str(len(calls)),reported_model='mock',usage={'input_tokens':1,'output_tokens':1,'total_tokens':2},seconds=0)
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/r.OUT;result=r.run(ROOT,out,'mock',send,29)
            with zipfile.ZipFile(result) as z:s=json.loads(z.read('summary.json'));self.assertIsNone(z.testzip());self.assertEqual(s['status'],'RELATION_PROPOSALS_NOT_APPROVED');self.assertEqual(len(s['decisions']),478);self.assertEqual(len(s['attempts']),29)
            r.run(ROOT,out,'mock',send,29);self.assertEqual(len(calls),29)
        self.assertEqual(r.sha_file(ROOT/r.u.TARGET),orig)
if __name__=='__main__':unittest.main()
