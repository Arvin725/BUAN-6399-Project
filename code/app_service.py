#!/usr/bin/env python3
"""Durable app orchestration for BUAN 6399's source-grounded research pipeline.

- Uploads are immutable files under data/uploads/<job-id>/.
- Extraction results, progress and reviews live in SQLite, not output/*.json.
- A separate Python process performs API calls; successful chunks are checkpointed.
- Historical candidates are deliberately conservative and NEVER certified outcomes.
- Existing legacy and r2_* SQLite tables are neither removed nor modified.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from research_pipeline import (
    ALLOWED_EXT, DEFAULT_MODEL, MAX_FILES, OpenAIExtractor,
    ResearchError, build_batch, entity_key, group_sections, prepare, publication_date as source_publication_date,
)
from research_schema import ResearchBatch, audit_batch
from research_quality import screen_extraction_gaps
from research_semantics import evaluate_relation, short_comparison_label
from commitment_presenter import feature_title

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "output" / "research.sqlite3"
UPLOAD_ROOT = ROOT / "data" / "uploads"

DDL = """
CREATE TABLE IF NOT EXISTS app_jobs (
  job_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  status TEXT NOT NULL,
  files_json TEXT NOT NULL,
  model TEXT NOT NULL,
  max_calls INTEGER NOT NULL,
  api_attempts INTEGER NOT NULL DEFAULT 0,
  total_chunks INTEGER NOT NULL DEFAULT 0,
  completed_chunks INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  batch_id TEXT
);
CREATE INDEX IF NOT EXISTS app_jobs_created ON app_jobs(created_at DESC);
CREATE TABLE IF NOT EXISTS app_chunks (
  job_id TEXT NOT NULL,
  chunk_number INTEGER NOT NULL,
  input_sha256 TEXT NOT NULL,
  response_json TEXT NOT NULL,
  PRIMARY KEY(job_id, chunk_number),
  FOREIGN KEY(job_id) REFERENCES app_jobs(job_id)
);
CREATE TABLE IF NOT EXISTS app_batches (
  job_id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL,
  batch_json TEXT NOT NULL,
  audit_json TEXT NOT NULL,
  diagnostics_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(job_id) REFERENCES app_jobs(job_id)
);
CREATE TABLE IF NOT EXISTS app_reviews (
  event_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  decision TEXT NOT NULL,
  reviewer TEXT NOT NULL,
  rationale TEXT NOT NULL,
  correction_field TEXT,
  correction_value TEXT,
  reviewed_at TEXT NOT NULL,
  FOREIGN KEY(job_id) REFERENCES app_jobs(job_id)
);
CREATE INDEX IF NOT EXISTS app_reviews_target ON app_reviews(job_id, target_type, target_id, reviewed_at);
CREATE TABLE IF NOT EXISTS app_repair_jobs (
  repair_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  status TEXT NOT NULL,
  sections_json TEXT NOT NULL,
  model TEXT NOT NULL,
  base_revision INTEGER NOT NULL,
  max_calls INTEGER NOT NULL,
  api_attempts INTEGER NOT NULL DEFAULT 0,
  completed_sections INTEGER NOT NULL DEFAULT 0,
  new_evidence INTEGER NOT NULL DEFAULT 0,
  revision INTEGER,
  error_message TEXT,
  FOREIGN KEY(job_id) REFERENCES app_jobs(job_id)
);
CREATE INDEX IF NOT EXISTS app_repair_jobs_created ON app_repair_jobs(job_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS app_repair_one_active ON app_repair_jobs(job_id)
  WHERE status IN ('QUEUED', 'RUNNING');
CREATE TABLE IF NOT EXISTS app_repair_chunks (
  repair_id TEXT NOT NULL,
  section_id TEXT NOT NULL,
  input_sha256 TEXT NOT NULL,
  response_json TEXT NOT NULL,
  PRIMARY KEY(repair_id, section_id),
  FOREIGN KEY(repair_id) REFERENCES app_repair_jobs(repair_id)
);
CREATE TABLE IF NOT EXISTS app_batch_revisions (
  job_id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  repair_id TEXT NOT NULL UNIQUE,
  batch_json TEXT NOT NULL,
  audit_json TEXT NOT NULL,
  diagnostics_json TEXT NOT NULL,
  replies_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(job_id, revision),
  FOREIGN KEY(job_id) REFERENCES app_jobs(job_id)
);
"""


class AppError(ValueError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect(db: Path = DEFAULT_DB):
    """Commit or rollback and ALWAYS close the SQLite handle."""
    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def initialize(db: Path = DEFAULT_DB) -> None:
    with connect(db) as con:
        con.executescript(DDL)
        # Upgrade existing v0.1/v0.1.1 databases without deleting old jobs/data.
        columns = {row["name"] for row in con.execute("PRAGMA table_info(app_jobs)")}
        if "api_attempts" not in columns:
            con.execute("ALTER TABLE app_jobs ADD COLUMN api_attempts INTEGER NOT NULL DEFAULT 0")
            # Older jobs only recorded *successful* chunks. Count at least these.
            con.execute("UPDATE app_jobs SET api_attempts=completed_chunks")


def _name(filename: str) -> str:
    name = Path(filename.replace("\\", "/")).name
    name = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]", "_", name).strip("._")
    if not name or Path(name).suffix.casefold() not in ALLOWED_EXT:
        raise AppError(f"Unsupported file: {filename}")
    return name[:160]


def submit_job(
    files: list[tuple[str, bytes]], *, model: str | None = None,
    max_calls: int = 200, db: Path = DEFAULT_DB, upload_root: Path = UPLOAD_ROOT,
) -> str:
    """Copy a validated immutable input set, then register a queued job.

    This function intentionally does not call any AI API. `process_job` does.
    """
    if not files or len(files) > MAX_FILES:
        raise AppError(f"Upload 1–{MAX_FILES} documents.")
    if not (1 <= max_calls <= 300):
        raise AppError("max_calls must be between 1 and 300.")
    safe_files: list[tuple[str, bytes, str]] = []
    seen_sha: set[str] = set()
    names: set[str] = set()
    for filename, data in files:
        clean = _name(filename)
        if not data or len(data) > 30 * 1024 * 1024:
            raise AppError(f"{clean}: empty or above 30 MB")
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen_sha:
            raise AppError("Identical files in a single upload are not allowed")
        if clean.casefold() in names:
            raise AppError("Distinct files cannot share the same filename")
        seen_sha.add(digest)
        names.add(clean.casefold())
        safe_files.append((clean, data, filename))

    initialize(db)
    job_id = "job_" + uuid.uuid4().hex[:22]
    directory = Path(upload_root) / job_id
    directory.mkdir(parents=True, exist_ok=False)
    manifest: list[dict[str, str | int]] = []
    for filename, data, original_name in safe_files:
        destination = directory / filename
        destination.write_bytes(data)
        manifest.append({"path": str(destination.resolve()), "name": filename,
                         "original_name": original_name,
                         "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    now = utc_now()
    with connect(db) as con:
        con.execute(
            "INSERT INTO app_jobs(job_id,created_at,updated_at,status,files_json,model,max_calls) "
            "VALUES(?,?,?,?,?,?,?)",
            (job_id, now, now, "QUEUED", json.dumps(manifest, ensure_ascii=False),
             model.strip() if model and model.strip() else os.getenv("OPENAI_MODEL", DEFAULT_MODEL), max_calls),
        )
    return job_id


def job_info(job_id: str, db: Path = DEFAULT_DB) -> dict[str, Any]:
    initialize(db)
    with connect(db) as con:
        row = con.execute("SELECT * FROM app_jobs WHERE job_id=?", (job_id,)).fetchone()
    if not row:
        raise AppError("Job not found")
    value = dict(row)
    value["files"] = json.loads(value.pop("files_json"))
    return value


def list_jobs(db: Path = DEFAULT_DB, limit: int = 80) -> list[dict[str, Any]]:
    initialize(db)
    with connect(db) as con:
        rows = con.execute("SELECT job_id,created_at,status,total_chunks,completed_chunks,"
                           "max_calls,api_attempts,batch_id,model,error_message,files_json FROM app_jobs "
                           "ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)).fetchall()
    return [{**{k: v for k, v in dict(row).items() if k != "files_json"},
             "filenames": [x.get("original_name", x["name"]) for x in json.loads(row["files_json"])]} for row in rows]


def _state(db: Path, job_id: str, status: str, **updates: Any) -> None:
    permitted = {"total_chunks", "completed_chunks", "error_message", "batch_id"}
    if set(updates) - permitted:
        raise AppError("Invalid job state field")
    values = {"status": status, "updated_at": utc_now(), **updates}
    with connect(db) as con:
        cols = ", ".join(f"{k}=?" for k in values)
        con.execute(f"UPDATE app_jobs SET {cols} WHERE job_id=?", (*values.values(), job_id))


def _payload(group: list[Any], prepared: Any, index: int) -> dict[str, Any]:
    dates = {d.document_id: d.publication_date.isoformat() if d.publication_date else None
             for d in prepared.documents}
    return {
        "instruction": f"Chunk {index} of {len(prepared.call_groups)}; do not infer from other chunks.",
        "sources": [{"section_id": s.section_id, "locator": s.source_locator,
                     "publication_date": dates.get(s.document_id), "text": s.text} for s in group],
    }


def process_job(
    job_id: str, *, db: Path = DEFAULT_DB,
    extractor_factory: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Perform a queued job; preserve every successful chunk for explicit retry.

    The worker is claim-locked by a single SQLite UPDATE. The cumulative API
    attempt authorization is enforced transactionally; exceeding the allocation
    PAUSES this job instead of failing before analysis begins.
    """
    initialize(db)
    with connect(db) as con:
        claimed = con.execute(
            "UPDATE app_jobs SET status='PREPARING',updated_at=?,error_message=NULL "
            "WHERE job_id=? AND status IN ('QUEUED','FAILED','PAUSED')", (utc_now(), job_id)
        ).rowcount
    if not claimed:
        raise AppError("Job is already running or complete")
    try:
        job = job_info(job_id, db)
        files = []
        for item in job["files"]:
            path = Path(item["path"])
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise AppError(f"Uploaded file changed after submission: {item['name']}")
            files.append((item["name"], data))
        prepared = prepare(files)
        total = len(prepared.call_groups)
        _state(db, job_id, "PREFLIGHT", total_chunks=total)
        # No full-job cap rejection. A long document is processed in explicitly
        # authorized stages, with a durable checkpoint for each completed chunk.
        factory = extractor_factory or (lambda model: OpenAIExtractor(model=model))
        with connect(db) as con:
            cached_rows = con.execute(
                "SELECT chunk_number,input_sha256,response_json FROM app_chunks WHERE job_id=?", (job_id,)
            ).fetchall()
        cached = {r["chunk_number"]: r for r in cached_rows}
        if len(cached) > total:
            raise AppError("Checkpoint contains unexpected extra chunks")
        responses = []
        extractor = None
        for position, group in enumerate(prepared.call_groups, 1):
            payload = _payload(group, prepared, position)
            signature = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True)
                                       .encode("utf-8")).hexdigest()
            previous = cached.get(position)
            if previous:
                if previous["input_sha256"] != signature:
                    raise AppError("Saved checkpoint does not match current input: refusing unsafe resume")
                answer = json.loads(previous["response_json"])
            else:
                # Count attempted API calls (including failures) so retry does not
                # bypass the user's authorized budget. The extractor uses zero
                # SDK-level automatic retries (see research_pipeline.py).
                with connect(db) as con:
                    claimed_attempt = con.execute(
                        "UPDATE app_jobs SET api_attempts=api_attempts+1, updated_at=? "
                        "WHERE job_id=? AND api_attempts < max_calls",
                        (utc_now(), job_id),
                    ).rowcount
                if not claimed_attempt:
                    _state(db, job_id, "PAUSED", completed_chunks=len(responses),
                           error_message=None)
                    return {"job_id": job_id, "status": "PAUSED",
                            "completed_chunks": len(responses), "total_chunks": total,
                            "remaining_chunks": total-len(responses),
                            "authorized_attempts": job["max_calls"]}
                if extractor is None:
                    extractor = factory(job["model"])
                _state(db, job_id, "ANALYZING", completed_chunks=len(responses))
                answer = extractor.extract(payload)
                if not isinstance(answer, dict) or not isinstance(answer.get("initiatives"), list) or not isinstance(answer.get("evidence"), list):
                    raise AppError(f"LLM returned an invalid response for chunk {position}")
                with connect(db) as con:
                    con.execute("INSERT INTO app_chunks(job_id,chunk_number,input_sha256,response_json) "
                                "VALUES(?,?,?,?)",
                                (job_id, position, signature, json.dumps(answer, ensure_ascii=False)))
            responses.append(answer)
            _state(db, job_id, "ANALYZING", completed_chunks=len(responses))
        _state(db, job_id, "VALIDATING")
        batch, diagnostics = build_batch(prepared, responses, job["model"])
        audit = audit_batch(batch)
        # Always preserve the preliminary result for inspection, never auto-approve it.
        diagnostics = {**diagnostics, "coverage_warning": any(d.parser_status.value != "COMPLETE" for d in batch.documents),
                       "full_document_scan_attempted": len(responses) == total}
        status = "BLOCKED" if audit.blocked_ids else "PRELIMINARY"
        with connect(db) as con:
            con.execute(
                "INSERT INTO app_batches(job_id,batch_id,batch_json,audit_json,diagnostics_json,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (job_id, batch.batch_id, batch.model_dump_json(), audit.model_dump_json(),
                 json.dumps(diagnostics, ensure_ascii=False, default=str), utc_now()),
            )
            con.execute("UPDATE app_jobs SET status=?,batch_id=?,updated_at=?,error_message=NULL "
                        "WHERE job_id=?", (status, batch.batch_id, utc_now(), job_id))
        return {"job_id": job_id, "status": status, "batch_id": batch.batch_id,
                "evidence_count": len(batch.evidence), "calls": total}
    except Exception as exc:
        # Never mislabel incomplete work as completed. Successful chunks remain resumable.
        _state(db, job_id, "FAILED", error_message=str(exc)[:1500])
        raise


