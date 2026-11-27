import copy,json,sys,tempfile,unittest,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
from source_qualification import periodic_plan_rows,check_periodic_html,acquire_periodic,sha

ROOT=Path(__file__).resolve().parents[1]
PLAN=ROOT/'docs/corpus_review_evidence/periodic_acquisition_plan.json'

def valid_html(r):
    return ('<html><body><ix:nonNumeric name="dei:EntityCentralIndexKey">'+r['cik']+'</ix:nonNumeric><ix:nonNumeric name="dei:DocumentType">'+r['form']+'</ix:nonNumeric><ix:nonNumeric name="dei:DocumentPeriodEndDate">June 30, 2023</ix:nonNumeric><p>Test fixture, not bank evidence.</p></body></html>').encode()
class TestPeriodicAcquisition(unittest.TestCase):
    def setUp(self):self.plan=json.loads(PLAN.read_bytes());self.rows=self.plan['records']
    def test_real_plan(self):
        self.assertEqual(len(periodic_plan_rows(self.plan)),29)
        self.assertEqual(sum(r['decision']=='ACQUIRE_FOR_UNIFORM_REVIEW' for r in self.rows),28)
        self.assertEqual(len({c for r in self.rows for c in r['mature_12_case_ids']}),15)
    def test_untrusted_plan(self):
        for k,v in [('url','https://example.org/'),('primary_document','../evil.htm'),('formal_approved',True),('cik','0000000001')]:
            x=copy.deepcopy(self.plan);x['records'][0][k]=v
            with self.assertRaises(ValueError):periodic_plan_rows(x)
        x=copy.deepcopy(self.plan);x['records'].append(x['records'][0])
        with self.assertRaises(ValueError):periodic_plan_rows(x)
        x=copy.deepcopy(self.plan);x['records']=[r for r in x['records'] if r['accession']!='0000072971-23-000138']
        with self.assertRaises(ValueError):periodic_plan_rows(x)
    def test_html_identity(self):
        r=self.rows[0];self.assertEqual(check_periodic_html(valid_html(r),r)['status'],'CIK_FORM_MATCH_PERIOD_PENDING')
        for bad in (b'Access denied',b'<html>Access denied</html>',valid_html(r).replace(r['cik'].encode(),b'123456'),valid_html(r).replace(r['form'].encode(),b'OTHER')):
            with self.assertRaises(ValueError):check_periodic_html(bad,r)
    def test_bounded_injected_batch(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); urls={r['url']:r for r in self.rows};calls=[]
            class Client:
                def get(_,url,max_bytes):
                    calls.append(url);r=urls[url]
                    if len(calls)==1:raise OSError('private-contact@example.invalid')
                    if len(calls)==2:return b'<html>Access denied</html>'
                    return valid_html(r)
            out=root/'out';archive=root/'result.zip';report=acquire_periodic(PLAN,out,archive,lambda _:Client())
            self.assertEqual(len(calls),28);self.assertEqual(len(set(calls)),28)
            self.assertEqual(report['counts'],{'UNRESOLVED':2,'ACQUIRED_IDENTITY_PARTIAL':26,'EXCLUDED_DOCUMENTED_SCOPE':1})
            self.assertEqual(report['formal_approvals'],0);self.assertEqual(report['model_calls'],0)
            self.assertNotIn('private-contact', (out/'acquisition.json').read_text())
            with zipfile.ZipFile(archive) as z:
                self.assertIsNone(z.testzip());self.assertEqual(len(z.namelist()),28)
                for r in report['records']:
                    if 'file'in r:self.assertEqual(sha(z.read(r['file'])),r['sha256'])
            with self.assertRaises(FileExistsError):acquire_periodic(PLAN,out,archive,lambda _:Client())
            self.assertEqual(len(calls),28)
if __name__=='__main__':unittest.main()
