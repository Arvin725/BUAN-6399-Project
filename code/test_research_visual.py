#!/usr/bin/env python3
"""Offline regression tests for the visual research dashboard's data semantics."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0,str(HERE))

from research_schema import ResearchBatch, audit_batch
from research_view import read_result
from research_visual import (chronological_events, commitment_cards,
                             evidence_status, initiative_counts, issues_for_evidence,
                             kpi_records, safe_dataset_info, source_banks, summary,
                             term, type_counts)


class VisualDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path_cash = ROOT/"output"/"cashpro_milestone_b_v0_5_rechecked.json"
        cls.path_citi = ROOT/"output"/"citidirect_milestone_b_v0_5_rechecked.json"
        if not cls.path_cash.is_file() or not cls.path_citi.is_file():
            raise unittest.SkipTest("v0.5 source-backed pilot JSON files not present; visual tests require the supplied pilot results")
        cls.cash,cls.cash_audit,_=read_result(cls.path_cash)
        cls.citi,cls.citi_audit,_=read_result(cls.path_citi)

    def test_01_cashpro_counts_are_truthful(self):
        s=summary(self.cash,self.cash_audit)
        self.assertEqual((s['documents'],s['initiatives'],s['evidence'],s['review_items']), (2,6,27,8))
        self.assertEqual(s['blocked'],0)

    def test_02_citidirect_counts_are_truthful(self):
        s=summary(self.citi,self.citi_audit)
        self.assertEqual((s['documents'],s['initiatives'],s['evidence'],s['review_items']), (2,2,18,13))

    def test_03_chart_counts_reconcile_evidence(self):
        for b in (self.cash,self.citi):
            self.assertEqual(sum(row['count'] for row in type_counts(b)),len(b.evidence))
            self.assertEqual(sum(row['evidence'] for row in initiative_counts(b)),len(b.evidence))

    def test_04_no_fake_zero_count_ignored_evidence(self):
        self.assertTrue(all(r['count']>0 for r in type_counts(self.cash)))

    def test_05_dates_are_publication_dates_not_observation_period(self):
        events=chronological_events(self.cash)
        for e in events:
            self.assertEqual(e['when'].isoformat(),e['date'])
        self.assertEqual(len(events),27)

    def test_06_metrics_are_never_aggregated_by_percent(self):
        metrics=kpi_records(self.cash)
        self.assertTrue(any(m['value']=='41%' for m in metrics))
        self.assertTrue(any(m['value']=='21%' for m in metrics))
        self.assertTrue(all('value' in m and 'period' in m for m in metrics))
        self.assertNotIn('comparison_growth',metrics[0])

    def test_07_cashpro_chat_and_search_remain_separate(self):
        chat=kpi_records(self.cash,'CashPro Chat')
        search=kpi_records(self.cash,'CashPro Search')
        self.assertTrue(any(m['value']=='21%' for m in chat))
        self.assertTrue(any(m['value']=='18 million' for m in search))
        self.assertFalse(any(m['value']=='18 million' for m in chat))

    def test_08_narrowing_initiative_never_increases_counts(self):
        all_rows=chronological_events(self.cash)
        for ini in self.cash.initiatives:
            selected=chronological_events(self.cash,ini.canonical_name)
            self.assertLessEqual(len(selected),len(all_rows))
            self.assertTrue(all(r['initiative']==ini.canonical_name for r in selected))

    def test_09_missing_kpi_period_is_preserved(self):
        metrics=kpi_records(self.cash)
        self.assertTrue(any(m['period']=='' for m in metrics))

    def test_10_commitments_not_confused_with_deployments(self):
        for batch in [self.cash,self.citi]:
            promises=commitment_cards(batch)
            self.assertEqual(len(promises),len(batch.coding))
            ids={e.evidence_id for e in batch.evidence if e.evidence_type.value=='COMMITMENT'}
            self.assertTrue(all(p['evidence_id'] in ids for p in promises))

    def test_11_no_followup_does_not_claim_failed_commitment(self):
        self.assertTrue(any(not r['has_candidate_followup'] for r in commitment_cards(self.cash)))

    def test_12_issue_flags_display_plain_language(self):
        e=self.cash_audit['review_ids'][0]
        names=issues_for_evidence(self.cash_audit,e,'zh')
        self.assertTrue(names)
        self.assertTrue(all('_' not in name for name in names))
        self.assertEqual(evidence_status(self.cash_audit,e),'REVIEW')

    def test_13_date_and_bank_label_from_source(self):
        info=safe_dataset_info(self.cash,self.path_cash.name)
        self.assertIn('Bank of America',info['bank'])
        self.assertEqual(info['period'],'2023–2025')

    def test_14_exact_source_is_recomputed(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/self.path_cash.name
            dest.write_bytes(self.path_cash.read_bytes())
            fresh,audit,_=read_result(dest)
            self.assertEqual(fresh.batch_id,self.cash.batch_id)
            self.assertEqual(audit['review_ids'],self.cash_audit['review_ids'])

    def test_15_label_translation_is_deterministic(self):
        self.assertEqual(term('COMMITMENT','zh'),'未來承諾')
        self.assertEqual(term('COMMITMENT','en'),'Future commitment')

    def test_16_file_integrity_unchanged_after_presentation_reads(self):
        before=self.path_cash.read_bytes()
        _=summary(self.cash,self.cash_audit)
        _=commitment_cards(self.cash)
        _=kpi_records(self.cash)
        self.assertEqual(before,self.path_cash.read_bytes())


if __name__=='__main__':
    unittest.main(verbosity=2)
