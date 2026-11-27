"""Regression on actual App receipts plus generic typography negative cases."""
import collections, json, shutil, tempfile, unittest, zipfile
from pathlib import Path
from contextlib import closing
import semantic_documents as d
import semantic_incremental as i
ROOT=Path(__file__).resolve().parents[1]

class AppRecheck(unittest.TestCase):
    def test_quote_boundaries(self):
        ev=[dict(quote='the AI‑assistant served 1.6 million users, including staff.',context='Last year, the AI‑assistant served 1.6 million users, including staff.')]
        self.assertTrue(i.quote_supported(ev,'AI-assistant served 1.6 million users.'))
        self.assertFalse(i.quote_supported(ev,'AI-assistant served 1 million users'))
        self.assertFalse(i.quote_supported(ev,'served 1'))
        self.assertFalse(i.quote_supported(ev,'6 million users'))
        self.assertFalse(i.quote_supported(ev,'AI-assistant ... 1.6 million users'))
        self.assertFalse(i.quote_supported(ev,'Last year'))
        self.assertTrue(i.quote_supported(ev,'Last year, the AI-assistant served 1.6 million users, including staff.'))
    def test_actual_app_recheck(self):
        baseline=i.historical(ROOT);loader=lambda _:baseline
        src,report,receipts=d.recover(ROOT,loader);h=src['document'];zpath=ROOT/d.EVIDENCE/d.APP_COMPARISON
        with tempfile.TemporaryDirectory() as t:
            r=Path(t);p=r/d.EVIDENCE/d.REFINED;p.parent.mkdir(parents=True);shutil.copyfile(ROOT/d.EVIDENCE/d.REFINED,p);shutil.copyfile(zpath,r/d.EVIDENCE/d.APP_COMPARISON);d.install_result(r,p,src,report,receipts)
            hist,_,_,_=d.combined_history(r,loader);self.assertEqual(len(hist),386)
            artifact=d.AREA/'pending'/(h+'.zip');(r/artifact).parent.mkdir(parents=True);shutil.copyfile(zpath,r/artifact)
            with zipfile.ZipFile(zpath) as z:
                rep=d.json_read(z,'summary.json');rows,raw=d.checked_receipts(z,rep,hist,str(artifact));self.assertEqual([q for q,_ in raw],report['pending_recovery_requests'])
            with closing(d.open_store(r)) as db,db:
                db.executemany('INSERT INTO receipt VALUES(?,?,?)',[(x['provider_response_id'],x['request_sha256'],i.canonical(x)) for x in rows]);db.execute('INSERT INTO pending_review VALUES(?,?,?,?)',(h,str(artifact),i.sha_file(r/artifact),i.canonical(rep)))
            got=d.recheck_app_result(r,history_loader=loader);self.assertEqual(got,d.recheck_app_result(r,history_loader=loader));self.assertEqual(d.list_documents(r)[0]['rechecked'],got);self.assertEqual(len(d.combined_history(r,loader)[0]),388)
            self.assertEqual(collections.Counter(x.get('verdict',x['status']) for x in got['pair_decisions']),{'PROGRAM_HISTORY':7,'PROGRAM_PROGRESS':2,'NOT_SUPPORTED':1,'UNRESOLVED':3})
            self.assertEqual(d.list_documents(r)[0]['pending_result'],rep)
            # No rewrite of paid evidence; false same-event and wrong endpoint stay unresolved.
            self.assertEqual({x['candidate_id'] for x in got['pair_decisions'] if x['status']=='UNRESOLVED'},{4,5,12})
            self.assertEqual(i.sha_file(r/artifact),i.sha_file(zpath))
if __name__=='__main__':unittest.main()
