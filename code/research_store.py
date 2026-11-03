#!/usr/bin/env python3
"""BUAN 6399 Milestone A: additive v2 research tables inside existing SQLite.

By default ALL CLI operations are read-only / dry-run. The code never alters
legacy documents/evidence/claims/matches tables or the existing PRAGMA user_version.
Requires code/research_schema.py (Pydantic 2, already in pyproject.toml).

Examples from project root:
  uv run python code/research_store.py status
  uv run python code/research_store.py migrate
  uv run python code/research_store.py migrate --apply
  uv run python code/research_store.py import --input data/annotations/sample.json
  uv run python code/research_store.py import --input data/annotations/sample.json --apply
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from research_schema import (
    SCHEMA_VERSION, ResearchBatch, ReviewChoice, ReviewDecision,
    audit_batch, check_json_file,
)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "output" / "research.sqlite3"

DDL = """
CREATE TABLE IF NOT EXISTS r2_schema_migrations (
  migration_id TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS r2_documents (
  id TEXT PRIMARY KEY, file_sha256 TEXT NOT NULL,
  filename TEXT NOT NULL, publication_date TEXT,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS r2_documents_sha_idx ON r2_documents(file_sha256);
CREATE TABLE IF NOT EXISTS r2_initiatives (
  id TEXT PRIMARY KEY, bank_name TEXT, canonical_name TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS r2_source_sections (
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL,
  locator TEXT NOT NULL, source_text TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  FOREIGN KEY(document_id) REFERENCES r2_documents(id)
);
CREATE INDEX IF NOT EXISTS r2_source_document_idx ON r2_source_sections(document_id);
CREATE TABLE IF NOT EXISTS r2_evidence (
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL, initiative_id TEXT,
  section_id TEXT NOT NULL, evidence_type TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(document_id) REFERENCES r2_documents(id),
  FOREIGN KEY(initiative_id) REFERENCES r2_initiatives(id),
  FOREIGN KEY(section_id) REFERENCES r2_source_sections(id)
);
CREATE INDEX IF NOT EXISTS r2_evidence_initiative_idx ON r2_evidence(initiative_id);
CREATE TABLE IF NOT EXISTS r2_commitment_coding (
  id TEXT PRIMARY KEY, evidence_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  FOREIGN KEY(evidence_id) REFERENCES r2_evidence(id)
);
CREATE TABLE IF NOT EXISTS r2_links (
  id TEXT PRIMARY KEY, from_evidence_id TEXT NOT NULL,
  to_evidence_id TEXT NOT NULL, link_type TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  FOREIGN KEY(from_evidence_id) REFERENCES r2_evidence(id),
  FOREIGN KEY(to_evidence_id) REFERENCES r2_evidence(id)
);
CREATE TABLE IF NOT EXISTS r2_review_events (
  id TEXT PRIMARY KEY, target_type TEXT NOT NULL,
  target_id TEXT NOT NULL, decision TEXT NOT NULL,
  reviewer_id TEXT NOT NULL, reviewed_at TEXT NOT NULL,
  payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS r2_reviews_target_idx ON r2_review_events(target_type, target_id);
CREATE TABLE IF NOT EXISTS r2_import_runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id TEXT NOT NULL, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  counts_json TEXT NOT NULL, audit_json TEXT NOT NULL
);
"""


class StoreError(ValueError):
    pass


def connect(db: Path, *, writable: bool = False) -> sqlite3.Connection:
    if not db.is_file() and not writable:
        raise StoreError(f"Database not found: {db}")
    if writable:
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(db)
    else:
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA foreign_keys=ON")
    return con


def legacy_snapshot(con: sqlite3.Connection) -> dict[str, int]:
    names = {x[0] for x in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {name: con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            for name in ("documents", "evidence", "claims", "matches", "record_history", "human_review_events")
            if name in names}


def get_status(db: Path) -> dict:
    with closing(connect(db)) as con:
        names = {x[0] for x in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        tables = ["r2_documents", "r2_initiatives", "r2_source_sections", "r2_evidence",
                  "r2_commitment_coding", "r2_links", "r2_review_events"]
        return {
            "db": str(db), "legacy_user_version": con.execute("PRAGMA user_version").fetchone()[0],
            "integrity_check": con.execute("PRAGMA integrity_check").fetchone()[0],
            "legacy_counts": legacy_snapshot(con),
            "v2_schema_installed": "r2_schema_migrations" in names,
            "v2_counts": {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                          for t in tables if t in names},
        }


def migrate(db: Path, *, apply: bool = False) -> dict:
    if not apply:
        return {"dry_run": True, "message": "Would create additive r2_* tables; no data changed", "db": str(db)}
    if not db.is_file():
        raise StoreError("Refusing to create a new empty database by accident; expected existing research.sqlite3")
    with closing(connect(db, writable=True)) as con:
        old_version = con.execute("PRAGMA user_version").fetchone()[0]
        old = legacy_snapshot(con)
        try:
            # executescript can implicitly commit a prior Python-managed transaction.
            # Start and finish one explicit SQLite transaction inside the script.
            con.executescript("BEGIN IMMEDIATE;\n" + DDL +
                              "\nINSERT OR IGNORE INTO r2_schema_migrations(migration_id) VALUES ('" +
                              SCHEMA_VERSION + "');\nCOMMIT;")
            if con.execute("PRAGMA user_version").fetchone()[0] != old_version:
                raise StoreError("Existing SQLite user_version unexpectedly changed")
            if old != legacy_snapshot(con):
                raise StoreError("Existing legacy table row counts unexpectedly changed")
            if con.execute("PRAGMA foreign_key_check").fetchall():
                raise StoreError("Foreign key errors detected after migration")
        except (sqlite3.Error, StoreError) as exc:
            if con.in_transaction:
                con.rollback()
            raise StoreError(f"SQLite migration failed: {exc}") from exc
    return get_status(db)


def _insert_immutable(con: sqlite3.Connection, table: str, values: dict, *, key: str = "id") -> bool:
    """Idempotent for identical payloads, error on changed primary-key data."""
    keyval = values[key]
    found = con.execute(f"SELECT payload_json FROM {table} WHERE {key}=?", (keyval,)).fetchone()
    if found:
        if found[0] != values["payload_json"]:
            raise StoreError(f"{table}[{keyval}] already exists with different data; use a NEW revision ID")
        return False
    cols = ",".join(values)
    placeholders = ",".join("?" for _ in values)
    con.execute(f"INSERT INTO {table} ({cols}) VALUES ({placeholders})", tuple(values.values()))
    return True


def insert_batch(db: Path, batch: ResearchBatch, *, apply: bool = False) -> dict:
    audit = audit_batch(batch)
    if audit.blocked_ids:
        raise StoreError(f"Source audit blocked IDs {audit.blocked_ids}; no rows written")
    counts = {"documents": len(batch.documents), "initiatives": len(batch.initiatives),
              "source_sections": len(batch.source_sections), "evidence": len(batch.evidence),
              "coding": len(batch.coding), "links": len(batch.links)}
    if not apply:
        return {"dry_run": True, "counts": counts, "review_ids": audit.review_ids,
                "message": "Valid preliminary batch; no SQLite writes"}
    with closing(connect(db, writable=True)) as con:
        names = {x[0] for x in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "r2_schema_migrations" not in names:
            raise StoreError("Run research_store.py migrate --apply first")
        prior_legacy = legacy_snapshot(con)
        try:
            with con:
                for d in batch.documents:
                    _insert_immutable(con, "r2_documents", {
                        "id": d.document_id, "file_sha256": d.file_sha256,
                        "filename": d.filename, "publication_date": str(d.publication_date) if d.publication_date else None,
                        "payload_json": d.model_dump_json(exclude_none=False)})
                for i in batch.initiatives:
                    _insert_immutable(con, "r2_initiatives", {
                        "id": i.initiative_id, "bank_name": i.bank_name,
                        "canonical_name": i.canonical_name, "payload_json": i.model_dump_json(exclude_none=False)})
                for s in batch.source_sections:
                    _insert_immutable(con, "r2_source_sections", {
                        "id": s.section_id, "document_id": s.document_id, "locator": s.source_locator,
                        "source_text": s.text, "payload_json": s.model_dump_json(exclude_none=False)})
                for e in batch.evidence:
                    _insert_immutable(con, "r2_evidence", {
                        "id": e.evidence_id, "document_id": e.document_id, "initiative_id": e.initiative_id,
                        "section_id": e.section_id, "evidence_type": e.evidence_type.value,
                        "payload_json": e.model_dump_json(exclude_none=False)})
                for c in batch.coding:
                    _insert_immutable(con, "r2_commitment_coding", {
                        "id": c.coding_id, "evidence_id": c.evidence_id,
                        "payload_json": c.model_dump_json(exclude_none=False)})
                for link in batch.links:
                    _insert_immutable(con, "r2_links", {
                        "id": link.link_id, "from_evidence_id": link.from_evidence_id,
                        "to_evidence_id": link.to_evidence_id, "link_type": link.link_type.value,
                        "payload_json": link.model_dump_json(exclude_none=False)})
                con.execute("INSERT INTO r2_import_runs(batch_id,counts_json,audit_json) VALUES(?,?,?)",
                            (batch.batch_id, json.dumps(counts, sort_keys=True), audit.model_dump_json()))
                if con.execute("PRAGMA foreign_key_check").fetchall():
                    raise StoreError("Foreign key check failed; import canceled")
        except sqlite3.Error as exc:
            raise StoreError(f"Import canceled due to SQLite error: {exc}") from exc
        if legacy_snapshot(con) != prior_legacy:
            raise StoreError("Legacy table count changed unexpectedly")
    return {"dry_run": False, "counts": counts, "needs_review": audit.review_ids}


def record_review(db: Path, review: ReviewDecision) -> None:
    """Append a review event without altering raw evidence or AI preliminary output."""
    table_for = {"EVIDENCE": "r2_evidence", "CODING": "r2_commitment_coding", "LINK": "r2_links"}
    with closing(connect(db, writable=True)) as con:
        with con:
            if not con.execute(f"SELECT 1 FROM {table_for[review.target_type]} WHERE id=?", (review.target_id,)).fetchone():
                raise StoreError(f"Review target absent: {review.target_type}/{review.target_id}")
            _insert_immutable(con, "r2_review_events", {
                "id": review.decision_id, "target_type": review.target_type,
                "target_id": review.target_id, "decision": review.decision.value,
                "reviewer_id": review.reviewer_id, "reviewed_at": review.reviewed_at,
                "payload_json": review.model_dump_json(exclude_none=False)})


def main() -> int:
    p = argparse.ArgumentParser(description="BUAN 6399 additive research v2 SQLite schema")
    p.add_argument("command", choices=["status", "migrate", "import"])
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--input", type=Path, help="ResearchBatch JSON for import")
    p.add_argument("--apply", action="store_true", help="Explicitly allow SQLite writes")
    args = p.parse_args()
    try:
        if args.command == "status":
            result = get_status(args.db)
        elif args.command == "migrate":
            result = migrate(args.db, apply=args.apply)
        else:
            if args.input is None:
                p.error("import requires --input FILE")
            batch, audit = check_json_file(str(args.input))
            if audit.blocked_ids:
                raise StoreError(f"Invalid batch: {audit.blocked_ids}")
            result = insert_batch(args.db, batch, apply=args.apply)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (StoreError, OSError) as exc:
        print(f"ERROR: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
