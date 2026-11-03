#!/usr/bin/env python3
"""BUAN 6399 | Non-destructive SQLite import and provenance verification.

Works with the existing Phase 1/2 CSVs; requires only the Python standard library.

PowerShell (from the project root):
    uv run python code/database.py audit
    uv run python code/database.py sync --apply
    uv run python code/database.py verify

By default `sync` is a dry run. `--apply` creates/updates output/research.sqlite3.
Original CSVs are never edited or deleted; older DB data is never mass-deleted.
No OpenAI API call or credentials are involved.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = PROJECT / "output"
DEFAULT_DB = DEFAULT_DATA / "research.sqlite3"
CSV_FILES = {
    "documents": "document_inventory.csv",
    "evidence": "evidence_candidates.csv",
    "claims": "ai_claims.csv",
    "matches": "ai_matches.csv",
}
KEY_FIELDS = {"documents": "document", "evidence": "evidence_id", "claims": "claim_id", "matches": "match_id"}
MIN_FIELDS = {
    "documents": {"document", "bank", "sha256", "publication_date", "extraction_status"},
    "evidence": {"evidence_id", "document", "initiative_id", "sha256", "evidence_excerpt"},
    "claims": {"claim_id", "document", "initiative_id", "evidence_id", "verbatim_quote", "review_status"},
    "matches": {"match_id", "baseline_claim_id", "followup_claim_id", "review_status"},
}
REVIEWED = {"APPROVED", "REJECTED"}
SCHEMA_VERSION = 1


class DataError(Exception):
    pass


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canon(value: str) -> str:
    """Normalize quotation punctuation/spacing without fuzzy guessing."""
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def record_json(row: dict[str, str]) -> str:
    return json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def short_digest(*values: str) -> str:
    return hashlib.sha256("\x1f".join(values).encode("utf-8")).hexdigest()[:24]


def read_snapshot(folder: Path) -> dict[str, list[dict[str, str]]]:
    snapshots = {}
    for kind, filename in CSV_FILES.items():
        path = folder / filename
        if not path.is_file():
            if kind in ("claims", "matches"):
                snapshots[kind] = []  # Project may be parsed before any AI run.
                continue
            raise DataError(f"Missing required CSV: {path}")
        with path.open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            fields = set(reader.fieldnames or [])
            missing = MIN_FIELDS[kind] - fields
            if missing:
                raise DataError(f"{filename} missing fields: {', '.join(sorted(missing))}")
            data = [{k: (v or "") for k, v in row.items() if k is not None} for row in reader]
        ids = [row[KEY_FIELDS[kind]] for row in data if row[KEY_FIELDS[kind]]]
        if kind != "claims" and len(ids) != len(data):
            raise DataError(f"{filename} has empty {KEY_FIELDS[kind]}; refusing ambiguous import")
        # Phase 2 legitimately emits NO_GROUNDED_CLAIM placeholders without a claim ID.
        # These are preserved in a separate table, not treated as real research claims.
        if kind == "claims":
            for row in data:
                if not row["claim_id"] and not row.get("group_id"):
                    raise DataError(f"{filename} has a placeholder with no group_id")
        repeated = [key for key, count in Counter(ids).items() if count > 1]
        if repeated:
            raise DataError(f"{filename} has duplicate {KEY_FIELDS[kind]}: {repeated[:5]}")
        snapshots[kind] = data
    return snapshots


@dataclass(frozen=True)
class Link:
    resolved_id: str | None
    method: str
    source_version_mismatch: bool
    candidates: int


def resolve_links(snapshots: dict[str, list[dict[str, str]]]) -> dict[str, Link]:
    documents = {row["document"]: row for row in snapshots["documents"]}
    evidence = {row["evidence_id"]: row for row in snapshots["evidence"]}
    docs_scope: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in snapshots["evidence"]:
        if row["document"] not in documents:
            raise DataError(f"Evidence {row['evidence_id']} references missing document")
        if row.get("bank") != documents[row["document"]].get("bank"):
            raise DataError(f"Evidence {row['evidence_id']} bank differs from its document")
        if row.get("sha256") != documents[row["document"]].get("sha256"):
            raise DataError(f"Evidence {row['evidence_id']} SHA differs from its document")
        docs_scope[(row["document"], row["initiative_id"])].append(row)

    claims = {row["claim_id"]: row for row in snapshots["claims"] if row["claim_id"]}
    for m in snapshots["matches"]:
        baseline, followup = m["baseline_claim_id"], m["followup_claim_id"]
        if baseline not in claims or followup not in claims:
            raise DataError(f"Match {m['match_id']} refers to missing claim: {baseline}, {followup}")
        if m.get("initiative_id") and (m["initiative_id"] != claims[baseline].get("initiative_id") or
                                        m["initiative_id"] != claims[followup].get("initiative_id")):
            raise DataError(f"Match {m['match_id']} crosses initiative boundaries")
    links = {}
    for claim in snapshots["claims"]:
        cid = claim["claim_id"]
        if not cid:
            if claim["document"] not in documents:
                raise DataError(f"Empty-claim marker references missing document: {claim['document']}")
            continue
        document = documents.get(claim["document"])
        if not document:
            raise DataError(f"Claim {cid} references missing document {claim['document']}")
        if claim.get("bank") and claim["bank"] != document.get("bank"):
            raise DataError(f"Claim {cid} has wrong bank for document")
        source_id = claim.get("evidence_id", "")
        direct = evidence.get(source_id)
        if direct and direct["document"] == claim["document"] and direct["initiative_id"] == claim["initiative_id"]:
            if direct["sha256"] == claim.get("source_sha256", ""):
                links[cid] = Link(source_id, "EXACT_ID_AND_HASH", False, 1)
            else:
                # Never imply that an old source version is unchanged.
                links[cid] = Link(source_id, "EXACT_ID_DIFFERENT_HASH", True, 1)
            continue

        excerpt = canon(claim.get("verbatim_quote", ""))
        candidates = []
        if len(excerpt) >= 24:
            candidates = [row for row in docs_scope[(claim["document"], claim["initiative_id"])]
                          if excerpt in canon(row["evidence_excerpt"])]
        if len(candidates) == 1:
            selected = candidates[0]
            links[cid] = Link(selected["evidence_id"], "RELINKED_EXACT_QUOTE", selected["sha256"] != claim.get("source_sha256", ""), 1)
        elif len(candidates) > 1:
            links[cid] = Link(None, "AMBIGUOUS_SOURCE", True, len(candidates))
        else:
            links[cid] = Link(None, "UNRESOLVED_SOURCE", True, 0)
    return links


def candidate_duplicates(claims: list[dict[str, str]]) -> list[tuple[str, str, str]]:
    """High-precision warning only; never delete or merge claims automatically."""
    candidates = []
    concrete = [r for r in claims if r.get("claim_id")]
    for i, a in enumerate(concrete):
        for b in concrete[i+1:]:
            if (a.get("initiative_id"), a.get("document")) != (b.get("initiative_id"), b.get("document")):
                continue
            aq, bq = canon(a.get("verbatim_quote", "")), canon(b.get("verbatim_quote", ""))
            av, bv = canon(a.get("kpi_value", "")), canon(b.get("kpi_value", ""))
            an, bn = canon(a.get("kpi_name", "")), canon(b.get("kpi_name", ""))
            # Exact same quote + KPI identity is strong. Same quote with distinct KPI
            # values (e.g. 21% and 70%) must NOT be labeled a duplicate.
            if aq and aq == bq and av == bv and an == bn:
                candidates.append((a["claim_id"], b["claim_id"], "SAME_QUOTE_KPI"))
            elif av and av == bv and an and an == bn and a.get("document") == b.get("document"):
                candidates.append((a["claim_id"], b["claim_id"], "SAME_DOCUMENT_KPI"))
            elif (canon(a.get("summary", "")) and canon(b.get("summary", ""))
                  and av == bv and difflib.SequenceMatcher(None,
                      canon(a["summary"]), canon(b["summary"])).ratio() >= 0.97):
                # Same event wording in same document, while different KPIs in one
                # quote remain distinct research findings. A human decides merging.
                candidates.append((a["claim_id"], b["claim_id"], "SAME_SUMMARY"))
    return candidates


def summarize(snapshots: dict[str, list[dict[str, str]]], links: dict[str, Link]) -> None:
    print("\n--- Input CSV audit ---")
    for key in CSV_FILES:
        print(f"{key:12s} {len(snapshots[key]):>4d}")
    print("Claim review statuses:", dict(Counter(r.get("review_status", "") for r in snapshots["claims"])))
    print("Match review statuses:", dict(Counter(r.get("review_status", "") for r in snapshots["matches"])))
    print("Evidence links:", dict(Counter(link.method for link in links.values())))
    print("Source-version mismatches:", sum(link.source_version_mismatch for link in links.values()))
    print("Unresolved/ambiguous links:", sum(link.resolved_id is None for link in links.values()))
    candidates = candidate_duplicates(snapshots["claims"])
    print("Potential duplicate claim PAIRS (review only):", len(candidates))
    for a, b, reason in candidates[:12]:
        print("  POSSIBLE_DUPLICATE", a, b, reason)
    for cid, link in links.items():
        if link.method != "EXACT_ID_AND_HASH":
            print(f"  LINK {cid}: {link.method}, {link.resolved_id or '(unresolved)'}")


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  document TEXT PRIMARY KEY,
  bank TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  publication_date TEXT,
  extraction_status TEXT,
  raw_json TEXT NOT NULL,
  last_import_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
  evidence_id TEXT PRIMARY KEY,
  document TEXT NOT NULL REFERENCES documents(document) DEFERRABLE INITIALLY DEFERRED,
  initiative_id TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  evidence_excerpt TEXT NOT NULL,
  review_flags TEXT,
  raw_json TEXT NOT NULL,
  last_import_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
  claim_id TEXT PRIMARY KEY,
  document TEXT NOT NULL REFERENCES documents(document) DEFERRABLE INITIALLY DEFERRED,
  initiative_id TEXT NOT NULL,
  source_evidence_id TEXT NOT NULL,
  source_sha256 TEXT,
  resolved_evidence_id TEXT REFERENCES evidence(evidence_id) DEFERRABLE INITIALLY DEFERRED,
  source_link_method TEXT NOT NULL,
  source_version_mismatch INTEGER NOT NULL CHECK(source_version_mismatch IN (0,1)),
  review_status TEXT NOT NULL,
  human_edit_history TEXT,
  raw_json TEXT NOT NULL,
  last_import_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS matches (
  match_id TEXT PRIMARY KEY,
  initiative_id TEXT NOT NULL,
  baseline_claim_id TEXT NOT NULL REFERENCES claims(claim_id) DEFERRABLE INITIALLY DEFERRED,
  followup_claim_id TEXT NOT NULL REFERENCES claims(claim_id) DEFERRABLE INITIALLY DEFERRED,
  review_status TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  last_import_utc TEXT NOT NULL,
  CHECK (baseline_claim_id != followup_claim_id)
);
CREATE TABLE IF NOT EXISTS extraction_placeholders (
  placeholder_id TEXT PRIMARY KEY,
  group_id TEXT NOT NULL,
  document TEXT NOT NULL REFERENCES documents(document) DEFERRABLE INITIALLY DEFERRED,
  extraction_status TEXT,
  raw_json TEXT NOT NULL,
  last_import_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claim_duplicate_candidates (
  claim_a TEXT NOT NULL REFERENCES claims(claim_id) DEFERRABLE INITIALLY DEFERRED,
  claim_b TEXT NOT NULL REFERENCES claims(claim_id) DEFERRABLE INITIALLY DEFERRED,
  reason TEXT NOT NULL,
  detected_utc TEXT NOT NULL,
  PRIMARY KEY(claim_a, claim_b, reason)
);
CREATE TABLE IF NOT EXISTS record_history (
  revision_id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  previous_json TEXT NOT NULL,
  replacement_json TEXT NOT NULL,
  recorded_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS import_runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_utc TEXT NOT NULL,
  counts_json TEXT NOT NULL,
  linked_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_initiative ON evidence(initiative_id);
CREATE INDEX IF NOT EXISTS idx_claims_initiative_review ON claims(initiative_id, review_status);
CREATE INDEX IF NOT EXISTS idx_claims_link_status ON claims(source_link_method);
CREATE INDEX IF NOT EXISTS idx_matches_initiative_review ON matches(initiative_id, review_status);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path), timeout=30)
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    return con


def initialize_schema(con: sqlite3.Connection) -> None:
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, SCHEMA_VERSION):
        raise DataError(f"Database schema version {version} is unsupported (expected {SCHEMA_VERSION}).")
    con.executescript(SCHEMA)
    con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    con.commit()


def backup_existing(path: Path) -> str | None:
    if not path.exists():
        return None
    # SQLite backup API makes a consistent backup even when journal files exist.
    backup_path = path.with_name(path.stem + ".before-import-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + path.suffix)
    with closing(connect(path)) as original, closing(connect(backup_path)) as backup:
        original.backup(backup)
    return str(backup_path)


def upsert_record(con: sqlite3.Connection, table: str, key: str, row: dict[str, str], extras: dict[str, Any], stamp: str) -> str:
    encoded = record_json(row)
    record_id = row[key]
    old = con.execute(f"SELECT raw_json, review_status FROM {table} WHERE {key}=?" if table in ("claims", "matches")
                      else f"SELECT raw_json FROM {table} WHERE {key}=?", (record_id,)).fetchone()
    if old and old[0] == encoded:
        # On unchanged raw CSV, derived evidence linkage can still be updated.
        if table == "claims":
            con.execute("UPDATE claims SET resolved_evidence_id=?, source_link_method=?, source_version_mismatch=? WHERE claim_id=?",
                        (extras["resolved_evidence_id"], extras["source_link_method"], extras["source_version_mismatch"], record_id))
        return "unchanged"
    if old and table in ("claims", "matches") and old[1] in REVIEWED:
        # Never overwrite a human-reviewed row merely because an older CSV was re-imported.
        raise DataError(f"Reviewed {table[:-1]} {record_id} changed in CSV. Import stopped to preserve its review. "
                        "Reconcile this record before importing; DB backup and previous rows are unchanged.")
    if old:
        con.execute("INSERT INTO record_history(entity,entity_id,previous_json,replacement_json,recorded_utc) VALUES(?,?,?,?,?)",
                    (table, record_id, old[0], encoded, stamp))
    values = dict(extras)
    if table == "documents":
        values.update(document=row["document"], bank=row["bank"], sha256=row["sha256"],
                      publication_date=row.get("publication_date", ""), extraction_status=row.get("extraction_status", ""))
    elif table == "evidence":
        values.update(evidence_id=record_id, document=row["document"], initiative_id=row["initiative_id"],
                      sha256=row["sha256"], evidence_excerpt=row["evidence_excerpt"], review_flags=row.get("review_flags", ""))
    elif table == "claims":
        values.update(claim_id=record_id, document=row["document"], initiative_id=row["initiative_id"],
                      source_evidence_id=row.get("evidence_id", ""), source_sha256=row.get("source_sha256", ""),
                      review_status=row["review_status"], human_edit_history=row.get("human_edit_history", ""))
    elif table == "matches":
        values.update(match_id=record_id, initiative_id=row.get("initiative_id", ""), baseline_claim_id=row["baseline_claim_id"],
                      followup_claim_id=row["followup_claim_id"], review_status=row["review_status"])
    values.update(raw_json=encoded, last_import_utc=stamp)
    columns = list(values)
    cols = ",".join(columns)
    placeholders = ",".join("?" for _ in columns)
    changes = ",".join(f"{x}=excluded.{x}" for x in columns if x != key)
    con.execute(f"INSERT INTO {table} ({cols}) VALUES ({placeholders}) ON CONFLICT({key}) DO UPDATE SET {changes}", list(values.values()))
    return "updated" if old else "inserted"


def sync_database(db_path: Path, snapshots: dict[str, list[dict[str, str]]], links: dict[str, Link], apply: bool) -> None:
    if not apply:
        print("\nDRY RUN: no database or CSV has been modified. Use sync --apply to create the database.")
        return
    db_path.parent.mkdir(parents=True, exist_ok=True)
    backup = backup_existing(db_path)
    if backup:
        print("Backup created:", backup)
    con = connect(db_path)
    try:
        initialize_schema(con)
        stamp = utcnow()
        counters: dict[str, Counter] = {}
        con.execute("BEGIN IMMEDIATE")
        for kind in ("documents", "evidence", "claims", "matches"):
            totals = Counter()
            for row in snapshots[kind]:
                if kind == "claims" and not row["claim_id"]:
                    placeholder_id = short_digest(row["group_id"], row.get("document", ""), row.get("extraction_status", ""))
                    payload = record_json(row)
                    prev = con.execute("SELECT raw_json FROM extraction_placeholders WHERE placeholder_id=?", (placeholder_id,)).fetchone()
                    if prev and prev[0] != payload:
                        con.execute("INSERT INTO record_history(entity,entity_id,previous_json,replacement_json,recorded_utc) VALUES(?,?,?,?,?)",
                                    ("extraction_placeholders", placeholder_id, prev[0], payload, stamp))
                    con.execute("""INSERT INTO extraction_placeholders(placeholder_id,group_id,document,extraction_status,raw_json,last_import_utc)
                                VALUES(?,?,?,?,?,?) ON CONFLICT(placeholder_id) DO UPDATE SET raw_json=excluded.raw_json,
                                last_import_utc=excluded.last_import_utc""",
                                (placeholder_id,row["group_id"],row["document"],row.get("extraction_status", ""),payload,stamp))
                    totals["placeholders"] += 1
                    continue
                extras = {}
                if kind == "claims":
                    link = links[row["claim_id"]]
                    extras = {"resolved_evidence_id": link.resolved_id,
                              "source_link_method": link.method,
                              "source_version_mismatch": int(link.source_version_mismatch)}
                result = upsert_record(con, kind, KEY_FIELDS[kind], row, extras, stamp)
                totals[result] += 1
            counters[kind] = totals
        for a, b, why in candidate_duplicates(snapshots["claims"]):
            con.execute("INSERT OR IGNORE INTO claim_duplicate_candidates VALUES (?,?,?,?)", (a, b, why, stamp))
        con.execute("INSERT INTO import_runs(started_utc,counts_json,linked_json) VALUES(?,?,?)",
                    (stamp, json.dumps({k: dict(v) for k,v in counters.items()}),
                     json.dumps(dict(Counter(v.method for v in links.values())))))
        violations = con.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise DataError(f"Foreign-key violations: {violations[:5]}")
        con.commit()
        print("\nDATABASE SYNC COMPLETE:", db_path)
        for kind, counts in counters.items():
            print(f"  {kind}: {dict(counts)}")
        print("Original CSVs unchanged. No manual review statuses were changed.")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def verify_db(db_path: Path, expected: dict[str, list[dict[str, str]]] | None = None) -> None:
    if not db_path.is_file():
        raise DataError(f"Database does not exist: {db_path}. Run sync --apply first.")
    with closing(connect(db_path)) as con:
        if con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise DataError("Unsupported SQLite schema version")
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        fk_violations = con.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok" or fk_violations:
            raise DataError(f"SQLite integrity failed: {integrity}; FK errors: {fk_violations[:5]}")
        counts = {k: con.execute(f"SELECT COUNT(*) FROM {k}").fetchone()[0] for k in CSV_FILES}
        link_stats = dict(con.execute("SELECT source_link_method,COUNT(*) FROM claims GROUP BY source_link_method").fetchall())
        reviewed_claims = dict(con.execute("SELECT review_status,COUNT(*) FROM claims GROUP BY review_status").fetchall())
        reviewed_matches = dict(con.execute("SELECT review_status,COUNT(*) FROM matches GROUP BY review_status").fetchall())
        dupes = con.execute("SELECT COUNT(*) FROM claim_duplicate_candidates").fetchone()[0]
        unresolved = con.execute("SELECT COUNT(*) FROM claims WHERE resolved_evidence_id IS NULL").fetchone()[0]
        runs = con.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0]
        if expected:
            for kind in CSV_FILES:
                required = sum(bool(row.get(KEY_FIELDS[kind])) for row in expected[kind])
                if counts[kind] < required:
                    raise DataError(f"DB has fewer {kind} than input CSV ({counts[kind]} vs {required})")
            for kind, key in KEY_FIELDS.items():
                for item in expected[kind]:
                    if kind == "claims" and not item["claim_id"]:
                        ph = short_digest(item["group_id"],item.get("document", ""),item.get("extraction_status", ""))
                        stored = con.execute("SELECT raw_json FROM extraction_placeholders WHERE placeholder_id=?",(ph,)).fetchone()
                        if not stored or stored[0] != record_json(item):
                            raise DataError(f"Placeholder missing or differs from CSV: {ph}")
                        continue
                    stored = con.execute(f"SELECT raw_json FROM {kind} WHERE {key}=?", (item[key],)).fetchone()
                    if not stored:
                        raise DataError(f"Missing DB {kind} id: {item[key]}")
                    if stored[0] != record_json(item):
                        raise DataError(f"DB record differs from CSV: {kind}/{item[key]}. Source may have been changed.")
        print("\nSQLITE VERIFIED:", db_path)
        print("SQLite integrity: ok; foreign-key violations: 0")
        print("Counts:", counts)
        print("Claim evidence linkage:", link_stats)
        print("Unresolved links:", unresolved)
        print("Claim statuses:", reviewed_claims)
        print("Match statuses:", reviewed_matches)
        print("Potential duplicate claim pairs (NOT auto-merged):", dupes)
        print("Import runs:", runs)
        print("No-result placeholder rows:",con.execute("SELECT COUNT(*) FROM extraction_placeholders").fetchone()[0])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("audit", help="Read-only CSV audit and legacy evidence resolution")
    imp = actions.add_parser("sync", help="Import all current CSVs; dry run unless --apply")
    imp.add_argument("--apply", action="store_true", help="Actually write the SQLite database")
    actions.add_parser("verify", help="Verify SQLite integrity and exact CSV snapshot")
    args = parser.parse_args()
    try:
        if args.command in ("audit", "sync"):
            snapshots = read_snapshot(args.input_dir)
            links = resolve_links(snapshots)
            summarize(snapshots, links)
            if args.command == "sync":
                sync_database(args.db, snapshots, links, args.apply)
                if args.apply:
                    verify_db(args.db, snapshots)
        elif args.command == "verify":
            snapshots = read_snapshot(args.input_dir)
            verify_db(args.db, snapshots)
    except (DataError, sqlite3.DatabaseError, OSError, ValueError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