def authorize_next_stage(job_id: str, additional_calls: int, *, db: Path = DEFAULT_DB) -> int:
    """Grant ONLY a user-requested additional API attempt budget, same job/model.

    Does not send API calls itself. Returns the new cumulative authorized budget.
    Existing checkpoints and document inputs are preserved.
    """
    if not isinstance(additional_calls, int) or not 1 <= additional_calls <= 100:
        raise AppError("Additional API calls must be between 1 and 100 per approval")
    initialize(db)
    with connect(db) as con:
        job = con.execute("SELECT status,max_calls,total_chunks,api_attempts "
                          "FROM app_jobs WHERE job_id=?", (job_id,)).fetchone()
        if not job:
            raise AppError("Job not found")
        if job["status"] not in {"PAUSED", "FAILED"}:
            raise AppError("Only paused jobs or failed jobs can request more calls")
        if job["total_chunks"] <= 0:
            raise AppError("No parsed chunks available; resolve the parsing failure first")
        if job["api_attempts"] < job["max_calls"]:
            raise AppError("This job still has unused authorization; retry without adding calls")
        new_budget = min(300, job["max_calls"] + additional_calls)
        if new_budget <= job["max_calls"]:
            raise AppError("Maximum job budget reached (300 API attempts)")
        updated = con.execute(
            "UPDATE app_jobs SET max_calls=?,status='QUEUED',updated_at=?,error_message=NULL "
            "WHERE job_id=? AND status=? AND max_calls=? AND api_attempts=?",
            (new_budget, utc_now(), job_id, job["status"], job["max_calls"], job["api_attempts"]),
        ).rowcount
        if not updated:
            raise AppError("Job state changed while authorizing. Refresh and try again")
        return new_budget


