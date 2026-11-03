#!/usr/bin/env python3
"""BUAN 6399: append-only human-review layer above SQLite v1.

The imported documents/evidence/claims/matches and original CSVs are never
mutated. Review decisions live in separate tables and can be exported on demand.
The base database.py verify/sync commands remain safe to run.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import unicodedata
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_DB = PROJECT / "output" / "research.sqlite3"
STATUS = ("PENDING_HUMAN_REVIEW", "APPROVED", "REJECTED")
EDITABLE_CLAIM = ("summary", "claim_type", "kpi_name", "kpi_value", "kpi_status", "timeframe", "product_scope", "goal", "rollout", "governance")
EDITABLE_MATCH = ("reason", "relationship")
REQUIRED_ANCHOR_MIN_LENGTH = 12

class ReviewError(Exception):
    pass


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def open_db(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise ReviewError(f"Database missing: {path}. Run database.py sync --apply first.")
    connection = sqlite3.connect(str(path), timeout=30)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=30000")
    connection.row_factory = sqlite3.Row
    return connection


EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS human_review_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_type TEXT NOT NULL CHECK(entity_type IN ('claim','match')),
  entity_id TEXT NOT NULL,
  review_status TEXT NOT NULL CHECK(review_status IN ('PENDING_HUMAN_REVIEW','APPROVED','REJECTED')),
  changes_json TEXT NOT NULL,
  note TEXT NOT NULL,
  risk_acknowledged INTEGER NOT NULL CHECK(risk_acknowledged IN (0,1)),
  source_hash TEXT NOT NULL,
  reviewed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_human_review_lookup
  ON human_review_events(entity_type, entity_id, event_id);
CREATE TABLE IF NOT EXISTS duplicate_review_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_a TEXT NOT NULL REFERENCES claims(claim_id),
  claim_b TEXT NOT NULL REFERENCES claims(claim_id),
  reason TEXT NOT NULL,
  decision TEXT NOT NULL CHECK(decision IN ('DUPLICATE','NOT_DUPLICATE','NEEDS_REVIEW')),
  note TEXT NOT NULL,
  reviewed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_duplicate_review_lookup
  ON duplicate_review_events(claim_a, claim_b, reason, event_id);
"""


def initialize(path: Path) -> None:
    with closing(open_db(path)) as con:
        con.executescript(EXTRA_SCHEMA)
        con.commit()


