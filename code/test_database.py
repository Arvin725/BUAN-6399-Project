#!/usr/bin/env python3
"""SQLite regression tests (no network or AI/API usage).

Run from the project root:
    uv run python code/test_database.py --full
"""
from __future__ import annotations

import argparse
import csv
import copy
from contextlib import closing
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CODE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("project_database", CODE / "database.py")
# dataclasses require the defining module to exist in sys.modules.
import sys as _sys
mod = importlib.util.module_from_spec(spec)
_sys.modules[spec.name] = mod
assert spec.loader is not None
spec.loader.exec_module(mod)


class SqliteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source_dir = CODE.parent / "output"
        cls.base = mod.read_snapshot(cls.source_dir)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tmpdir = Path(self.temp.name)
        self.db = self.tmpdir / "research.sqlite3"
        self.snapshot = copy.deepcopy(self.base)

    def import_snapshot(self):
        links = mod.resolve_links(self.snapshot)
        mod.sync_database(self.db, self.snapshot, links, apply=True)
        return links

    def test_01_import_full_actual_csv_without_loss(self):
        links = self.import_snapshot()
        mod.verify_db(self.db, self.snapshot)
        with closing(mod.connect(self.db)) as con:
            for table, kind in (("documents", "documents"),("evidence", "evidence"),("claims", "claims"),("matches", "matches")):
                count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                actual = sum(bool(row.get(mod.KEY_FIELDS[kind])) for row in self.snapshot[kind])
                self.assertEqual(count, actual)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM record_history").fetchone()[0],0)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_02_legacy_evidence_exact_quote_relinks_preserving_old_id(self):
        links = mod.resolve_links(self.snapshot)
        legacy = [(cid,l) for cid,l in links.items() if l.method == "RELINKED_EXACT_QUOTE"]
        self.assertGreaterEqual(len(legacy), 1)
        self.import_snapshot()
        with closing(mod.connect(self.db)) as con:
            for cid,link in legacy:
                source, resolved, mismatch, status = con.execute(
                    "SELECT source_evidence_id,resolved_evidence_id,source_version_mismatch,review_status FROM claims WHERE claim_id=?",(cid,)
                ).fetchone()
                original = next(x for x in self.snapshot["claims"] if x["claim_id"] == cid)
                self.assertEqual(source, original["evidence_id"])
                self.assertEqual(resolved, link.resolved_id)
                self.assertEqual(mismatch, 1)
                self.assertEqual(status, original["review_status"])

    def test_03_sync_is_idempotent(self):
        self.import_snapshot()
        self.import_snapshot()
        with closing(mod.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM record_history").fetchone()[0],0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0],2)
        mod.verify_db(self.db, self.snapshot)

    def test_04_reject_duplicate_ids_before_writing(self):
        folder = self.tmpdir / "input"
        folder.mkdir()
        for kind, filename in mod.CSV_FILES.items():
            rows = self.snapshot[kind]
            if kind == "claims":
                rows = rows + [copy.deepcopy(rows[0])]
            headers = list(rows[0]) if rows else list(mod.MIN_FIELDS[kind])
            with (folder / filename).open("w",encoding="utf-8",newline="") as f:
                w=csv.DictWriter(f,fieldnames=headers);w.writeheader();w.writerows(rows)
        with self.assertRaises(mod.DataError):
            mod.read_snapshot(folder)

    def test_05_reviewed_record_is_immutable_during_csv_sync(self):
        self.import_snapshot()
        approved = next(r for r in self.snapshot["claims"] if r["review_status"] == "APPROVED")
        approved["summary"] = approved["summary"] + " [external stale edit]"
        with self.assertRaises(mod.DataError):
            self.import_snapshot()
        with closing(mod.connect(self.db)) as con:
            actual = json.loads(con.execute("SELECT raw_json FROM claims WHERE claim_id=?",(approved["claim_id"],)).fetchone()[0])
            self.assertNotIn("external stale edit",actual["summary"])
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_06_pending_claim_update_retains_revision_history(self):
        self.import_snapshot()
        pending = next(r for r in self.snapshot["claims"] if r["review_status"] == "PENDING_HUMAN_REVIEW")
        old = pending["summary"]
        pending["summary"] += " (corrected)"
        self.import_snapshot()
        with closing(mod.connect(self.db)) as con:
            history = con.execute("SELECT previous_json,replacement_json FROM record_history WHERE entity='claims' AND entity_id=?",(pending["claim_id"],)).fetchall()
            self.assertEqual(len(history),1)
            self.assertEqual(json.loads(history[0][0])["summary"],old)
            self.assertEqual(json.loads(history[0][1])["summary"],pending["summary"])

    def test_07_ambiguous_relink_does_not_guess(self):
        legacy = next(r for r in self.snapshot["claims"] if r["evidence_id"] not in {e["evidence_id"] for e in self.snapshot["evidence"]})
        originals=[e for e in self.snapshot["evidence"] if e["document"]==legacy["document"] and mod.canon(legacy["verbatim_quote"]) in mod.canon(e["evidence_excerpt"])]
        self.assertEqual(len(originals),1)
        extra=copy.deepcopy(originals[0]);extra["evidence_id"]="TEST_SECOND_SOURCE";self.snapshot["evidence"].append(extra)
        result=mod.resolve_links(self.snapshot)[legacy["claim_id"]]
        self.assertEqual(result.method,"AMBIGUOUS_SOURCE")
        self.assertIsNone(result.resolved_id)

    def test_08_unresolved_relink_is_preserved_and_flagged(self):
        legacy = next(r for r in self.snapshot["claims"] if r["evidence_id"] not in {e["evidence_id"] for e in self.snapshot["evidence"]})
        legacy["verbatim_quote"]="An unrelated invented quote without a matching source."
        links=mod.resolve_links(self.snapshot)
        self.assertEqual(links[legacy["claim_id"]].method,"UNRESOLVED_SOURCE")
        self.import_snapshot()
        with closing(mod.connect(self.db)) as con:
            self.assertIsNone(con.execute("SELECT resolved_evidence_id FROM claims WHERE claim_id=?",(legacy["claim_id"],)).fetchone()[0])

    def test_09_orphan_match_cannot_be_imported(self):
        self.snapshot["matches"][0]["followup_claim_id"]="NO_SUCH_CLAIM"
        with self.assertRaises(mod.DataError):
            mod.resolve_links(self.snapshot)

    def test_10_evidence_wrong_document_hash_cannot_be_imported(self):
        self.snapshot["evidence"][0]["sha256"]="TAMPERED"
        with self.assertRaises(mod.DataError):
            mod.resolve_links(self.snapshot)

    def test_11_claim_placeholder_supported_separately(self):
        exemplar=self.snapshot["claims"][0]
        marker={x:"" for x in exemplar}
        marker.update(claim_id="",group_id="NO_RESULT_DEMO",bank=exemplar["bank"],
                      initiative_id=exemplar["initiative_id"],document=exemplar["document"],
                      extraction_status="NO_GROUNDED_CLAIM",review_status="NOT_APPLICABLE")
        self.snapshot["claims"].append(marker)
        self.import_snapshot()
        with closing(mod.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM claims").fetchone()[0],len(self.base["claims"]))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM extraction_placeholders").fetchone()[0],1)
        mod.verify_db(self.db,self.snapshot)

    def test_12_duplicate_suggestions_never_merge_independent_kpis(self):
        pairs = mod.candidate_duplicates(self.snapshot["claims"])
        a=self.snapshot["claims"][0];b=self.snapshot["claims"][1]
        self.assertEqual(a["verbatim_quote"],b["verbatim_quote"])
        self.assertNotIn((a["claim_id"],b["claim_id"],"SAME_QUOTE_KPI"),pairs)
        self.import_snapshot()
        with closing(mod.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM claims").fetchone()[0],len(self.snapshot["claims"]))

    def test_13_missing_optional_ai_outputs_are_allowed(self):
        root=self.tmpdir / "files";root.mkdir()
        for kind in ("documents","evidence"):
            filename=mod.CSV_FILES[kind]; rows=self.snapshot[kind]
            with (root / filename).open("w",encoding="utf-8",newline="") as f:
                w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        state=mod.read_snapshot(root)
        self.assertEqual(state["claims"],[])
        self.assertEqual(state["matches"],[])
        mod.sync_database(self.db,state,mod.resolve_links(state),apply=True)
        mod.verify_db(self.db,state)


def main() -> None:
    parser=argparse.ArgumentParser()
    parser.add_argument("--full",action="store_true",help="Use current output CSV as test fixture (same as default)")
    parser.parse_args()
    unittest.main(argv=[sys.argv[0]],verbosity=2)


if __name__=="__main__":
    main()