def recover_stale_job(job_id: str, *, db: Path = DEFAULT_DB, stale_minutes: int = 10) -> bool:
    """Explicitly mark an apparently abandoned process as retryable.

    Never take over a fresh running job. Call from a user-initiated action only.
    """
    job = job_info(job_id, db)
    if job["status"] not in {"PREPARING", "PREFLIGHT", "ANALYZING", "VALIDATING"}:
        return False
    updated = datetime.fromisoformat(job["updated_at"])
    if updated >= datetime.now(timezone.utc) - timedelta(minutes=stale_minutes):
        return False
    with connect(db) as con:
        changed = con.execute(
            "UPDATE app_jobs SET status='FAILED',updated_at=?,error_message=? "
            "WHERE job_id=? AND updated_at=? AND status=?",
            (utc_now(), "Previous worker appears interrupted; saved chunks can be resumed.",
             job_id, job["updated_at"], job["status"]),
        ).rowcount
    return bool(changed)


def start_worker(job_id: str, db: Path = DEFAULT_DB) -> int:
    """Launch local subprocess: UI remains responsive and can be refreshed."""
    args = [sys.executable, str(Path(__file__).resolve()), "work", "--job", job_id, "--db", str(Path(db).resolve())]
    options = {"cwd": str(ROOT), "stdin": subprocess.DEVNULL,
               "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
               "close_fds": True}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        options["start_new_session"] = True
    return subprocess.Popen(args, **options).pid


def result(job_id: str, db: Path = DEFAULT_DB) -> tuple[ResearchBatch, dict[str, Any], dict[str, Any]]:
    initialize(db)
    with connect(db) as con:
        row = con.execute(
            "SELECT batch_json,audit_json,diagnostics_json,revision "
            "FROM app_batch_revisions WHERE job_id=? ORDER BY revision DESC LIMIT 1", (job_id,)
        ).fetchone()
        if row is None:
            row = con.execute("SELECT batch_json,audit_json,diagnostics_json,0 AS revision "
                              "FROM app_batches WHERE job_id=?", (job_id,)).fetchone()
    if not row:
        raise AppError("No completed research batch for this job")
    batch = ResearchBatch.model_validate_json(row["batch_json"])
    # Recalculate audit; never trust a stored JSON flag over current schema validation.
    audit = audit_batch(batch).model_dump(mode="json")
    diagnostics = json.loads(row["diagnostics_json"])
    diagnostics["research_revision"] = row["revision"]
    return batch, audit, diagnostics



# Targeted recall repair is opt-in. Never modify the original app_batches row or
# any app_chunks response: both remain audit evidence of the first paid analysis.
REPAIR_LIMIT = 5
REPAIR_ACTIVE = frozenset({"QUEUED", "RUNNING"})


def _load_original_inputs(job_id: str, db: Path):
    job = job_info(job_id, db)
    if job["status"] not in {"PRELIMINARY", "BLOCKED"}:
        raise AppError("Original document analysis has not finished")
    files = []
    for item in job["files"]:
        path = Path(item["path"])
        if not path.is_file():
            raise AppError(f"Original uploaded document missing: {item['name']}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise AppError("Original document hash changed. Refusing to repair")
        files.append((item["name"], data))
    prepared = prepare(files)
    # The installed parser might have improved publication-date detection since
    # the original paid run. Preserve its saved metadata for checkpoint hashes;
    # do NOT manufacture a different historical model input or new date.
    with connect(db) as con:
        original = con.execute("SELECT batch_json FROM app_batches WHERE job_id=?", (job_id,)).fetchone()
    if original is None:
        raise AppError("Original research snapshot missing")
    saved = ResearchBatch.model_validate_json(original["batch_json"])
    prepared_ids = [(s.section_id, s.document_id, s.source_locator, s.text)
                    for s in prepared.sections]
    saved_ids = [(s.section_id, s.document_id, s.source_locator, s.text)
                 for s in saved.source_sections]
    if prepared_ids != saved_ids:
        raise AppError("Source parsing changed since original analysis; refusing unsafe repair")
    prepared.documents = saved.documents
    prepared.sections = saved.source_sections
    prepared.call_groups = group_sections(prepared.sections)
    with connect(db) as con:
        rows = con.execute("SELECT chunk_number, input_sha256, response_json FROM app_chunks "
                           "WHERE job_id=?", (job_id,)).fetchall()
    cached = {row["chunk_number"]: row for row in rows}
    if len(cached) != len(prepared.call_groups):
        raise AppError("Missing original chunk checkpoints; cannot safely merge a repair")
    replies = []
    for idx, group in enumerate(prepared.call_groups, 1):
        payload = _payload(group, prepared, idx)
        signature = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True)
                                   .encode("utf-8")).hexdigest()
        if idx not in cached or cached[idx]["input_sha256"] != signature:
            raise AppError("Original chunk layout changed; unsafe to merge with cached analysis")
        replies.append(json.loads(cached[idx]["response_json"]))
    return job, prepared, replies


