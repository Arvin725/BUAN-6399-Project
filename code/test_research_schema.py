#!/usr/bin/env python3
"""Milestone A regression tests. NO OpenAI calls and NO writes to live SQLite.

From project root:
    uv run python code/test_research_schema.py

Uses temporary SQLite copied from output/research.sqlite3 for the migration tests.
The four uploaded original documents are checked when found in data/.
"""
from __future__ import annotations

import copy
from contextlib import closing
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError
from research_schema import (
    ResearchBatch, ReviewDecision, SupportStatus, OutcomeSignal, EvidenceStatus,
    Comparable, Chronology, audit_batch, metric_compatibility, sha256,
)
import research_store as store

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'data' / 'annotations' / 'milestone_a_pilot_cases_v0_1.json'


def base_data():
    return ResearchBatch.model_validate_json(FIXTURE.read_text(encoding='utf-8'))


def changes(batch, *, ev_id=None, link_id=None, **fields):
    data = batch.model_dump(mode='json')
    if ev_id:
        for row in data['evidence']:
            if row['evidence_id'] == ev_id:
                row.update(fields)
                if 'verbatim_quote' in fields and 'quote_hash' not in fields:
                    row['quote_hash'] = sha256(row['verbatim_quote'])
                break
    if link_id:
        for row in data['links']:
            if row['link_id'] == link_id:
                row.update(fields)
                break
    return ResearchBatch.model_validate(data)


class SchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.batch = base_data()
        cls.ev = {e.evidence_id: e for e in cls.batch.evidence}

    def test_01_pilot_fixture_valid_but_preliminary(self):
        self.assertEqual(len(self.batch.documents), 4)
        self.assertEqual(len(self.batch.evidence), 11)
        self.assertEqual(len(self.batch.coding), 2)
        self.assertEqual(len(self.batch.links), 4)
        audit = audit_batch(self.batch)
        self.assertTrue(audit.passes)
        self.assertTrue(audit.review_ids)  # Full-document coverage and some scope still need review.
        self.assertTrue(all(e.extraction_status == EvidenceStatus.PRELIMINARY for e in self.batch.evidence))

    def test_02_t01_deployment_not_future_commitment(self):
        self.assertEqual(self.ev['B23_DEP'].evidence_type.value, 'DEPLOYMENT')
        self.assertFalse(any(c.evidence_id == 'B23_DEP' for c in self.batch.coding))

    def test_03_t02_differently_based_chat_kpis_not_comparable(self):
        self.assertEqual(metric_compatibility(self.ev['B23_41'], self.ev['B25_21']), Comparable.NOT_COMPARABLE)
        link = next(l for l in self.batch.links if l.link_id == 'LINK_B_KPI_NONCOMP')
        self.assertEqual(link.metric_comparability, Comparable.NOT_COMPARABLE)

    def test_04_t03_cashpro_search_not_chat(self):
        self.assertEqual(self.ev['B25_SEARCH'].initiative_id, 'B_SEARCH')
        wrong = changes(self.batch, ev_id='B25_SEARCH', initiative_id='B_CHAT')
        self.assertIn('B25_SEARCH', audit_batch(wrong).blocked_ids)

    def test_05_t04_credit_inquiry_commitment_has_no_outcome_yet(self):
        c = next(c for c in self.batch.coding if c.evidence_id == 'B25_PLAN')
        self.assertEqual(c.outcome_signal, OutcomeSignal.NOT_YET_EVALUABLE)
        self.assertEqual((c.specificity, c.success_metric, c.timeframe), (1, 0, 0))

    def test_06_t05_citi_us_active_use_vs_global_coverage(self):
        self.assertEqual(metric_compatibility(self.ev['C23_US'], self.ev['C25_57']), Comparable.NOT_COMPARABLE)
        self.assertIn('US', self.ev['C23_US'].metric_population)
        self.assertIn('Global', self.ev['C25_57'].metric_population)

    def test_07_t06_pilot_and_later_market_rollout_not_deadline_proof(self):
        l = next(l for l in self.batch.links if l.link_id == 'LINK_C_PILOT_FOLLOW')
        self.assertEqual(l.link_type.value, 'COMMITMENT_TO_FOLLOWUP')
        self.assertEqual(l.chronology_status, Chronology.AFTER)
        self.assertIn('not establish', l.limitations)

    def test_08_nonexistent_exact_quote_is_blocked(self):
        wrong = changes(self.batch, ev_id='B23_41', verbatim_quote='Chat volume increased by 9000% after the rollout.')
        self.assertIn('B23_41', audit_batch(wrong).blocked_ids)

    def test_09_numeric_value_not_in_quote_requires_review(self):
        wrong = changes(self.batch, ev_id='B23_41', metric_value='999%')
        findings = audit_batch(wrong).findings
        self.assertTrue(any(f.code == 'METRIC_NOT_IN_QUOTE' and f.target_id == 'B23_41' for f in findings))
        self.assertNotIn('B23_41', audit_batch(wrong).blocked_ids)

    def test_10_wrong_source_locator_is_blocked(self):
        wrong = changes(self.batch, ev_id='B23_41', source_locator='第 999 頁')
        self.assertIn('B23_41', audit_batch(wrong).blocked_ids)

    def test_11_forged_quote_hash_fails_schema(self):
        with self.assertRaises(ValidationError):
            changes(self.batch, ev_id='B23_41', quote_hash='f'*64)

    def test_12_different_initiatives_cannot_be_matched(self):
        wrong = changes(self.batch, link_id='LINK_B_DEP_FOLLOW', to_evidence_id='B25_SEARCH')
        self.assertIn('LINK_B_DEP_FOLLOW', audit_batch(wrong).blocked_ids)

    def test_13_invented_kpi_comparability_is_blocked(self):
        wrong = changes(self.batch, link_id='LINK_C_KPI_NONCOMP', metric_comparability='COMPARABLE')
        self.assertIn('LINK_C_KPI_NONCOMP', audit_batch(wrong).blocked_ids)

    def test_14_deployment_to_commitment_misclassification_is_blocked(self):
        wrong = changes(self.batch, link_id='LINK_B_DEP_FOLLOW', link_type='COMMITMENT_TO_FOLLOWUP')
        self.assertIn('LINK_B_DEP_FOLLOW', audit_batch(wrong).blocked_ids)

    def test_15_later_document_reporting_older_observation_cannot_pass_chronology(self):
        wrong = changes(self.batch, ev_id='B25_21', observation_period_end='2022-12-31')
        report = audit_batch(wrong)
        self.assertIn('LINK_B_DEP_FOLLOW', report.blocked_ids)
        self.assertIn('LINK_B_KPI_NONCOMP', report.blocked_ids)

    def test_16_invalid_success_metric_coding_is_rejected(self):
        data = self.batch.model_dump(mode='json')
        data['coding'][0]['success_metric'] = 3
        with self.assertRaises(ValidationError):
            ResearchBatch.model_validate(data)

    def test_17_approved_status_cannot_be_self_issued_by_ai_batch(self):
        with self.assertRaises(ValidationError):
            changes(self.batch, ev_id='B23_DEP', extraction_status='APPROVED')

    def test_18_source_quick_check_matches_actual_original_documents(self):
        # This is a source-fidelity spot check, NOT exhaustive gold-dataset coverage.
        import document_ai
        folders = {'B23':'Bank_of_America', 'B25':'Bank_of_America',
                   'C23':'Citi','C25':'Citi'}
        evidence_by_doc = {}
        for e in self.batch.evidence:
            evidence_by_doc.setdefault(e.document_id, []).append(e)
        for d in self.batch.documents:
            original = ROOT / 'data' / folders[d.document_id] / d.filename
            if not original.exists():
                self.skipTest(f'Original file not available: {original}')
            raw = original.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), d.file_sha256)
            sections, _ = document_ai._to_sections(d.filename, raw, 1)
            for e in evidence_by_doc[d.document_id]:
                self.assertTrue(any(e.verbatim_quote in s.text and e.source_locator == s.locator
                                    for s in sections), f'Bad provenance: {e.evidence_id}')

    def test_19_multiple_products_in_same_quote_requires_review(self):
        data = self.batch.model_dump(mode='json')
        for row in data['evidence']:
            if row['evidence_id'] == 'B25_SEARCH':
                row['verbatim_quote'] = 'CashPro Chat and CashPro Search were discussed together.'
                row['quote_hash'] = sha256(row['verbatim_quote'])
                row['metric_value'] = None
                row['metric_name'] = None
                row['metric_period'] = None
        for row in data['source_sections']:
            if row['section_id'] == 'S_B25_SEARCH':
                row['text'] = 'CashPro Chat and CashPro Search were discussed together.'
        modified = ResearchBatch.model_validate(data)
        codes = [f.code for f in audit_batch(modified).findings if f.target_id == 'B25_SEARCH']
        self.assertIn('MULTIPLE_PRODUCTS_IN_QUOTE', codes)
        self.assertNotIn('OTHER_PRODUCT_NAMED', codes)

    def test_19b_missing_kpi_fields_do_not_prove_comparability(self):
        a = changes(self.batch, ev_id='B23_41', metric_denominator=None)
        b = {e.evidence_id: e for e in a.evidence}
        self.assertNotEqual(metric_compatibility(b['B23_41'], b['B25_21']), Comparable.COMPARABLE)


class DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.batch = base_data()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'research.sqlite3'
        existing = ROOT / 'output' / 'research.sqlite3'
        # Snapshot through SQLite backup API avoids copying a possibly live WAL snapshot.
        with closing(sqlite3.connect(existing.resolve().as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(self.db)) as target:
                source.backup(target)
        # Test even if the user's real DB has ALREADY been migrated: remove only
        # v2 tables from this throwaway SQLite COPY. Never touch source DB.
        with closing(sqlite3.connect(self.db)) as temp_con:
            temp_con.execute('PRAGMA foreign_keys=OFF')
            names = [x[0] for x in temp_con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'r2_%'")]
            for name in names:
                temp_con.execute(f'DROP TABLE IF EXISTS {name}')
            temp_con.commit()

    def test_20_migration_dry_run_does_not_write(self):
        status = store.get_status(self.db)
        self.assertFalse(status['v2_schema_installed'])
        dry = store.migrate(self.db)
        self.assertTrue(dry['dry_run'])
        self.assertFalse(store.get_status(self.db)['v2_schema_installed'])

    def test_21_migration_preserves_legacy_tables_and_user_version(self):
        old = store.get_status(self.db)
        new = store.migrate(self.db, apply=True)
        self.assertEqual(old['legacy_counts'], new['legacy_counts'])
        self.assertEqual(old['legacy_user_version'], new['legacy_user_version'])
        self.assertEqual(new['integrity_check'], 'ok')
        self.assertTrue(new['v2_schema_installed'])
        self.assertEqual(store.migrate(self.db, apply=True)['v2_counts'], new['v2_counts'])

    def test_22_import_requires_apply_and_migration(self):
        with self.assertRaises(store.StoreError):
            store.insert_batch(self.db, self.batch, apply=True)
        store.migrate(self.db, apply=True)
        self.assertTrue(store.insert_batch(self.db, self.batch)['dry_run'])
        self.assertEqual(store.get_status(self.db)['v2_counts']['r2_evidence'],0)

    def test_23_import_is_idempotent_without_changing_legacy_data(self):
        store.migrate(self.db, apply=True)
        before = store.get_status(self.db)['legacy_counts']
        store.insert_batch(self.db, self.batch, apply=True)
        store.insert_batch(self.db, self.batch, apply=True)
        after = store.get_status(self.db)
        self.assertEqual(before,after['legacy_counts'])
        self.assertEqual(after['v2_counts']['r2_evidence'],11)
        self.assertEqual(after['v2_counts']['r2_links'],4)
        with closing(store.connect(self.db)) as con:
            self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_24_changed_imported_record_refused_and_preserved(self):
        store.migrate(self.db, apply=True)
        store.insert_batch(self.db, self.batch, apply=True)
        changed = changes(self.batch, ev_id='B23_41', metric_qualifier='AUDIT CHANGE')
        with self.assertRaises(store.StoreError):
            store.insert_batch(self.db, changed, apply=True)
        with closing(store.connect(self.db)) as con:
            saved = con.execute("SELECT payload_json FROM r2_evidence WHERE id='B23_41'").fetchone()[0]
            self.assertNotIn('AUDIT CHANGE',saved)

    def test_25_review_is_append_only_and_does_not_overwrite_ai_source(self):
        store.migrate(self.db, apply=True)
        store.insert_batch(self.db, self.batch, apply=True)
        with closing(store.connect(self.db)) as con:
            original = con.execute("SELECT payload_json FROM r2_evidence WHERE id='B25_43'").fetchone()[0]
        review = ReviewDecision(decision_id='REV_001', target_type='EVIDENCE',target_id='B25_43',
            decision='CORRECT',reviewer_id='human_test',reviewed_at='2026-11-03T01:00:00Z')
        store.record_review(self.db, review)
        with closing(store.connect(self.db)) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM r2_review_events').fetchone()[0],1)
            self.assertEqual(con.execute("SELECT payload_json FROM r2_evidence WHERE id='B25_43'").fetchone()[0],original)

    def test_26_missing_review_target_is_rejected(self):
        store.migrate(self.db, apply=True)
        review = ReviewDecision(decision_id='REV_FAKE', target_type='EVIDENCE',target_id='MISSING',
            decision='CORRECT',reviewer_id='human_test',reviewed_at='2026-11-03T01:00:00Z')
        with self.assertRaises(store.StoreError):
            store.record_review(self.db, review)

    def test_27_blocked_source_cannot_enter_database(self):
        store.migrate(self.db, apply=True)
        wrong = changes(self.batch, ev_id='B25_43', verbatim_quote='Unsupported number: 999%')
        with self.assertRaises(store.StoreError):
            store.insert_batch(self.db, wrong, apply=True)
        self.assertEqual(store.get_status(self.db)['v2_counts']['r2_evidence'],0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
