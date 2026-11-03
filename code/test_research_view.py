#!/usr/bin/env python3
"""Milestone C source-backed viewer / review history tests. No API or SQLite writes."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from research_schema import ResearchBatch, audit_batch
from research_view import (build_lookup, evidence_rows, findings_for, last_reviews,
                           load_reviews, read_result, result_summary, write_review)

ROOT = HERE.parent
EXAMPLES = ROOT / 'output'


class ViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cash_path = EXAMPLES / 'cashpro_milestone_b_v0_5_rechecked.json'
        cls.citi_path = EXAMPLES / 'citidirect_milestone_b_v0_5_rechecked.json'
        if not cls.cash_path.exists() or not cls.citi_path.exists():
            raise RuntimeError('Test requires v0.5 sample JSON in output/.')
        cls.cash, cls.cash_audit, cls.cash_diag = read_result(cls.cash_path)
        cls.citi, cls.citi_audit, cls.citi_diag = read_result(cls.citi_path)

    def test_01_loads_real_cashpro_with_recomputed_audit(self):
        self.assertEqual(len(self.cash.evidence), 27)
        self.assertEqual(len(self.cash.initiatives), 6)
        self.assertEqual(len(self.cash.links), 1)
        self.assertEqual(self.cash_audit['batch_id'], self.cash.batch_id)
        self.assertEqual(len(self.cash_audit['blocked_ids']), 0)

    def test_02_loads_real_citidirect(self):
        self.assertEqual(len(self.citi.evidence), 18)
        self.assertEqual(len(self.citi.links), 2)
        self.assertEqual(len(self.citi_audit['blocked_ids']), 0)

    def test_03_correct_product_name_and_kpis_not_merged(self):
        lookup = build_lookup(self.cash)
        stats = [e for e in self.cash.evidence if (e.metric_value or '').strip()]
        chat = [e for e in stats if lookup['initiatives'][e.initiative_id].canonical_name == 'CashPro Chat']
        search = [e for e in stats if lookup['initiatives'][e.initiative_id].canonical_name == 'CashPro Search']
        self.assertTrue(any('21%' in e.metric_value for e in chat))
        self.assertFalse(any('18 million' in e.metric_value for e in chat))
        self.assertTrue(any('18 million' in e.metric_value for e in search))

    def test_04_timeline_rows_sorted(self):
        rows = evidence_rows(self.citi)
        self.assertEqual(len(rows), 18)
        self.assertEqual([r['date'] for r in rows], sorted(r['date'] for r in rows))
        self.assertIn('Citi Integrator', [r['initiative'] for r in rows])

    def test_05_warning_counts_are_unique_evidence(self):
        summary = result_summary(self.cash, self.cash_audit)
        self.assertEqual(summary['evidence'], 27)
        self.assertEqual(summary['review_items'], len(set(self.cash_audit['review_ids'])))
        self.assertEqual(summary['blocked'], 0)

    def test_06_finding_lookup_correct_id(self):
        target = self.cash_audit['review_ids'][0]
        flags = findings_for(self.cash_audit, target)
        self.assertTrue(flags)
        self.assertTrue(all(f['target_id'] == target for f in flags))

    def test_07_append_only_review_cannot_change_input(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'review.jsonl'
            before = self.cash_path.read_bytes()
            target = self.cash.evidence[0].evidence_id
            r1 = write_review(path, self.cash, target_type='EVIDENCE',
                              target_id=target, decision='CORRECT', reviewer_id='Human01')
            r2 = write_review(path, self.cash, target_type='EVIDENCE',
                              target_id=target, decision='INCORRECT', reviewer_id='Human01',
                              rationale='Document context assigns this fact differently.')
            history = load_reviews(path, batch_id=self.cash.batch_id)
            self.assertEqual(len(history), 2)
            self.assertNotEqual(r1.decision_id, r2.decision_id)
            self.assertEqual(r2.previous_version, r1.decision_id)
            self.assertEqual(last_reviews(history)[('EVIDENCE', target)].decision.value, 'INCORRECT')
            self.assertEqual(before, self.cash_path.read_bytes())

    def test_08_invalid_targets_not_saved(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'reviews.jsonl'
            with self.assertRaises(ValueError):
                write_review(path, self.cash, target_type='EVIDENCE', target_id='fake',
                             decision='CORRECT', reviewer_id='Human')
            self.assertFalse(path.exists())

    def test_09_incorrect_requires_reason(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'reviews.jsonl'
            with self.assertRaises(ValueError):
                write_review(path, self.cash, target_type='EVIDENCE',
                             target_id=self.cash.evidence[0].evidence_id,
                             decision='INCORRECT', reviewer_id='Human')
            self.assertFalse(path.exists())

    def test_10_revision_is_scoped_by_batch(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'reviews.jsonl'
            a = write_review(path, self.cash, target_type='EVIDENCE',
                             target_id=self.cash.evidence[0].evidence_id,
                             decision='UNCERTAIN', reviewer_id='Human')
            b = write_review(path, self.citi, target_type='EVIDENCE',
                             target_id=self.citi.evidence[0].evidence_id,
                             decision='CORRECT', reviewer_id='Human')
            self.assertEqual(len(load_reviews(path, batch_id=self.cash.batch_id)), 1)
            self.assertEqual(len(load_reviews(path, batch_id=self.citi.batch_id)), 1)

    def test_11_corrupt_log_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'reviews.jsonl'
            path.write_text('{bad json}\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'line 1'):
                load_reviews(path)

    def test_12_mismatched_companion_audit_refused(self):
        with tempfile.TemporaryDirectory() as d:
            result = Path(d) / 'sample.json'
            result.write_bytes(self.cash_path.read_bytes())
            diag = Path(d) / 'sample.audit.json'
            diag.write_text(json.dumps({'audit':{'batch_id':'mismatch'}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'different batch'):
                read_result(result)

    def test_13_absent_companion_is_fine_but_audit_recomputed(self):
        with tempfile.TemporaryDirectory() as d:
            result = Path(d) / 'sample.json'
            result.write_bytes(self.citi_path.read_bytes())
            batch, audit, diag = read_result(result)
            self.assertEqual(batch.batch_id, audit['batch_id'])
            self.assertEqual(diag, {})

    def test_14_link_and_coding_review_valid(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / 'reviews.jsonl'
            for type_, id_ in [('LINK',self.cash.links[0].link_id),
                               ('CODING',self.cash.coding[0].coding_id)]:
                write_review(log,self.cash,target_type=type_,target_id=id_,
                             decision='UNCERTAIN',reviewer_id='Reviewer02')
            self.assertEqual(len(load_reviews(log)),2)

    def test_15_ui_source_compiles(self):
        import ast
        src = (ROOT/'demo'/'research_app.py').read_text(encoding='utf-8')
        ast.parse(src)
        self.assertIn('OpenAIExtractor', src)
        self.assertIn('st.file_uploader',src)


if __name__=='__main__':
    unittest.main(verbosity=2)