def repair_candidates(job_id: str, db: Path = DEFAULT_DB) -> list[dict[str, Any]]:
    batch, _, _ = result(job_id, db)
    return screen_extraction_gaps(batch)["potential_gaps"]


def _revision_number(job_id: str, db: Path) -> int:
    with connect(db) as con:
        return int(con.execute(
            "SELECT COALESCE(MAX(revision),0) FROM app_batch_revisions WHERE job_id=?",
            (job_id,),
        ).fetchone()[0])


def submit_repair(job_id: str, section_ids: list[str], *, db: Path = DEFAULT_DB) -> str:
    """Authorize precisely one LLM attempt per selected source section.

    Candidates are generated from saved source text, never arbitrary user input.
    Worker is launched separately and only after an explicit UI confirmation.
    """
    if not section_ids or len(section_ids) > REPAIR_LIMIT or len(section_ids) != len(set(section_ids)):
        raise AppError(f"Select 1–{REPAIR_LIMIT} distinct candidate sections")
    initialize(db)
    # Validate hashes and checkpoint compatibility BEFORE any API authorization.
    job, prepared, _ = _load_original_inputs(job_id, db)
    allowed = {x["section_id"] for x in repair_candidates(job_id, db)}
    if not set(section_ids).issubset(allowed):
        raise AppError("Selected sections are no longer flagged; refresh the research view")
    if not set(section_ids).issubset({s.section_id for s in prepared.sections}):
        raise AppError("Selected source sections were not found in the immutable input")
    now, repair_id = utc_now(), "repair_" + uuid.uuid4().hex[:22]
    with connect(db) as con:
        active = con.execute("SELECT repair_id FROM app_repair_jobs WHERE job_id=? "
                             "AND status IN ('QUEUED','RUNNING') LIMIT 1", (job_id,)).fetchone()
        if active:
            raise AppError("A targeted repair is already queued or running for this analysis")
        base_revision = int(con.execute(
            "SELECT COALESCE(MAX(revision),0) FROM app_batch_revisions WHERE job_id=?",
            (job_id,),
        ).fetchone()[0])
        con.execute(
            "INSERT INTO app_repair_jobs (repair_id,job_id,created_at,updated_at,status,sections_json,"
            "model,base_revision,max_calls) VALUES (?,?,?,?,?,?,?,?,?)",
            (repair_id, job_id, now, now, "QUEUED", json.dumps(section_ids, ensure_ascii=False),
             job["model"], base_revision, len(section_ids)),
        )
    return repair_id


def repair_info(repair_id: str, db: Path = DEFAULT_DB) -> dict[str, Any]:
    initialize(db)
    with connect(db) as con:
        row = con.execute("SELECT * FROM app_repair_jobs WHERE repair_id=?", (repair_id,)).fetchone()
    if not row:
        raise AppError("Targeted repair not found")
    info = dict(row)
    info["section_ids"] = json.loads(info.pop("sections_json"))
    with connect(db) as con:
        info["cached_sections"] = int(con.execute(
            "SELECT COUNT(*) FROM app_repair_chunks WHERE repair_id=?", (repair_id,)
        ).fetchone()[0])
    return info


def list_repairs(job_id: str, db: Path = DEFAULT_DB) -> list[dict[str, Any]]:
    initialize(db)
    with connect(db) as con:
        rows = con.execute("SELECT repair_id FROM app_repair_jobs WHERE job_id=? "
                           "ORDER BY created_at DESC,rowid DESC", (job_id,)).fetchall()
    return [repair_info(row["repair_id"], db) for row in rows]


def _repair_state(db: Path, repair_id: str, status: str, **updates: Any) -> None:
    if set(updates) - {"completed_sections", "new_evidence", "revision", "error_message"}:
        raise AppError("Invalid repair state field")
    values = {"status": status, "updated_at": utc_now(), **updates}
    with connect(db) as con:
        con.execute("UPDATE app_repair_jobs SET " + ",".join(f"{key}=?" for key in values)
                    + " WHERE repair_id=?", (*values.values(), repair_id))


