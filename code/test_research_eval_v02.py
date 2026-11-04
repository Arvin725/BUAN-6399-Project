"""Milestone 2 source-grounded evaluation tests, no API or production DB writes."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from contextlib import closing
import unittest
from pathlib import Path

from research_eval import read_cases, verify_source_anchors, evaluate, load_batches_from_db, _matched_source, _check_cases
from research_schema import ResearchBatch, Document, Initiative, SourceSection, Evidence, EvidenceType, ParserStatus

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "data" / "annotations" / "research_eval_seed_v0_1.json"
SOURCE_ROOT = ROOT / "data"


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = read_cases(CASES)
        cls.by_id = {c["case_id"]: c for c in cls.catalog["cases"]}

    def make_batch(self, case_id="WF22_SPANISH", kind="COMMITMENT", product="Fargo", metric=None):
        c = self.by_id[case_id]
        quote = c["quote_anchor"]
        document = Document(document_id="doc1",file_sha256=c["document_sha256"],
                            filename="fixture.pdf",file_type=".pdf",parser_status=ParserStatus.COMPLETE)
        section = SourceSection(document_id="doc1", section_id="sec1",
                                source_locator=f"page {c['page']}",text="Context. " + quote + " Context.")
        initiative = Initiative(initiative_id="i1",canonical_name=product,bank_name="Wells Fargo")
        evidence = Evidence(evidence_id="e1",document_id="doc1",section_id="sec1",source_locator=section.source_locator,
                            initiative_id="i1",verbatim_quote=quote,evidence_type=EvidenceType(kind),
                            metric_name="usage" if metric else None,metric_value=metric)
        return ResearchBatch(batch_id="test",documents=[document],initiatives=[initiative],
                             source_sections=[section],evidence=[evidence])

    def test_seed_is_checked_but_not_approved_gold(self):
        self.assertFalse(self.catalog["exhaustive_annotation"])
        self.assertTrue(all(c["annotation_status"]=="SOURCE_CHECKED_PILOT" for c in self.catalog["cases"]))

    def test_reference_documents_and_pages_verify_when_present(self):
        if not (SOURCE_ROOT / self.catalog["documents"][0]["relative_path"]).exists():
            self.skipTest("Bundled real PDFs absent in patch-only installation")
        self.assertTrue(verify_source_anchors(self.catalog,SOURCE_ROOT)["passed"])

    def test_missing_source_file_is_not_silent_success(self):
        with tempfile.TemporaryDirectory() as temp:
            report = verify_source_anchors(self.catalog,Path(temp))
            self.assertFalse(report["passed"])
            self.assertGreater(len(report["failures"]),0)

    def test_detects_verified_source_anchor_and_type(self):
        outcome = evaluate(self.catalog,[self.make_batch()])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF22_SPANISH")
        self.assertEqual(entry["result"],"MATCHED")
        self.assertIsNone(outcome["precision"])
        self.assertIsNone(outcome["recall"])

    def test_mismatched_evidence_type(self):
        outcome=evaluate(self.catalog,[self.make_batch(kind="CAPABILITY")])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF22_SPANISH")
        self.assertEqual(entry["result"],"WRONG_EVIDENCE_TYPE")

    def test_wrong_initiative_is_explicit(self):
        outcome=evaluate(self.catalog,[self.make_batch(product="Fargo Banking")])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF22_SPANISH")
        self.assertEqual(entry["result"],"WRONG_OR_MISSING_INITIATIVE")

    def test_nonattempted_documents_not_counted_as_missed(self):
        outcome=evaluate(self.catalog,[self.make_batch()])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF25_USAGE")
        self.assertEqual(entry["result"],"NOT_ATTEMPTED")

    def test_negative_attribution_checks(self):
        outcome=evaluate(self.catalog,[self.make_batch("WF25_ZELLE_NOT_FARGO",kind="ADOPTION",product="Fargo")])
        entry=next(x for x in outcome["case_results"] if x["case_id"]=="WF25_ZELLE_NOT_FARGO")
        self.assertEqual(entry["result"],"FORBIDDEN_ATTRIBUTION")
        self.assertEqual(outcome["forbidden_attribution_violations"],1)

    def test_rejects_invalid_reference_without_mutating_it(self):
        cases=json.loads(json.dumps(self.catalog))
        cases["cases"][0]["annotation_status"]="APPROVED_BY_MODEL"
        with self.assertRaises(ValueError):_check_cases(cases)
        self.assertEqual(self.catalog["cases"][0]["annotation_status"],"SOURCE_CHECKED_PILOT")

    def test_source_variant_is_not_called_verbatim(self):
        old = "Client use of CashPro Chat has increased announcement twenty one percent 21% year-over-year,"
        new = "Client use of CashPro Chat has increased 21% year-over-year"
        self.assertEqual(_matched_source(new,old),"SOURCE_VARIANT_OR_PARTIAL_QUOTE")
        self.assertIsNone(_matched_source("Client use of CashPro Chat has increased 22% year-over-year",old))
        self.assertIsNone(_matched_source("Fargo launched new banking product",old))

    def test_negative_count_not_diluted_by_absent_documents(self):
        outcome=evaluate(self.catalog,[self.make_batch("WF25_ZELLE_NOT_FARGO",kind="ADOPTION",product="Zelle")])
        self.assertEqual(outcome["forbidden_attribution_cases_checked"],1)
        self.assertEqual(outcome["forbidden_attribution_violations"],0)

    def test_duplicate_records_from_multiple_snapshots_do_not_inflate(self):
        b=self.make_batch()
        r=evaluate(self.catalog,[b,b])
        self.assertEqual(r["unique_model_records"],1)
        self.assertEqual(r["targeted_required_cases"],4)

    def test_sqlite_snapshot_read_only_and_revisions(self):
        base=self.make_batch()
        newer=self.make_batch(kind="CAPABILITY")
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"check.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE app_batches (job_id TEXT PRIMARY KEY, batch_json TEXT NOT NULL)")
                db.execute("CREATE TABLE app_batch_revisions (job_id TEXT,revision INTEGER,batch_json TEXT)")
                db.execute("INSERT INTO app_batches VALUES (?,?)",("job1",base.model_dump_json()))
                db.execute("INSERT INTO app_batch_revisions VALUES (?,?,?)",("job1",2,newer.model_dump_json()))
            before=path.read_bytes()
            batches=load_batches_from_db(path)
            self.assertEqual(len(batches),1)
            self.assertEqual(batches[0].evidence[0].evidence_type,EvidenceType.CAPABILITY)
            self.assertEqual(before,path.read_bytes())

    def test_no_completed_app_batches_in_legacy_sqlite(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"old.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:db.execute("CREATE TABLE claims (id INTEGER)")
            self.assertEqual(load_batches_from_db(path),[])

    def test_metric_token_is_not_substring_of_another_number(self):
        from research_eval import _metric_token_present
        self.assertFalse(_metric_token_present("600", {"metric_value":"1600", "metric_unit":"interactions"}))
        self.assertTrue(_metric_token_present("600", {"metric_value":"nearly 600", "metric_unit":"million interactions"}))

    def test_gold_approval_needs_two_independent_reviewers(self):
        cases=json.loads(json.dumps(self.catalog))
        cases["cases"][0]["annotation_status"]="ADJUDICATED"
        with self.assertRaisesRegex(ValueError,"second review"):_check_cases(cases)

    def test_exhaustive_cannot_be_declared_from_selected_pilot(self):
        cases=json.loads(json.dumps(self.catalog))
        cases["exhaustive_annotation"]=True
        with self.assertRaisesRegex(ValueError,"FULL_IN_SCOPE"):_check_cases(cases)

    def test_compare_does_not_mislabel_absent_documents_as_regression(self):
        from research_eval import compare_evaluations
        base=evaluate(self.catalog,[self.make_batch()])
        changed=evaluate(self.catalog,[self.make_batch(kind="CAPABILITY")])
        result=compare_evaluations(self.catalog,base,changed)
        verdict={r["case_id"]:r for r in result["case_changes"]}
        self.assertEqual(verdict["WF22_SPANISH"]["change"],"REGRESSED")
        self.assertEqual(verdict["WF25_USAGE"]["change"],"NOT_COMPARABLE")

if __name__ == "__main__":unittest.main()
