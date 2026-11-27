import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
from baseline import chronology, SourceIndex, coding_context, sha

def source(h, date=None, issuer='X', verified=True):
    return dict(file_sha256=h,issuer_id=issuer,publication={'earliest':date,'latest':date} if date else None,provenance='VERIFIED' if verified else 'UNVERIFIED',coverage='COMPLETE')

class BaselineTests(unittest.TestCase):
    def test_origin(self):
        a=source('a');self.assertEqual(chronology(a,a),'ORIGINAL_DISCLOSURE_CONTEXT')
    def test_earlier(self):
        self.assertEqual(chronology(source('a','2024-01-01'),source('b','2023-01-01')),'EARLIER_SOURCE_ELIGIBLE_FOR_SCOPE_REVIEW')
    def test_future(self):
        self.assertEqual(chronology(source('a','2024-01-01'),source('b','2024-01-02')),'LATER_DISCLOSURE_EXCLUDED_FROM_BASELINE')
    def test_missing(self):
        self.assertEqual(chronology(source('a'),source('b','2023-01-01')),'UNKNOWN_DATE_QUARANTINE')
    def test_same_day(self):
        self.assertEqual(chronology(source('a','2024-01-01'),source('b','2024-01-01')),'OVERLAP_OR_SAME_DAY_QUARANTINE')
    def test_unverified(self):
        self.assertEqual(chronology(source('a','2024-01-01'),source('b','2023-01-01',verified=False)),'EARLIER_DATE_PROVENANCE_PENDING')
    def test_cross_issuer(self):
        self.assertEqual(chronology(source('a'),source('b',issuer='Y')),'OTHER_ISSUER')
    def test_rank_all(self):
        index=SourceIndex([{'block_id':'a','text':'Fargo pilot'},{'block_id':'b','text':'tax accounting'},{'block_id':'c','text':'Fargo virtual assistant'}]); rank, scores=index.rank('Fargo pilot'); self.assertEqual(rank[0],0);self.assertEqual(set(rank),{0,1,2});self.assertEqual(scores[1],0)
    def test_no_duplicate(self):
        with self.assertRaises(ValueError):SourceIndex([{'block_id':'a','text':'a'},{'block_id':'a','text':'b'}])
    def report(self):
        a,b,c,d=('a'*64,'b'*64,'c'*64,'d'*64); text='The bank plans a phased launch.'; block={'block_id':'b1','locator':'Page 1','text':text,'block_sha256':sha(text)}
        return {'packets':[{'fact_id':'f','origin_file_sha256':a,'origin_anchors':[]}],'source_metadata':{a:source(a,'2024-01-01'),b:source(b,'2024-02-01'),c:source(c),d:source(d,'2023-01-01')},'blocks':{k:{**block,'file_sha256':v} for k,v in [('origin',a),('future',b),('unknown',c),('earlier',d)]}}
    def selection(self,key):return {'block_ref':key,'start':0,'end':len('The bank plans'),'quote':'The bank plans','rationale':'Scope review candidate'}
    def test_context_exact_and_pending(self):
        r=self.report();o=coding_context(r,'f',[self.selection('origin'),self.selection('earlier')]);self.assertEqual(o['review_status'],'CANDIDATE_ONLY');self.assertEqual(len(o['anchors']),2)
    def test_context_quarantine(self):
        for k in ['unknown','future']:
            with self.assertRaises(ValueError):coding_context(self.report(),'f',[self.selection(k)])
    def test_context_reject_changed_quote(self):
        s=self.selection('origin');s['quote']='the bank plans'
        with self.assertRaises(ValueError):coding_context(self.report(),'f',[s])

if __name__=='__main__':unittest.main()