def process_repair(repair_id: str, *, db: Path = DEFAULT_DB,
                   extractor_factory: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """Merge only independently validated new facts into a new immutable revision.

    A failed repair retains its checkpoint and original research. One authorized
    API attempt per section, including failures. No silent model retries.
    """
    initialize(db)
    with connect(db) as con:
        claimed = con.execute(
            "UPDATE app_repair_jobs SET status='RUNNING',updated_at=?,error_message=NULL "
            "WHERE repair_id=? AND status IN ('QUEUED','FAILED')", (utc_now(), repair_id),
        ).rowcount
    if not claimed:
        raise AppError("Repair already running or finished")
    try:
        request = repair_info(repair_id, db)
        job_id = request["job_id"]
        if _revision_number(job_id, db) != request["base_revision"]:
            raise AppError("Research changed after repair was scheduled; cancel and review again")
        job, prepared, replies = _load_original_inputs(job_id, db)
        batch_before, _, _ = result(job_id, db)
        by_section = {s.section_id: s for s in prepared.sections}
        section_to_chunk = {s.section_id: ix for ix, group in enumerate(prepared.call_groups)
                            for s in group}
        doc_dates = {d.document_id: d.publication_date.isoformat() if d.publication_date else None
                     for d in prepared.documents}
        selected = request["section_ids"]
        with connect(db) as con:
            rows = con.execute("SELECT section_id,input_sha256,response_json FROM app_repair_chunks "
                               "WHERE repair_id=?", (repair_id,)).fetchall()
        cache = {x["section_id"]: x for x in rows}
        factory = extractor_factory or (lambda model: OpenAIExtractor(model=model))
        extractor = None
        fresh = []
        for section_id in selected:
            sec = by_section[section_id]
            payload = {
                "instruction": "Targeted re-extraction of ONE previously under-covered source section. "
                    "Extract only explicitly grounded substantive facts. Do not infer an outcome, "
                    "resolve a product by guesswork, or override previous evidence.",
                "sources": [{"section_id": sec.section_id, "locator": sec.source_locator,
                             "publication_date": doc_dates.get(sec.document_id), "text": sec.text}],
                "focus": [x["excerpt"] for x in repair_candidates(job_id, db)
                          if x["section_id"] == section_id][:4],
            }
            signature = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True)
                                       .encode("utf-8")).hexdigest()
            previous = cache.get(section_id)
            if previous:
                if previous["input_sha256"] != signature:
                    raise AppError("Saved repair checkpoint does not match current candidate scan")
                answer = json.loads(previous["response_json"])
            else:
                with connect(db) as con:
                    allowed = con.execute("UPDATE app_repair_jobs SET api_attempts=api_attempts+1 "
                                          "WHERE repair_id=? AND api_attempts < max_calls",
                                          (repair_id,)).rowcount
                if not allowed:
                    raise AppError("API attempt budget exhausted; retry requires new authorization")
                if extractor is None:
                    extractor = factory(request["model"])
                answer = extractor.extract(payload)
                if not isinstance(answer, dict) or not isinstance(answer.get("initiatives"), list) or not isinstance(answer.get("evidence"), list):
                    raise AppError(f"Invalid LLM response for {section_id}")
                with connect(db) as con:
                    con.execute("INSERT INTO app_repair_chunks(repair_id,section_id,input_sha256,response_json) "
                                "VALUES(?,?,?,?)",
                                (repair_id, section_id, signature, json.dumps(answer, ensure_ascii=False)))
            fresh.append((section_id, answer))
            _repair_state(db, repair_id, "RUNNING", completed_sections=len(fresh))
        # Apply independent repairs to the original responses; do not edit them.
        # Previously approved evidence and coding keep their original IDs.
        accepted = {(obj.get("section_id"), obj.get("quote"), obj.get("type"))
                    for response in replies for obj in response.get("evidence", [])
                    if isinstance(obj, dict)}
        for section_id, patch in fresh:
            ix = section_to_chunk[section_id]
            merged = dict(replies[ix])
            merged["initiatives"] = [*merged.get("initiatives", []), *patch["initiatives"]]
            new_evidence = []
            for obj in patch["evidence"]:
                if not isinstance(obj, dict) or obj.get("section_id") != section_id:
                    continue
                key = (obj.get("section_id"), obj.get("quote"), obj.get("type"))
                if key not in accepted:
                    new_evidence.append(obj)
                    accepted.add(key)
            merged["evidence"] = [*merged.get("evidence", []), *new_evidence]
            replies[ix] = merged
        # Support multiple repair rounds: persist the *cumulative* responses
        # alongside every revision, never just the most recent patch.
        if request["base_revision"]:
            with connect(db) as con:
                prior = con.execute("SELECT replies_json FROM app_batch_revisions "
                                    "WHERE job_id=? AND revision=?",
                                    (job_id, request["base_revision"])).fetchone()
            if prior is None:
                raise AppError("Previous repair revision missing")
            previous_replies = json.loads(prior["replies_json"])
            if len(previous_replies) != len(replies):
                raise AppError("Previous repair responses do not match original job")
            # Reapply the new patch to previous complete response snapshot, not
            # to a bare original batch (which would lose earlier repairs).
            for ix, current in enumerate(replies):
                existing = previous_replies[ix]
                past_keys = {(o.get("section_id"),o.get("quote"),o.get("type"))
                             for o in existing.get("evidence", []) if isinstance(o, dict)}
                additional = [o for o in current.get("evidence", []) if isinstance(o, dict)
                              and (o.get("section_id"),o.get("quote"),o.get("type")) not in past_keys]
                old_inits = list(existing.get("initiatives", []))
                prior_names = {(str(o.get("name")),str(o.get("bank"))) for o in old_inits if isinstance(o,dict)}
                inits = [o for o in current.get("initiatives", []) if isinstance(o,dict)
                         and (str(o.get("name")),str(o.get("bank"))) not in prior_names]
                previous_replies[ix] = {**existing,
                                        "evidence": [*existing.get("evidence", []), *additional],
                                        "initiatives": [*old_inits, *inits]}
            replies = previous_replies
        updated_batch, diagnostics = build_batch(prepared, replies, job["model"])
        previous_ids = {e.evidence_id for e in batch_before.evidence}
        updated_ids = {e.evidence_id for e in updated_batch.evidence}
        if not previous_ids.issubset(updated_ids):
            raise AppError("Repair would remove existing evidence; original is preserved")
        old_codes = {c.coding_id for c in batch_before.coding}
        if not old_codes.issubset({c.coding_id for c in updated_batch.coding}):
            raise AppError("Repair would remove existing research coding; original is preserved")
        added = len(updated_ids - previous_ids)
        if added == 0:
            _repair_state(db, repair_id, "NO_NEW_EVIDENCE", new_evidence=0)
            return {"repair_id": repair_id, "status": "NO_NEW_EVIDENCE", "new_evidence": 0}
        audit = audit_batch(updated_batch)
        revision = request["base_revision"] + 1
        diagnostics = {**diagnostics, "repair_id": repair_id, "research_revision": revision,
                       "targeted_repair": True, "new_evidence": added,
                       "full_document_scan_attempted": True,
                       "coverage_warning": any(d.parser_status.value != "COMPLETE"
                                               for d in updated_batch.documents)}
        with connect(db) as con:
            latest = con.execute("SELECT COALESCE(MAX(revision),0) FROM app_batch_revisions "
                                 "WHERE job_id=?", (job_id,)).fetchone()[0]
            if int(latest) != request["base_revision"]:
                raise AppError("Concurrent research revision detected; refusing to overwrite")
            con.execute("INSERT INTO app_batch_revisions "
                        "(job_id,revision,repair_id,batch_json,audit_json,diagnostics_json,replies_json,created_at) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (job_id,revision,repair_id,updated_batch.model_dump_json(),audit.model_dump_json(),
                         json.dumps(diagnostics, ensure_ascii=False, default=str),
                         json.dumps(replies, ensure_ascii=False),utc_now()))
            con.execute("UPDATE app_repair_jobs SET status='COMPLETE',revision=?,new_evidence=?,"
                        "completed_sections=?,updated_at=? WHERE repair_id=?",
                        (revision,added,len(selected),utc_now(),repair_id))
        return {"repair_id": repair_id, "status": "COMPLETE", "revision": revision,
                "new_evidence": added}
    except Exception as exc:
        _repair_state(db, repair_id, "FAILED", error_message=str(exc)[:1500])
        raise


def start_repair_worker(repair_id: str, db: Path = DEFAULT_DB) -> int:
    """Launch isolated repair subprocess; the existing UI session stays responsive."""
    args = [sys.executable, str(Path(__file__).resolve()), "repair", "--repair-id", repair_id,
            "--db", str(Path(db).resolve())]
    options = {"cwd": str(ROOT), "stdin": subprocess.DEVNULL,
               "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
               "close_fds": True}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        options["start_new_session"] = True
    return subprocess.Popen(args, **options).pid


def authorize_repair_retry(repair_id: str, additional_calls: int = 1, *, db: Path = DEFAULT_DB) -> int:
    """Explicitly add a small paid API budget after an interrupted attempt."""
    if not isinstance(additional_calls, int) or not 1 <= additional_calls <= 5:
        raise AppError("Additional authorization must be between 1 and 5 calls")
    item = repair_info(repair_id, db)
    if item["status"] != "FAILED" or item["api_attempts"] < item["max_calls"]:
        raise AppError("Additional API authorization is not currently required")
    if item["max_calls"] + additional_calls > 15:
        raise AppError("Repair authorization maximum is 15 attempts; start a fresh review")
    with connect(db) as con:
        done = con.execute("UPDATE app_repair_jobs SET max_calls=max_calls+?,status='QUEUED',"
                           "error_message=NULL,updated_at=? WHERE repair_id=? AND status='FAILED' "
                           "AND max_calls=? AND api_attempts=?",
                           (additional_calls, utc_now(), repair_id, item["max_calls"], item["api_attempts"])).rowcount
    if not done:
        raise AppError("Repair state changed; refresh before retrying")
    return item["max_calls"] + additional_calls


