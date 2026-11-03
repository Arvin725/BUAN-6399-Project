#!/usr/bin/env python3
"""Zero-API regression tests for integrated Streamlit research workflows.

Run: uv run python code/test_app_pipeline.py
All writes occur in temporary folders; the project database is only read.
"""
from __future__ import annotations

import csv
import shutil
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import app_pipeline as app


class AppPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=app.DB

    def test_01_all_initiatives_come_from_evidence(self):
        if not self.db.exists():self.skipTest('Run database sync --apply first')
        items=app.inventory(self.db)
        with closing(sqlite3.connect(self.db)) as con:
            expected={row[0] for row in con.execute('SELECT DISTINCT initiative_id FROM evidence')}
        self.assertEqual({r['initiative_id'] for r in items},expected)

    def test_02_pending_not_published_as_verified(self):
        if not self.db.exists():self.skipTest('Run database sync --apply first')
        for r in app.inventory(self.db):
            approved,matches=app.approved_view(r['initiative_id'],self.db)
            self.assertTrue(all(c['review_status']=='APPROVED' for c in approved))
            self.assertTrue(all(m['review_status']=='APPROVED' for m in matches))
            approved_ids={c['claim_id'] for c in approved}
            self.assertTrue(all(m['baseline_claim_id'] in approved_ids and m['followup_claim_id'] in approved_ids for m in matches))

    def test_03_source_listing_includes_pending_initiatives(self):
        if not self.db.exists():self.skipTest('Run database sync --apply first')
        records=app.inventory(self.db)
        for r in records:
            self.assertEqual(r['documents'],len(app.evidence_docs(r['initiative_id'],self.db)))

    def test_03b_all_source_listing_deduplicates_documents(self):
        if not self.db.exists():self.skipTest('Run database sync --apply first')
        docs = app.all_source_docs(self.db)
        with closing(sqlite3.connect(self.db)) as con:
            source_count = con.execute('SELECT COUNT(*) FROM documents').fetchone()[0]
            evidence_count = con.execute('SELECT COUNT(*) FROM evidence').fetchone()[0]
            bank_count = con.execute('SELECT COUNT(DISTINCT bank) FROM documents').fetchone()[0]
        self.assertEqual(len(docs), source_count)
        self.assertEqual(len({d['document'] for d in docs}), source_count)
        self.assertEqual(sum(int(d['evidence_count']) for d in docs), evidence_count)
        self.assertEqual(len({d['bank'] for d in docs}), bank_count)
        for row in docs:
            self.assertIn('publication_date',row)
            self.assertIn('extraction_status',row)

    def test_04_reject_unsupported_and_invalid_upload(self):
        with tempfile.TemporaryDirectory() as d,patch.object(app,'PROJECT',Path(d)):
            with self.assertRaises(ValueError):app.ingest_files('UNKNOWN',[('x.pdf',b'%PDF-1.7')])
            with self.assertRaises(ValueError):app.ingest_files('USB_AVVANCE',[('x.exe',b'binary')])
            with self.assertRaises(ValueError):app.ingest_files('USB_AVVANCE',[('x.pdf',b'bad')])

    def test_05_sanitize_upload_path_and_dedupe(self):
        with tempfile.TemporaryDirectory() as d,patch.object(app,'PROJECT',Path(d)):
            body=b'%PDF-1.7\nexample'
            saved1=app.ingest_files('USB_AVVANCE',[('../../demo.pdf',body)])
            saved2=app.ingest_files('USB_AVVANCE',[('../../demo.pdf',body)])
            self.assertEqual(saved1,saved2)
            self.assertEqual(len(list((Path(d)/'data'/'US_Bancorp').rglob('*.pdf'))),1)
            self.assertFalse((Path(d)/'demo.pdf').exists())

    def test_06_no_api_called_for_bad_initiative(self):
        with patch.object(app,'_run') as run:
            with self.assertRaises(ValueError):app.process('UNKNOWN')
            run.assert_not_called()

    def test_07_processing_calls_phase2_only_on_explicit_action(self):
        called=[]
        def fake_run(*args,**kwargs):
            called.append(tuple(args));return 'safe mock output'
        with patch.object(app,'_run',side_effect=fake_run),patch.object(app,'sync',return_value='SQLite OK'):
            output=app.process('USB_AVVANCE',max_groups=2,parse=True)
        self.assertEqual(called[0][0],'code/extract.py')
        self.assertEqual(called[1][:2],('code/phase2.py','extract'))
        self.assertNotIn('--refresh',called[1])
        self.assertIn('SQLite OK',output)

    def test_08_no_fabricated_approved_matches(self):
        if not self.db.exists():self.skipTest('Run database sync --apply first')
        for r in app.inventory(self.db):
            approved,_=app.approved_view(r['initiative_id'],self.db)
            if r['initiative_id'] in app.PILOTS and len(approved)<2:
                with patch.object(app,'_run') as runner:
                    self.assertIn('at least two approved',app.match_approved(r['initiative_id'],self.db))
                    runner.assert_not_called()

    def test_09_sqlite_not_mutated_by_read_only_research(self):
        if not self.db.exists():self.skipTest('Run database sync --apply first')
        with closing(sqlite3.connect(self.db)) as con:
            first=con.total_changes
        app.inventory(self.db);app.approved_view(None,self.db)
        with closing(sqlite3.connect(self.db)) as con:
            second=con.total_changes
        self.assertEqual(first,second)

    def test_10_ai_matching_appends_only_pending_and_keeps_old_rows(self):
        if not self.db.exists():self.skipTest('Run database sync --apply first')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'output';out.mkdir()
            shutil.copy2(self.db,out/'research.sqlite3')
            original=app.PROJECT/'output'/'ai_matches.csv'
            if not original.is_file():self.skipTest('Missing existing match CSV')
            shutil.copy2(original,out/'ai_matches.csv')
            old=(out/'ai_matches.csv').read_bytes()
            def fake_run(*args,**kwargs):
                temp_csv=Path(args[args.index('--matches')+1])
                with temp_csv.open(newline='',encoding='utf-8-sig') as f:
                    reader=csv.DictReader(f);fields=reader.fieldnames;rows=list(reader)
                baseline=next(c for c in app.rs.list_claims(out/'research.sqlite3','BAC_CASHPRO_CHAT') if c['review_status']=='APPROVED')
                follows=[c for c in app.rs.list_claims(out/'research.sqlite3','BAC_CASHPRO_CHAT') if c['review_status']=='APPROVED' and c['claim_id']!=baseline['claim_id']]
                extra=dict.fromkeys(fields,'');extra.update(match_id='test_pending_unique_0001',
                    initiative_id='BAC_CASHPRO_CHAT',bank='Bank_of_America',
                    baseline_claim_id=baseline['claim_id'],followup_claim_id=follows[0]['claim_id'],
                    review_status='PENDING_HUMAN_REVIEW')
                rows.append(extra)
                with temp_csv.open('w',newline='',encoding='utf-8') as f:
                    writer=csv.DictWriter(f,fields);writer.writeheader();writer.writerows(rows)
                return 'test mock, no API'
            with patch.object(app,'PROJECT',root),patch.object(app,'_run',side_effect=fake_run),patch.object(app,'sync',return_value='SYNC CHECKED'):
                output=app.match_approved('BAC_CASHPRO_CHAT',out/'research.sqlite3')
            self.assertIn('1 new preliminary',output)
            with (out/'ai_matches.csv').open(newline='',encoding='utf-8-sig') as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(rows[-1]['review_status'],'PENDING_HUMAN_REVIEW')
            self.assertEqual(rows[-1]['match_id'],'test_pending_unique_0001')
            self.assertEqual(len(rows),len(list(csv.DictReader(io.StringIO(old.decode('utf-8-sig')))))+1)
            self.assertTrue(list(out.glob('ai_matches.before-app-*.csv')))

    def test_10_upload_accepts_html_without_api(self):
        with tempfile.TemporaryDirectory() as d,patch.object(app,'PROJECT',Path(d)):
            path=app.ingest_files('CITI_TOKEN_SERVICES',[('example.html',b'<html><body>Example</body></html>')])[0]
            self.assertTrue((Path(d)/path).exists())


if __name__=='__main__':
    unittest.main(verbosity=2)
