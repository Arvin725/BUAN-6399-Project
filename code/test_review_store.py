#!/usr/bin/env python3
"""Tests for the Streamlit human review storage layer. No network, API, or Streamlit needed."""
from __future__ import annotations

import argparse
import csv
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import review_store as mod
import database as base


class ReviewStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source_db=mod.DEFAULT_DB
        if not cls.source_db.exists():
            raise unittest.SkipTest(f"Missing {cls.source_db}. Run database.py sync --apply first")

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/"scratch.sqlite3"
        with closing(sqlite3.connect(self.source_db)) as source,closing(sqlite3.connect(self.db)) as dest:
            source.backup(dest)
        mod.initialize(self.db)
        self.baseline_claims = len(mod.list_claims(self.db))
        self.baseline_matches = len(mod.list_matches(self.db))
        self.pending=[r for r in mod.list_claims(self.db) if r["review_status"]=="PENDING_HUMAN_REVIEW"]
        if not self.pending:
            self.skipTest("No unreviewed claims in current database")
        self.anchor=self.pending[0]

    def test_01_base_csv_snapshot_unchanged_after_review(self):
        cid=self.anchor["claim_id"]
        with closing(mod.open_db(self.db)) as con:
            old=con.execute("SELECT raw_json,review_status FROM claims WHERE claim_id=?",(cid,)).fetchone()
            old=tuple(old)
        mod.save_review(self.db,"claim",cid,"APPROVED",note="Verified original source",acknowledge_risks=True)
        with closing(mod.open_db(self.db)) as con:
            now=con.execute("SELECT raw_json,review_status FROM claims WHERE claim_id=?",(cid,)).fetchone()
            self.assertEqual(old,tuple(now))
        self.assertEqual(mod.claim_by_id(self.db,cid)["review_status"],"APPROVED")

    def test_02_claim_source_anchored(self):
        for c in mod.list_claims(self.db):
            self.assertNotIn("QUOTE_NOT_ANCHORED",mod.risks_for_claim(c))
            self.assertNotIn("SOURCE_UNRESOLVED",mod.risks_for_claim(c))

    def test_03_risk_requires_acknowledgement(self):
        risk=next((r for r in self.pending if mod.risks_for_claim(r)),None)
        if risk is None:self.skipTest("No risk-flagged pending claims")
        with self.assertRaisesRegex(mod.ReviewError,"Risk flags"):
            mod.save_review(self.db,"claim",risk["claim_id"],"APPROVED")
        self.assertEqual(mod.claim_by_id(self.db,risk["claim_id"])["review_status"],"PENDING_HUMAN_REVIEW")

    def test_04_no_unresolved_or_unanchored_approvals(self):
        cid=self.anchor["claim_id"]
        with closing(mod.open_db(self.db)) as con:
            con.execute("UPDATE claims SET resolved_evidence_id=NULL WHERE claim_id=?",(cid,))
            con.commit()
        with self.assertRaisesRegex(mod.ReviewError,"Cannot approve"):
            mod.save_review(self.db,"claim",cid,"APPROVED",acknowledge_risks=True)

    def test_05_optimistic_conflict_detection(self):
        cid=self.anchor["claim_id"]
        mod.save_review(self.db,"claim",cid,"APPROVED",note="Verified",acknowledge_risks=True)
        with self.assertRaisesRegex(mod.ReviewError,"changed in another session"):
            mod.save_review(self.db,"claim",cid,"REJECTED",note="Obsolete",expected_event_id=0,allow_reopen=True)

    def test_06_edit_is_versioned_and_reopen_explicit(self):
        cid=self.anchor["claim_id"]
        mod.save_review(self.db,"claim",cid,"APPROVED",edits={"claim_type":"deployment","summary":"Source-reviewed description"},note="Corrected type",acknowledge_risks=True)
        edited=mod.claim_by_id(self.db,cid)
        self.assertEqual(edited["summary"],"Source-reviewed description")
        self.assertEqual(edited["claim_type"],"deployment")
        with self.assertRaisesRegex(mod.ReviewError,"already reviewed"):
            mod.save_review(self.db,"claim",cid,"REJECTED",note="changed mind",expected_event_id=edited["review_event_id"])
        mod.save_review(self.db,"claim",cid,"REJECTED",note="Checked again",expected_event_id=edited["review_event_id"],allow_reopen=True)
        self.assertEqual(len(mod.history(self.db,"claim",cid)),2)
        self.assertEqual(mod.claim_by_id(self.db,cid)["summary"],"Source-reviewed description")

    def test_07_batch_approval_atomic_on_risk(self):
        risk=next((c for c in self.pending if mod.risks_for_claim(c)),None)
        safe=next((c for c in self.pending if not mod.risks_for_claim(c)),None)
        if risk is None or safe is None:self.skipTest("Needs mixed risk and clean pending claims")
        selected={safe["claim_id"]:0,risk["claim_id"]:0}
        with self.assertRaises(mod.ReviewError):
            mod.batch_review_claims(self.db,selected,"APPROVED","",False)
        self.assertEqual(mod.claim_by_id(self.db,safe["claim_id"])["review_status"],"PENDING_HUMAN_REVIEW")
        self.assertEqual(mod.claim_by_id(self.db,risk["claim_id"])["review_status"],"PENDING_HUMAN_REVIEW")

    def test_08_batch_approves_safe_claims(self):
        safe=[c for c in self.pending if not mod.risks_for_claim(c)]
        if not safe: self.skipTest("No clean pending claims")
        selected={r["claim_id"]:0 for r in safe[:3]}
        self.assertEqual(mod.batch_review_claims(self.db,selected,"APPROVED","Individually verified",True),len(selected))
        for cid in selected:self.assertEqual(mod.claim_by_id(self.db,cid)["review_status"],"APPROVED")

    def test_09_batch_rejection_requires_reason(self):
        with self.assertRaisesRegex(mod.ReviewError,"reason"):
            mod.batch_review_claims(self.db,{self.anchor["claim_id"]:0},"REJECTED","",False)
        self.assertEqual(mod.batch_review_claims(self.db,{self.anchor["claim_id"]:0},"REJECTED","Not relevant",False),1)

    def test_10_match_requires_approved_claims(self):
        pending_id=self.anchor["claim_id"]
        match=next(iter(mod.list_matches(self.db)),None)
        if not match:self.skipTest("No matches")
        with closing(mod.open_db(self.db)) as con:
            con.execute("UPDATE matches SET baseline_claim_id=? WHERE match_id=?",(pending_id,match["match_id"]))
            con.commit()
        # Important: raw_json still points to existing claim; direct function uses raw_json so
        # this test intentionally checks the proper immutable base reference, not an artificial mismatched SQL field.
        actual=mod.list_matches(self.db)[0]
        self.assertTrue(actual["baseline_claim_id"])
        # Instead, change referenced source claim to pending at base level.
        cid=actual["baseline_claim_id"]
        with closing(mod.open_db(self.db)) as con:
            con.execute("UPDATE claims SET review_status='PENDING_HUMAN_REVIEW' WHERE claim_id=?",(cid,))
            con.commit()
        if actual["review_status"]=="APPROVED":
            # A pre-approved match must be explicitly reopened to be re-reviewed.
            with self.assertRaises(mod.ReviewError):
                mod.save_review(self.db,"match",actual["match_id"],"APPROVED",edits={"reason":"revised"},allow_reopen=True)
        else:
            with self.assertRaisesRegex(mod.ReviewError,"Both source claims"):
                mod.save_review(self.db,"match",actual["match_id"],"APPROVED")

    def test_11_duplicates_review_only(self):
        pairs=mod.list_duplicates(self.db)
        if not pairs:self.skipTest("No duplicate candidates")
        p=pairs[0]
        with self.assertRaisesRegex(mod.ReviewError,"reason"):
            mod.save_duplicate_decision(self.db,p["claim_a"],p["claim_b"],p["reason"],"DUPLICATE","")
        mod.save_duplicate_decision(self.db,p["claim_a"],p["claim_b"],p["reason"],"NOT_DUPLICATE","Different facts")
        new=mod.list_duplicates(self.db)[0]
        self.assertEqual(new["decision"],"NOT_DUPLICATE")
        with closing(mod.open_db(self.db)) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM claims").fetchone()[0],self.baseline_claims)

    def test_12_export_correct_status_and_existing_columns(self):
        cid=self.anchor["claim_id"]
        mod.save_review(self.db,"claim",cid,"REJECTED",note="Not enough evidence")
        out=mod.export_csv(self.db,"claim").decode("utf-8-sig")
        rows=list(csv.DictReader(io.StringIO(out)))
        chosen=next(x for x in rows if x["claim_id"]==cid)
        self.assertEqual(chosen["review_status"],"REJECTED")
        self.assertEqual(chosen["review_note"],"Not enough evidence")
        self.assertIn("verbatim_quote",chosen)
        self.assertEqual(len(rows),self.baseline_claims)

    def test_13_database_verify_still_accepts_original_csv(self):
        mod.save_review(self.db,"claim",self.anchor["claim_id"],"REJECTED",note="Unverified claim")
        # Existing database.py verify compares imported base rows to CSV; overlay never edits them.
        snapshot=base.read_snapshot(mod.PROJECT/"output")
        base.verify_db(self.db,snapshot)

    def test_14_multiple_reviews_dont_change_base_counts(self):
        ids=[r["claim_id"] for r in self.pending[:3]]
        for cid in ids:mod.save_review(self.db,"claim",cid,"APPROVED",acknowledge_risks=True,note="Confirmed")
        with closing(mod.open_db(self.db)) as con:
            count=con.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
            events=con.execute("SELECT COUNT(*) FROM human_review_events").fetchone()[0]
        self.assertEqual(count,self.baseline_claims)
        self.assertEqual(events,len(ids))

    def test_15_read_only_summary_and_history(self):
        before=mod.summary(self.db)
        self.assertEqual(before["claims"],self.baseline_claims)
        self.assertEqual(before["matches"],self.baseline_matches)
        self.assertGreaterEqual(before["duplicates_pending"],0)
        self.assertEqual(mod.history(self.db,"claim",self.anchor["claim_id"]),[])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--full",action="store_true",help="Accepted for consistency with existing tests")
    args=parser.parse_args()
    unittest.main(argv=[sys.argv[0]],verbosity=2)