def retry_repair(repair_id: str, *, db: Path = DEFAULT_DB) -> None:
    """Retry only when authorized attempts remain; never authorize silently."""
    item = repair_info(repair_id, db)
    complete_cache = item["cached_sections"] == len(item["section_ids"])
    if item["status"] != "FAILED" or (
        item["api_attempts"] >= item["max_calls"] and not complete_cache
    ):
        raise AppError("Repair retry requires a failed state and sufficient authorization")
    # A failed repair may contain successful source checkpoints, which are reused.
    with connect(db) as con:
        con.execute("UPDATE app_repair_jobs SET status='QUEUED',error_message=NULL,updated_at=? "
                    "WHERE repair_id=? AND status='FAILED'", (utc_now(), repair_id))


def recover_stale_repair(repair_id: str, *, db: Path = DEFAULT_DB,
                         stale_minutes: int = 10) -> bool:
    """Manual recovery of an interrupted background process; keep checkpoints."""
    item = repair_info(repair_id, db)
    if item["status"] != "RUNNING":
        return False
    updated = datetime.fromisoformat(item["updated_at"])
    if updated >= datetime.now(timezone.utc) - timedelta(minutes=stale_minutes):
        return False
    with connect(db) as con:
        done = con.execute("UPDATE app_repair_jobs SET status='FAILED',updated_at=?,"
                           "error_message=? WHERE repair_id=? AND status='RUNNING' "
                           "AND updated_at=?",
                           (utc_now(),"Repair worker appears interrupted; checkpoints preserved.",
                            repair_id,item["updated_at"])).rowcount
    return bool(done)

def add_review(
    job_id: str, *, target_type: str, target_id: str, decision: str,
    reviewer: str, rationale: str = "", correction_field: str = "",
    correction_value: str = "", db: Path = DEFAULT_DB,
) -> str:
    if target_type not in {"EVIDENCE", "CODING", "LINK", "CROSS_LINK"} or decision not in {"CORRECT", "INCORRECT", "UNCERTAIN"}:
        raise AppError("Unsupported review type or decision")
    if not reviewer.strip():
        raise AppError("Reviewer ID is required")
    if decision == "INCORRECT" and not (rationale.strip() or (correction_field.strip() and correction_value.strip())):
        raise AppError("Incorrect decisions require an explanation or a specific correction")
    batch, audit, _ = result(job_id, db)
    allowed = {
        "EVIDENCE": {x.evidence_id for x in batch.evidence},
        "CODING": {x.coding_id for x in batch.coding},
        "LINK": {x.link_id for x in batch.links},
    }
    if target_type == "CROSS_LINK":
        allowed["CROSS_LINK"] = {l["candidate_id"] for l in historical_candidates(job_id, db)}
        if decision == "CORRECT" and not rationale.strip():
            raise AppError("Cross-document relationship approval requires a supporting rationale")
    if target_id not in allowed[target_type]:
        raise AppError("Review target not found in batch")
    if decision == "CORRECT" and target_id in audit["blocked_ids"]:
        raise AppError("Cannot approve blocked evidence without a corrected re-analysis")
    event_id = "review_" + uuid.uuid4().hex
    with connect(db) as con:
        con.execute(
            "INSERT INTO app_reviews(event_id,job_id,target_type,target_id,decision,reviewer,rationale,"
            "correction_field,correction_value,reviewed_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (event_id, job_id, target_type, target_id, decision, reviewer.strip(), rationale.strip(),
             correction_field.strip() or None, correction_value.strip() or None, utc_now()),
        )
    return event_id


def reviews(job_id: str, db: Path = DEFAULT_DB) -> list[dict[str, Any]]:
    initialize(db)
    with connect(db) as con:
        rows = con.execute("SELECT * FROM app_reviews WHERE job_id=? ORDER BY reviewed_at, rowid",
                           (job_id,)).fetchall()
    return [dict(x) for x in rows]


def latest_reviews(job_id: str, db: Path = DEFAULT_DB) -> dict[tuple[str, str], dict[str, Any]]:
    return {(r["target_type"], r["target_id"]): r for r in reviews(job_id, db)}


def _initiatives_for(batch: ResearchBatch) -> dict[str, Any]:
    return {i.initiative_id: i for i in batch.initiatives}


# Descriptive words are excluded only for reconciling variants of a named product,
# e.g. "Atlas Assistant" and "Atlas AI Virtual Assistant". Unknown names are not
# matched based on bank alone.
_PRODUCT_DESCRIPTORS = {"ai", "genai", "generative", "virtual", "assistant", "assistants",
                        "chatbot", "chat", "tool", "tools", "service", "services"}


def _bank_identity(name: str) -> str:
    """Normalize explicit legal *Company* suffix, never use loose substring matches.

    This intentionally narrow equivalence supports an issuer styled both
    'Wells Fargo' and 'Wells Fargo & Company'. Subsidiary brands and distinct
    banks must not match merely because their names share a prefix.
    """
    clean = re.sub(r"\s+", " ", str(name or "").strip()).casefold()
    clean = re.sub(r"(?:\s*&\s*company|\s+and\s+company)$", "", clean).strip()
    return entity_key(clean) if len(entity_key(clean)) >= 6 else ""


def _product_identity(initiative: Any) -> set[str]:
    names = [initiative.canonical_name, *initiative.aliases]
    keys = {entity_key(n) for n in names if len(entity_key(n)) >= 5}
    for name in names:
        tokens = re.findall(r"[a-z0-9]+", name.casefold())
        distinct = [t for t in tokens if t not in _PRODUCT_DESCRIPTORS]
        if distinct and len(''.join(distinct)) >= 5:
            keys.add(''.join(distinct))
    return keys


def _product_is_named(quote: str, initiative: Any) -> bool:
    """Require an explicit product reference in the evidence, not just the bank."""
    bank = initiative.bank_name or ''
    without_bank = re.sub(re.escape(bank), ' ', quote, flags=re.I) if bank else quote
    names = [initiative.canonical_name, *initiative.aliases]
    if any(re.search(r'(?<!\w)' + re.escape(n) + r'(?!\w)', without_bank, re.I)
           for n in names if len(entity_key(n)) >= 5):
        return True
    for n in names:
        tokens = [t for t in re.findall(r'[A-Za-z0-9]+', n)
                  if t.casefold() not in _PRODUCT_DESCRIPTORS]
        if tokens and len(''.join(tokens)) >= 5:
            stripped = ' '.join(tokens)
            if re.search(r'(?<!\w)' + re.escape(stripped) + r'(?!\w)', without_bank, re.I):
                return True
    return False