def _latest(con: sqlite3.Connection, kind: str, item_id: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM human_review_events WHERE entity_type=? AND entity_id=? ORDER BY event_id DESC LIMIT 1", (kind, item_id)).fetchone()


def _kind_table(kind: str) -> tuple[str, str]:
    if kind == "claim":
        return "claims", "claim_id"
    if kind == "match":
        return "matches", "match_id"
    raise ReviewError(f"Unsupported entity type: {kind}")


def _effective(con: sqlite3.Connection, kind: str, item_id: str) -> dict[str, Any]:
    table, key = _kind_table(kind)
    base = con.execute(f"SELECT raw_json,review_status FROM {table} WHERE {key}=?", (item_id,)).fetchone()
    if base is None:
        raise ReviewError(f"Unknown {kind}: {item_id}")
    original = json.loads(base["raw_json"])
    original["original_review_status"] = base["review_status"]
    original["review_status"] = base["review_status"]
    original["review_event_id"] = 0
    original["review_note"] = ""
    original["reviewed_at"] = ""
    original["review_base_changed"] = False
    latest = _latest(con,kind,item_id)
    if latest:
        changes = json.loads(latest["changes_json"])
        original.update(changes)
        original["review_status"] = latest["review_status"]
        original["review_event_id"] = latest["event_id"]
        original["review_note"] = latest["note"]
        original["reviewed_at"] = latest["reviewed_at"]
        original["review_base_changed"] = latest["source_hash"] != hashlib.sha256(base["raw_json"].encode()).hexdigest()
    return original


def _claim_detail(con: sqlite3.Connection, item_id: str) -> dict[str, Any]:
    claim = _effective(con, "claim", item_id)
    row = con.execute("""SELECT c.resolved_evidence_id,c.source_evidence_id,c.source_link_method,
                  c.source_version_mismatch,e.evidence_excerpt,e.review_flags,e.raw_json AS evidence_json,
                  d.publication_date AS document_date
            FROM claims c LEFT JOIN evidence e ON e.evidence_id=c.resolved_evidence_id
                 LEFT JOIN documents d ON d.document=c.document WHERE c.claim_id=?""",(item_id,)).fetchone()
    evidence = json.loads(row["evidence_json"] or "{}") if row else {}
    claim.update({
        "resolved_evidence_id": row["resolved_evidence_id"] if row else None,
        "source_evidence_id": row["source_evidence_id"] if row else "",
        "link_method": row["source_link_method"] if row else "",
        "source_version_mismatch": bool(row["source_version_mismatch"]) if row else True,
        "evidence_excerpt": row["evidence_excerpt"] or "" if row else "",
        "evidence_review_flags": row["review_flags"] or "" if row else "",
        "evidence_section_heading": evidence.get("section_heading", ""),
        "document_date": row["document_date"] or "" if row else "",
    })
    duplicate_ids = con.execute("""SELECT CASE WHEN claim_a=? THEN claim_b ELSE claim_a END
                  FROM claim_duplicate_candidates WHERE claim_a=? OR claim_b=?""",(item_id,item_id,item_id)).fetchall()
    claim["duplicate_candidate_ids"] = [x[0] for x in duplicate_ids]
    return claim


def risks_for_claim(claim: dict[str, Any]) -> list[str]:
    result = []
    if not claim.get("resolved_evidence_id"):
        result.append("SOURCE_UNRESOLVED")
    quote = normalize(claim.get("verbatim_quote", ""))
    excerpt = normalize(claim.get("evidence_excerpt", ""))
    if len(quote) < REQUIRED_ANCHOR_MIN_LENGTH or quote not in excerpt:
        result.append("QUOTE_NOT_ANCHORED")
    for flag in [*str(claim.get("source_review_flags", "")).split(";"),
                 *str(claim.get("evidence_review_flags", "")).split(";")]:
        flag = flag.strip()
        if flag and flag not in result:
            result.append(flag)
    if claim.get("source_version_mismatch"):
        result.append("SOURCE_VERSION_CHANGED")
    if claim.get("duplicate_candidate_ids"):
        result.append("POSSIBLE_DUPLICATE")
    if claim.get("review_base_changed"):
        result.append("BASE_CHANGED_SINCE_REVIEW")
    return result


def list_claims(path: Path, initiative: str | None = None) -> list[dict[str, Any]]:
    with closing(open_db(path)) as con:
        ids = con.execute("SELECT claim_id FROM claims" + (" WHERE initiative_id=?" if initiative else "") + " ORDER BY initiative_id,document,claim_id", ((initiative,) if initiative else ())).fetchall()
        return [_claim_detail(con, r[0]) for r in ids]


def claim_by_id(path: Path, claim_id: str) -> dict[str, Any]:
    with closing(open_db(path)) as con:
        return _claim_detail(con, claim_id)


def list_matches(path: Path, initiative: str | None = None) -> list[dict[str, Any]]:
    with closing(open_db(path)) as con:
        ids = con.execute("SELECT match_id FROM matches" + (" WHERE initiative_id=?" if initiative else "") + " ORDER BY initiative_id,match_id", ((initiative,) if initiative else ())).fetchall()
        result=[]
        for item in ids:
            match=_effective(con,"match",item[0])
            match["baseline"] = _effective(con,"claim",match["baseline_claim_id"])
            match["followup"] = _effective(con,"claim",match["followup_claim_id"])
            result.append(match)
        return result


def list_duplicates(path: Path) -> list[dict[str, Any]]:
    with closing(open_db(path)) as con:
        rows=con.execute("SELECT claim_a,claim_b,reason FROM claim_duplicate_candidates ORDER BY claim_a,claim_b").fetchall()
        result=[]
        for row in rows:
            a,b,reason=row
            event=con.execute("""SELECT decision,note,reviewed_at FROM duplicate_review_events
                  WHERE claim_a=? AND claim_b=? AND reason=? ORDER BY event_id DESC LIMIT 1""",(a,b,reason)).fetchone()
            result.append({"claim_a":a,"claim_b":b,"reason":reason,
                           "a":_effective(con,"claim",a),"b":_effective(con,"claim",b),
                           "decision":event["decision"] if event else "NEEDS_REVIEW",
                           "note":event["note"] if event else "",
                           "reviewed_at":event["reviewed_at"] if event else ""})
        return result


def _save_in_con(con: sqlite3.Connection, kind: str, item_id: str, status: str,
                 edits: dict[str, str], note: str, acknowledge_risks: bool,
                 expected_event_id: int, allow_reopen: bool) -> None:
    if status not in STATUS:
        raise ReviewError(f"Invalid status: {status}")
    allowed = set(EDITABLE_CLAIM if kind=="claim" else EDITABLE_MATCH)
    if any(k not in allowed for k in edits):
        raise ReviewError("Attempt to edit immutable/source fields")
    row = _effective(con,kind,item_id)
    if row["review_event_id"] != expected_event_id:
        raise ReviewError("This record was changed in another session. Refresh the page before saving.")
    if row["review_base_changed"]:
        raise ReviewError("Imported base record changed since review; reconcile the source first.")
    if row["review_status"] in ("APPROVED","REJECTED") and (status != row["review_status"] or edits) and not allow_reopen:
        raise ReviewError("This record is already reviewed. Explicitly unlock it to change the decision.")
    if status=="REJECTED" and not note.strip():
        raise ReviewError("Please give a reason before rejecting a record.")
    if kind=="claim":
        claim=_claim_detail(con,item_id)
        if status=="APPROVED":
            risks=risks_for_claim(claim)
            if "SOURCE_UNRESOLVED" in risks or "QUOTE_NOT_ANCHORED" in risks:
                raise ReviewError("Cannot approve without a resolved, anchored source quotation.")
            if risks and not acknowledge_risks:
                raise ReviewError("Risk flags require explicit acknowledgement after checking source context: "+", ".join(risks))
        if row["review_status"] == "APPROVED" and status!="APPROVED":
            related=con.execute("SELECT match_id,baseline_claim_id,followup_claim_id FROM matches WHERE baseline_claim_id=? OR followup_claim_id=?",(item_id,item_id)).fetchall()
            for m in related:
                if _effective(con,"match",m["match_id"])["review_status"]=="APPROVED":
                    raise ReviewError("Approved matches depend on this claim. Re-review or reject those matches first.")
    else:
        if status=="APPROVED":
            for claim_id in (row["baseline_claim_id"],row["followup_claim_id"]):
                if _effective(con,"claim",claim_id)["review_status"] != "APPROVED":
                    raise ReviewError("Both source claims must be approved before approving a match.")
            if row.get("chronology_check") != "BEFORE":
                raise ReviewError("Chronology is not BEFORE. Review chronology before approving.")
    changes = {k:row.get(k,"") for k in allowed if row.get(k,"") != _get_base(con,kind,item_id).get(k,"")}
    for k,value in edits.items():
        if not isinstance(value,str): raise ReviewError(f"{k} must be text")
        if len(value)>20000: raise ReviewError(f"{k} is too long")
        changes[k]=value.strip()
    if not changes and status==row["review_status"] and not note.strip():
        raise ReviewError("No change to save")
    table,key=_kind_table(kind)
    original=con.execute(f"SELECT raw_json FROM {table} WHERE {key}=?",(item_id,)).fetchone()[0]
    con.execute("""INSERT INTO human_review_events
            (entity_type,entity_id,review_status,changes_json,note,risk_acknowledged,source_hash,reviewed_at)
            VALUES(?,?,?,?,?,?,?,?)""",(kind,item_id,status,json.dumps(changes,ensure_ascii=False),note.strip(),
             int(acknowledge_risks),hashlib.sha256(original.encode()).hexdigest(),stamp()))


def _get_base(con: sqlite3.Connection,kind: str,item_id: str)->dict[str,str]:
    table,key=_kind_table(kind)
    raw=con.execute(f"SELECT raw_json FROM {table} WHERE {key}=?",(item_id,)).fetchone()[0]
    return json.loads(raw)


def save_review(path: Path, kind: str, item_id: str, status: str,
                edits: dict[str, str] | None = None, note: str = "", acknowledge_risks: bool = False,
                expected_event_id: int = 0, allow_reopen: bool = False) -> None:
    with closing(open_db(path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            _save_in_con(con,kind,item_id,status,edits or {},note,acknowledge_risks,expected_event_id,allow_reopen)
            con.commit()
        except Exception:
            con.rollback()
            raise


def batch_review_claims(path: Path, selected: dict[str, int], status: str,
                        note: str, acknowledge_risks: bool) -> int:
    if status not in ("APPROVED", "REJECTED"):
        raise ReviewError("Only approve/reject are supported in batch mode")
    if not selected:
        raise ReviewError("Select at least one claim")
    if status=="REJECTED" and not note.strip():
        raise ReviewError("Batch rejection requires a reason")
    with closing(open_db(path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            for cid,version in selected.items():
                _save_in_con(con,"claim",cid,status,{},note,acknowledge_risks,version,False)
            con.commit()
        except Exception:
            con.rollback()
            raise
    return len(selected)


def save_duplicate_decision(path: Path, claim_a: str, claim_b: str, reason: str, decision: str, note: str) -> None:
    if decision not in ("DUPLICATE","NOT_DUPLICATE","NEEDS_REVIEW"):
        raise ReviewError("Invalid duplicate decision")
    if decision != "NEEDS_REVIEW" and not note.strip():
        raise ReviewError("Provide a reason for a duplicate decision")
    with closing(open_db(path)) as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            found=con.execute("SELECT 1 FROM claim_duplicate_candidates WHERE claim_a=? AND claim_b=? AND reason=?",(claim_a,claim_b,reason)).fetchone()
            if not found: raise ReviewError("Unknown duplicate candidate pair")
            con.execute("INSERT INTO duplicate_review_events(claim_a,claim_b,reason,decision,note,reviewed_at) VALUES(?,?,?,?,?,?)",(claim_a,claim_b,reason,decision,note.strip(),stamp()))
            con.commit()
        except Exception:
            con.rollback()
            raise


def history(path: Path, kind: str, item_id: str) -> list[dict[str,Any]]:
    with closing(open_db(path)) as con:
        return [dict(row) for row in con.execute("""SELECT event_id,review_status,changes_json,note,risk_acknowledged,reviewed_at
                    FROM human_review_events WHERE entity_type=? AND entity_id=? ORDER BY event_id DESC""",(kind,item_id))]


def export_csv(path: Path, kind: str, initiative: str | None = None) -> bytes:
    if kind not in ("claim","match"):
        raise ReviewError("Invalid CSV export kind")
    rows=list_claims(path, initiative) if kind=="claim" else list_matches(path, initiative)
    # Source columns are maintained; helper fields from the review UI are omitted.
    with closing(open_db(path)) as con:
        base_row = con.execute("SELECT raw_json FROM "+("claims" if kind=="claim" else "matches")+" LIMIT 1").fetchone()
    cols=list(json.loads(base_row[0]).keys()) if base_row else []
    cols += [x for x in ("review_note","reviewed_at","review_event_id") if x not in cols]
    buf=io.StringIO()
    writer=csv.DictWriter(buf,fieldnames=cols,extrasaction="ignore",lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def summary(path: Path) -> dict[str,Any]:
    claims=list_claims(path)
    matches=list_matches(path)
    duplicates=list_duplicates(path)
    return {"claims":len(claims),"matches":len(matches),
            "claim_statuses":dict(Counter(x["review_status"] for x in claims)),
            "match_statuses":dict(Counter(x["review_status"] for x in matches)),
            "duplicates_pending":sum(d["decision"]=="NEEDS_REVIEW" for d in duplicates)}

if __name__ == "__main__":
    import argparse
    parser=argparse.ArgumentParser(description="Inspect human-reviewed SQLite data without calling any API")
    parser.add_argument("command",choices=("status",))
    parser.add_argument("--db",type=Path,default=DEFAULT_DB)
    args=parser.parse_args()
    try:
        initialize(args.db)
        print(json.dumps(summary(args.db),ensure_ascii=False,indent=2))
    except (sqlite3.DatabaseError,OSError,ReviewError) as exc:
        print("ERROR:",exc)
        raise SystemExit(1)
