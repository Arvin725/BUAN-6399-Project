"""Regression tests for same-upload, date-limited historical comparisons.

Tests use synthetic bank documents and a fake extractor; no AI API or user data.
"""
import tempfile
import unittest
from pathlib import Path

from app_service import historical_candidates, process_job, result, submit_job
from research_pipeline import publication_date


EARLIER_QUOTE = (
    "Wells Fargo announced that Fargo, a new virtual assistant, "
    "is set to roll out to customers in the coming months."
)
LATER_QUOTE = (
    "Our virtual assistant Fargo, which handled nearly 600 million "
    "autonomous customer interactions in 2025, enhancing personalization and efficiency."
)
EARLIER = ("News Details WELLS FARGO NEW VIRTUAL ASSISTANT "
           "10/24/2022 | Share " + EARLIER_QUOTE).encode('utf-8')
LATER = ("2025 Annual Report. Wells Fargo. Fargo AI Virtual Assistant. "
         + LATER_QUOTE).encode('utf-8')


def fake_extractor(model):
    class Fake:
        def extract(self, payload):
            items = []
            evidence = []
            for source in payload['sources']:
                text = source['text']
                sid = source['section_id']
                if EARLIER_QUOTE in text:
                    items.append({'name': 'Fargo', 'bank': 'Wells Fargo', 'aliases': []})
                    evidence.append({
                        'section_id': sid, 'quote': EARLIER_QUOTE, 'initiative': 'Fargo',
                        'type': 'COMMITMENT', 'commitment': {
                            'specificity': 1, 'success_metric': 0, 'timeframe': 0,
                            'rollout': 'PHASED', 'governance': 0, 'tracking': 0,
                            'rationale': 'The announcement promises a future customer rollout.'}})
                if LATER_QUOTE in text:
                    items.append({'name': 'Fargo', 'bank': 'Wells Fargo', 'aliases': []})
                    evidence.append({'section_id': sid, 'quote': LATER_QUOTE,
                                     'initiative': 'Fargo', 'type': 'ADOPTION',
                                     'metric_name': 'Autonomous customer interactions',
                                     'metric_value': 'nearly 600 million', 'metric_period': '2025'})
            return {'initiatives': items, 'evidence': evidence}
    return Fake()


class CrossDocumentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'test.sqlite3'
        self.upload_root = Path(tmp.name) / 'uploads'

    def run_job(self, files):
        job_id = submit_job(files, db=self.db, upload_root=self.upload_root)
        outcome = process_job(job_id, db=self.db, extractor_factory=fake_extractor)
        self.assertEqual(outcome['status'], 'PRELIMINARY')
        return job_id

    def test_publication_date_article_dateline_not_browser_capture(self):
        self.assertEqual(str(publication_date(b'', '.pdf',
                         '2026/11/1 printed header ' + EARLIER.decode())), '2022-10-24')
        self.assertIsNone(publication_date(b'', '.pdf',
                          '2026/11/1 printed header; 2025 Annual Report'))

    def test_same_upload_discovers_dated_press_release_and_later_usage(self):
        job = self.run_job([('2022_fargo.txt', EARLIER), ('2025_annual.txt', LATER)])
        batch, audit, diag = result(job, self.db)
        self.assertEqual(len(batch.documents), 2)
        self.assertEqual(len(batch.evidence), 2)
        self.assertEqual(str(batch.documents[0].publication_date), '2022-10-24')
        self.assertIsNone(batch.documents[1].publication_date)
        candidates = historical_candidates(job, self.db)
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate['earlier_job'], job)
        self.assertEqual(candidate['later_job'], job)
        self.assertEqual(candidate['earlier_type'], 'COMMITMENT')
        self.assertEqual(candidate['later_type'], 'ADOPTION')
        self.assertEqual(candidate['temporal_basis'], 'YEAR_LEVEL')
        self.assertIn('2025', candidate['later_date'])
        self.assertEqual(candidate['status'], 'CANDIDATE_NEEDS_REVIEW')
        self.assertIn('not proof', candidate['limitation'])

    def test_separate_uploads_discover_same_relation(self):
        older = self.run_job([('2022_fargo.txt', EARLIER)])
        later = self.run_job([('2025_annual.txt', LATER)])
        candidates = historical_candidates(later, self.db)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['earlier_job'], older)
        self.assertEqual(candidates[0]['later_job'], later)

    def test_legacy_batch_without_saved_date_can_recover_article_dateline(self):
        older = self.run_job([('2022_fargo.txt', EARLIER)])
        later = self.run_job([('2025_annual.txt', LATER)])
        # Simulate old analysis metadata missing an official numeric dateline.
        from app_service import connect
        import json
        with connect(self.db) as con:
            row = con.execute('SELECT batch_json FROM app_batches WHERE job_id=?', (older,)).fetchone()
            payload = json.loads(row['batch_json'])
            payload['documents'][0]['publication_date'] = None
            for item in payload['evidence']:
                item['publication_date'] = None
            con.execute('UPDATE app_batches SET batch_json=? WHERE job_id=?',
                        (json.dumps(payload), older))
        candidates = historical_candidates(later, self.db)
        self.assertEqual(len(candidates), 1)
        self.assertIn('2022-10-24', candidates[0]['earlier_date'])

    def test_company_legal_suffix_variant_matches_with_same_product(self):
        import json
        from app_service import connect
        older = self.run_job([('2022_fargo.txt', EARLIER)])
        later = self.run_job([('2025_annual.txt', LATER)])
        with connect(self.db) as con:
            row = con.execute('SELECT batch_json FROM app_batches WHERE job_id=?', (older,)).fetchone()
            payload = json.loads(row['batch_json'])
            payload['initiatives'][0]['bank_name'] = 'Wells Fargo & Company'
            con.execute('UPDATE app_batches SET batch_json=? WHERE job_id=?',
                        (json.dumps(payload), older))
        matches = historical_candidates(later, self.db)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['earlier_job'], older)

    def test_do_not_equate_related_but_distinct_bank_brands(self):
        from app_service import _bank_identity
        self.assertEqual(_bank_identity('Wells Fargo & Company'), _bank_identity('Wells Fargo'))
        self.assertNotEqual(_bank_identity('Wells Fargo Advisors'), _bank_identity('Wells Fargo'))
        self.assertNotEqual(_bank_identity('Wells Fargo Bank'), _bank_identity('Wells Fargo'))

    def test_same_bank_does_not_mean_same_initiative(self):
        unrelated = LATER.replace(b'Fargo AI Virtual Assistant', b'Atlas AI Assistant').replace(
            b'Our virtual assistant Fargo,', b'Our virtual assistant Atlas,')
        job = self.run_job([('2022_fargo.txt', EARLIER), ('2025_report.txt', unrelated)])
        self.assertEqual(historical_candidates(job, self.db), [])


if __name__ == '__main__':
    unittest.main()