def _time_basis(ev: Any, doc: Any, batch: ResearchBatch) -> tuple[int | None, str, str]:
    """Explicit observation year can order an event, but is NOT a publish date."""
    if doc.publication_date:
        d = doc.publication_date
        return d.year, d.isoformat(), 'PUBLICATION_DATE'
    # For old jobs: original parsed source text survives in SQLite, even if an
    # earlier date parser failed to capture the article's numeric dateline.
    # This lookup does not change the persisted document metadata.
    top = next((s.text for s in batch.source_sections if s.document_id == doc.document_id), None)
    if top and doc.file_type.casefold() in {'pdf', 'txt'}:
        detected = source_publication_date(b'', '.' + doc.file_type.casefold(), top)
        if detected:
            return detected.year, detected.isoformat() + ' (source dateline)', 'SOURCE_DATELINE'
    for field in ('observation_period_end', 'event_date', 'observation_period_start'):
        d = getattr(ev, field, None)
        if d:
            return d.year, str(d.year) + ' (observed; publication date unconfirmed)', 'OBSERVATION_YEAR'
    # A statement such as 'interactions in 2025' supports only the event year,
    # not a fabricated exact day or an assumption that the report was published then.
    quote = ev.verbatim_quote
    explicit = re.search(r'\b(?:in|during|for|throughout|as of)\s+(20\d{2})\b', quote, re.I)
    if explicit:
        year = int(explicit.group(1))
        return year, f'{year} (observed; publication date unconfirmed)', 'QUOTE_YEAR'
    return None, 'Publication/observation date unconfirmed', 'UNKNOWN'


def historical_candidates(job_id: str, db: Path = DEFAULT_DB, limit: int = 100) -> list[dict[str, Any]]:
    """Source-grounded, preliminary comparisons, within one job or across jobs.

    Distinct documents, same non-generic bank, same named product, explicit
    time ordering, and suitable evidence types are required. An observation
    year gives only YEAR-level temporal ordering, never an inferred publish date.
    """
    current, audit, _ = result(job_id, db)
    blocked = {job_id: set(audit['blocked_ids'])}
    batches = [(job_id, current)]
    for other in list_jobs(db, 500):
        if other['job_id'] == job_id or other['status'] not in {'PRELIMINARY', 'BLOCKED'}:
            continue
        prior, prior_audit, _ = result(other['job_id'], db)
        blocked[other['job_id']] = set(prior_audit['blocked_ids'])
        batches.append((other['job_id'], prior))

    matched: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    # Compare across distinct documents within the current batch as well as
    # with stored batches. Never pair two snippets from the same source file.
    for other_job, other_batch in batches:
        if other_job == job_id:
            left, right = (job_id, current), (job_id, current)
        else:
            left, right = (job_id, current), (other_job, other_batch)
        left_id, left_batch = left
        right_id, right_batch = right
        identities_l = _initiatives_for(left_batch)
        identities_r = _initiatives_for(right_batch)
        docs_l = {d.document_id: d for d in left_batch.documents}
        docs_r = {d.document_id: d for d in right_batch.documents}
        for first in left_batch.evidence:
            i1 = identities_l.get(first.initiative_id)
            d1 = docs_l.get(first.document_id)
            if not i1 or not d1 or not i1.bank_name:
                continue
            if (first.evidence_id in blocked[left_id] or i1.initiative_id in blocked[left_id]
                    or d1.document_id in blocked[left_id] or left_batch.batch_id in blocked[left_id]):
                continue
            if entity_key(i1.bank_name) in {'unknown', 'unconfirmed', 'bank', 'company'}:
                continue
            for second in right_batch.evidence:
                i2 = identities_r.get(second.initiative_id)
                d2 = docs_r.get(second.document_id)
                if not i2 or not d2 or not i2.bank_name:
                    continue
                if (second.evidence_id in blocked[right_id] or i2.initiative_id in blocked[right_id]
                        or d2.document_id in blocked[right_id] or right_batch.batch_id in blocked[right_id]):
                    continue
                if d1.file_sha256 == d2.file_sha256 or first.evidence_id == second.evidence_id:
                    continue
                if not _bank_identity(i1.bank_name) or _bank_identity(i1.bank_name) != _bank_identity(i2.bank_name):
                    continue
                if not _product_identity(i1).intersection(_product_identity(i2)):
                    continue
                if not (_product_is_named(first.verbatim_quote, i1) and
                        _product_is_named(second.verbatim_quote, i2)):
                    continue
                year1, label1, basis1 = _time_basis(first, d1, left_batch)
                year2, label2, basis2 = _time_basis(second, d2, right_batch)
                if year1 is None or year2 is None:
                    continue
                chronology = (year1 > year2) - (year1 < year2)
                if chronology == 0:
                    # Within-year ordering only when both disclosures have explicit
                    # date-level precision; a 2025 observation cannot be ordered
                    # relative to an unknown 2025 release date.
                    date_level = {'PUBLICATION_DATE', 'SOURCE_DATELINE'}
                    if basis1 not in date_level or basis2 not in date_level:
                        continue
                    chronology = (label1[:10] > label2[:10]) - (label1[:10] < label2[:10])
                    if chronology == 0:
                        continue
                if chronology < 0:
                    earlier, later = first, second
                    earlier_job, later_job = left_id, right_id
                    earlier_label, later_label = label1, label2
                    earlier_basis, later_basis = basis1, basis2
                    earlier_date = d1.publication_date
                    later_date = d2.publication_date
                else:
                    earlier, later = second, first
                    earlier_job, later_job = right_id, left_id
                    earlier_label, later_label = label2, label1
                    earlier_basis, later_basis = basis2, basis1
                    earlier_date = d2.publication_date
                    later_date = d1.publication_date
                # Same-year data require verified full dates and strict ordering;
                # years here differ, so the chronology is unambiguous.
                first_kinds = {'COMMITMENT', 'DEPLOYMENT'}
                later_kinds = {'DEPLOYMENT', 'CAPABILITY', 'ADOPTION',
                               'OPERATIONAL_OUTCOME', 'FINANCIAL_OUTCOME'}
                if earlier.evidence_type.value not in first_kinds or later.evidence_type.value not in later_kinds:
                    continue
                earlier_init = (i1 if earlier is first else i2)
                earlier_doc = (d1 if earlier is first else d2)
                later_doc = (d2 if earlier is first else d1)
                # A product's generic usage DOES NOT prove individual promises
                # about language, call transfers or other product capabilities.
                match = evaluate_relation(
                    earlier.evidence_type.value, earlier.verbatim_quote,
                    later.evidence_type.value, later.verbatim_quote,
                    earlier_init.canonical_name, later_metric=later.metric_value,
                )
                if match is None:
                    continue
                # Repeated imports/analysis runs must not create duplicated options.
                # Preserve distinct substantive quotes, but collapse byte-identical
                # source claims across jobs by immutable document SHA and quote.
                semantic_key = (
                    earlier_doc.file_sha256, hashlib.sha256(earlier.verbatim_quote.encode()).hexdigest(),
                    later_doc.file_sha256, hashlib.sha256(later.verbatim_quote.encode()).hexdigest(),
                    match.category,
                )
                if semantic_key in seen:
                    continue
                seen.add(semantic_key)
                key = (earlier_job, earlier.evidence_id, later_job, later.evidence_id)
                candidate_id = 'cross_' + hashlib.sha256('\x00'.join(key).encode()).hexdigest()[:24]
                same_job = earlier_job == later_job
                temporal_uncertain = earlier_basis not in {'PUBLICATION_DATE','SOURCE_DATELINE'} or later_basis not in {'PUBLICATION_DATE','SOURCE_DATELINE'}
                display_label = short_comparison_label(
                    earlier_init.canonical_name, earlier.verbatim_quote,
                    later.verbatim_quote, match.category, later.metric_value)
                if match.category == 'FEATURE_SPECIFIC_FOLLOWUP':
                    # A named product can have several distinct features in the
                    # same year. Differentiate them using source-grounded labels.
                    feature, _origin = feature_title(earlier.verbatim_quote, earlier.display_summary)
                    display_label += '｜' + feature[:75]
                matched.append({
                    'candidate_id': candidate_id,
                    'relation_type': match.category,
                    'display_label': display_label,
                    'earlier_document': earlier_doc.filename,
                    'later_document': later_doc.filename,
                    'earlier_type': earlier.evidence_type.value,
                    'later_type': later.evidence_type.value,
                    'bank': i1.bank_name,
                    'initiative': i1.canonical_name,
                    'earlier_job': earlier_job, 'earlier_id': earlier.evidence_id,
                    'earlier_date': earlier_label, 'earlier_quote': earlier.verbatim_quote,
                    'later_job': later_job, 'later_id': later.evidence_id,
                    'later_date': later_label, 'later_quote': later.verbatim_quote,
                    'status': 'CANDIDATE_NEEDS_REVIEW',
                    'same_upload': same_job,
                    'temporal_basis': 'YEAR_LEVEL' if temporal_uncertain else 'DOCUMENT_DATE',
                    'basis': match.explanation + (' Temporal ordering uses an observed year, not the exact publication date.'
                                                  if temporal_uncertain else ' Sources have ordered document dates.'),
                    'limitation': ('Preliminary follow-up evidence, not proof of completion on the promised schedule, '
                                   'success, financial return or causality. Exact publication date unverified where noted.'),
                })
                if len(matched) >= limit:
                    return matched
    return matched


