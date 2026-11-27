import csv, json, sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
from source_qualification import *

def pdf(text):
    with fitz.open() as d:
        d.new_page().insert_text((72,72),text)
        return d.tobytes()

def record(year,idx=1):
    return {'form':'ARS','reportDate':f'{year}-12-31','filingDate':f'{year+1}-03-15','accessionNumber':f'0000070858-{(year+1)%100:02d}-{idx:06d}','primaryDocument':'annual.pdf'}

class TestSourceQualification(unittest.TestCase):
    def test_sec_contact_reads_project_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {}, clear=True):
            Path(tmp, '.env').write_text('SEC_CONTACT_EMAIL="research@example.org"\n')
            self.assertEqual(sec_contact(tmp), 'research@example.org')
            with patch.dict('os.environ', {'SEC_CONTACT_EMAIL':'override@example.org'}):
                self.assertEqual(sec_contact(tmp), 'override@example.org')
    def test_sec_contact_missing_invalid_no_value_in_error(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'SEC_CONTACT_EMAIL'):
                sec_contact(tmp)
            Path(tmp, '.env').write_text('SEC_CONTACT_EMAIL=invalid-secret-value\n')
            with self.assertRaises(ValueError) as ctx:
                sec_contact(tmp)
            self.assertNotIn('invalid-secret-value', str(ctx.exception))
    def test_ars_selection(self):
        self.assertEqual(unique_ars([record(2022),record(2022),record(2023)],2022),record(2022))
        for bad in ([],[record(2022),record(2022,2)],[dict(record(2022),primaryDocument='../bad.pdf')]):
            with self.assertRaises(ValueError):unique_ars(bad,2022)
    def test_column_validation(self):
        r=record(2022); cols={k:[v] for k,v in r.items()};self.assertEqual(ars_records(cols),[r]);cols['form']=[]
        with self.assertRaises(ValueError):ars_records(cols)
    def test_page_matching(self):
        n,m=anchor_matches(pdf('We will deploy a new platform.'),[{'anchor_id':'a','quote':'We will deploy\na new platform.'},{'anchor_id':'b','quote':'we will deploy'},{'anchor_id':'c','quote':'not present'}]);self.assertEqual(n,1);self.assertEqual([r['status'] for r in m],['ONE_PAGE_MATCH','NOT_LOCATED','NOT_LOCATED'])
    def test_full_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); rows=[]; sources=[]; anchors=[]; documents={}
            for issuer in CIK:
                for year in range(2022,2026):
                    raw=pdf(f'{issuer} {year} will deploy'); name=f'{issuer}_{year}.pdf'; (root/name).write_bytes(raw);h=sha(raw)
                    rows.append({'issuer_id':issuer,'fiscal_year':year,'path':name,'sha256':h});sources.append({'source_type':'ANNUAL_REPORT','issuer_id':issuer,'fiscal_year':year,'file_sha256':h});anchors.append({'file_sha256':h,'anchor_id':name,'quote':'will deploy'});documents[(issuer,year)]=raw
            write_json(root/'snap.json',{'sources':sources,'anchors':anchors})
            with (root/'register.csv').open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
            class Fake:
                def __init__(self,out):self.out=out
                def metadata(self,issuer,years):self.issuer=issuer;return [record(y) for y in years],[]
                def get(self,url,max_bytes):
                    year=2000+int(url.split('/')[-2][10:12])-1
                    if year==2022:return documents[(self.issuer,year)]
                    if year==2023:return pdf('will deploy')
                    if year==2024:return b'<html>denied</html>'
                    raise OSError('offline')
            report=run(root,root/'snap.json',root/'register.csv',root/'out',root/'return.zip',Fake)
            self.assertEqual(report['counts'],{'EXACT_BYTES_MATCH':4,'DISTINCT_PDF_QUOTE_CHECK_ONLY':4,'UNRESOLVED':8});self.assertEqual(report['formal_approvals'],0)
            with zipfile.ZipFile(root/'return.zip') as z:self.assertIsNone(z.testzip());self.assertEqual(z.namelist(),['source_qualification.json'])
            with self.assertRaises(FileExistsError):run(root,root/'snap.json',root/'register.csv',root/'out',root/'return.zip',Fake)
if __name__=='__main__':unittest.main()