def latest_cross_link_reviews(db: Path = DEFAULT_DB) -> dict[str, dict[str, Any]]:
    """Last explicit human decision for each cross-batch candidate, regardless of review job."""
    initialize(db)
    with connect(db) as con:
        events = con.execute(
            "SELECT * FROM app_reviews WHERE target_type='CROSS_LINK' ORDER BY reviewed_at, rowid"
        ).fetchall()
    return {r["target_id"]: dict(r) for r in events}


def approved_dataset(db: Path = DEFAULT_DB) -> list[dict[str, Any]]:
    """Conservative: use ONLY independently marked CORRECT evidence + coding.

    Unknown and rejected records are not negatives. Cross-batch candidate links are
    never promoted to outcomes by this exporter.
    """
    rows: list[dict[str, Any]] = []
    seen_evidence: set[str] = set()
    for job in list_jobs(db, 10000):
        if job["status"] != "PRELIMINARY":
            continue
        batch, audit, _ = result(job["job_id"], db)
        if audit["blocked_ids"]:
            continue
        decisions = latest_reviews(job["job_id"], db)
        evidence = {e.evidence_id: e for e in batch.evidence}
        initiatives = _initiatives_for(batch)
        docs = {d.document_id: d for d in batch.documents}
        for c in batch.coding:
            ev = evidence[c.evidence_id]
            if ev.evidence_id in seen_evidence:
                continue
            if decisions.get(("EVIDENCE", ev.evidence_id), {}).get("decision") != "CORRECT":
                continue
            if decisions.get(("CODING", c.coding_id), {}).get("decision") != "CORRECT":
                continue
            if ev.evidence_id in audit["blocked_ids"] or c.coding_id in audit["blocked_ids"]:
                continue
            seen_evidence.add(ev.evidence_id)
            init = initiatives.get(ev.initiative_id)
            doc = docs.get(ev.document_id)
            rows.append({"job_id": job["job_id"], "commitment_id": ev.evidence_id,
                         "bank": init.bank_name if init else "Unknown",
                         "initiative": init.canonical_name if init else "Unknown",
                         "source_document": doc.filename if doc else "Unknown",
                         "commitment_date": str(ev.publication_date or ""),
                         "goal_specificity": c.specificity, "success_metric_stated": c.success_metric,
                         "timeframe": c.timeframe, "rollout": c.rollout.value,
                         "governance_mentioned": c.governance, "tracking_mentioned": c.tracking,
                         "outcome_status": "NOT_ASSESSED",  # Do not invent negative/positive labels.
                         "source_quote": ev.verbatim_quote})
    # Surface independently reviewed later disclosure signals without treating
    # deployment/adoption figures as proof of causal or financial success.
    by_commitment = {r["commitment_id"]: r for r in rows}
    all_jobs = list_jobs(db, 10000)
    human_links = latest_cross_link_reviews(db)
    for job in all_jobs:
        if job["status"] != "PRELIMINARY":
            continue
        for candidate in historical_candidates(job["job_id"], db, limit=10000):
            prior_decision = human_links.get(candidate["candidate_id"], {})
            if prior_decision.get("decision") != "CORRECT":
                continue
            record = by_commitment.get(candidate["earlier_id"])
            if not record:
                continue
            later_review = latest_reviews(candidate["later_job"], db)
            if later_review.get(("EVIDENCE", candidate["later_id"]), {}).get("decision") != "CORRECT":
                continue
            # An approved later observation can establish a reported public signal;
            # it does not establish actual value creation, a success rate, or causation.
            kind = candidate["later_type"]
            label = ("REPORTED_OUTCOME_SIGNAL" if kind in {
                "ADOPTION", "OPERATIONAL_OUTCOME", "FINANCIAL_OUTCOME"}
                else "DEPLOYMENT_FOLLOWUP")
            if record["outcome_status"] == "NOT_ASSESSED" or label == "REPORTED_OUTCOME_SIGNAL":
                record["outcome_status"] = label
    return rows


def dataset_csv(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    file = io.StringIO()
    writer = csv.DictWriter(file, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return file.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description="BUAN6399 durable AI analysis worker")
    parser.add_argument("command", choices=["work", "status", "repair"])
    parser.add_argument("--job")
    parser.add_argument("--repair-id")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    try:
        if args.command == "repair":
            if not args.repair_id:
                raise AppError("--repair-id required")
            info = process_repair(args.repair_id, db=args.db)
        elif args.command == "work":
            if not args.job:
                raise AppError("--job required")
            info = process_job(args.job, db=args.db)
        else:
            if not args.job:
                raise AppError("--job required")
            info = job_info(args.job, db=args.db)
        print(json.dumps(info, ensure_ascii=False, indent=2, default=str))
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
