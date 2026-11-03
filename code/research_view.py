#!/usr/bin/env python3
"""Read-only research presentation and append-only local review utilities.

Works with Milestone A ResearchBatch objects. Importing this module never
calls OpenAI, modifies source JSON, or migrates SQLite.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research_schema import ResearchBatch, ReviewChoice, ReviewDecision, audit_batch


def read_result(path: Path) -> tuple[ResearchBatch, dict[str, Any], dict[str, Any]]:
    """Validate JSON and recompute audit; don't trust a stored 'OK' label."""
    path = Path(path)
    batch = ResearchBatch.model_validate_json(path.read_text(encoding="utf-8"))
    current = audit_batch(batch).model_dump(mode="json")
    diag_path = path.with_name(path.stem + ".audit.json")
    saved: dict[str, Any] = {}
    if diag_path.is_file():
        loaded = json.loads(diag_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Invalid audit JSON: {diag_path.name}")
        saved = loaded
        # A stale companion file must never be silently presented as this batch.
        audit_data = loaded.get("audit", {})
        if audit_data and audit_data.get("batch_id") != batch.batch_id:
            raise ValueError(f"Audit belongs to a different batch: {diag_path.name}")
    return batch, current, saved


def build_lookup(batch: ResearchBatch) -> dict[str, dict[str, Any]]:
    return {
        "initiatives": {i.initiative_id: i for i in batch.initiatives},
        "documents": {d.document_id: d for d in batch.documents},
        "sections": {s.section_id: s for s in batch.source_sections},
        "evidence": {e.evidence_id: e for e in batch.evidence},
        "coding": {c.evidence_id: c for c in batch.coding},
    }


def evidence_rows(batch: ResearchBatch) -> list[dict[str, Any]]:
    lookup = build_lookup(batch)
    rows = []
    for ev in batch.evidence:
        doc = lookup["documents"].get(ev.document_id)
        initiative = lookup["initiatives"].get(ev.initiative_id)
        rows.append({
            "evidence_id": ev.evidence_id,
            "date": str(ev.publication_date or (doc.publication_date if doc else None) or "Unknown"),
            "bank": (initiative.bank_name if initiative else None) or "Unknown",
            "initiative": initiative.canonical_name if initiative else "Unassigned",
            "initiative_id": ev.initiative_id,
            "type": ev.evidence_type.value,
            "metric": ev.metric_name or "",
            "value": ev.metric_value or "",
            "period": ev.metric_period or "",
            "attribution": ev.product_attribution_status.value,
            "source": doc.filename if doc else "Unknown",
            "quote": ev.verbatim_quote,
        })
    return sorted(rows, key=lambda row: (row["date"], row["initiative"], row["evidence_id"]))


def findings_for(audit: dict[str, Any], target_id: str) -> list[dict[str, Any]]:
    return [f for f in audit.get("findings", []) if f.get("target_id") == target_id]


def target_is_valid(batch: ResearchBatch, target_type: str, target_id: str) -> bool:
    fields = {
        "EVIDENCE": (batch.evidence, "evidence_id"),
        "CODING": (batch.coding, "coding_id"),
        "LINK": (batch.links, "link_id"),
    }
    if target_type not in fields:
        return False
    records, field = fields[target_type]
    return any(getattr(item, field) == target_id for item in records)


def load_reviews(path: Path, *, batch_id: str | None = None) -> list[ReviewDecision]:
    path = Path(path)
    if not path.exists():
        return []
    results = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            review = ReviewDecision.model_validate_json(line)
        except (ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid review log at line {line_no}: {exc}") from exc
        if batch_id is None or review.model_snapshot == batch_id:
            results.append(review)
    return results


def write_review(path: Path, batch: ResearchBatch, *, target_type: str, target_id: str,
                 decision: str, reviewer_id: str, rationale: str = "") -> ReviewDecision:
    """Record a self-reported human decision without modifying the AI result.

    Caller must explicitly submit via the review UI. A 'CORRECT' decision is
    not automatically an independently adjudicated gold label.
    """
    if not target_is_valid(batch, target_type, target_id):
        raise ValueError("Review target does not exist in this batch")
    if not reviewer_id or not reviewer_id.strip():
        raise ValueError("Reviewer identifier is required")
    normalized_decision = ReviewChoice(decision)
    if normalized_decision == ReviewChoice.INCORRECT and not rationale.strip():
        raise ValueError("Incorrect decisions require a reason")
    prior = load_reviews(path)
    last = next((r for r in reversed(prior)
                 if r.model_snapshot == batch.batch_id and r.target_type == target_type
                 and r.target_id == target_id), None)
    review = ReviewDecision(
        decision_id="rev_" + uuid.uuid4().hex,
        target_type=target_type,
        target_id=target_id,
        decision=normalized_decision,
        reviewer_id=reviewer_id.strip(),
        reviewed_at=datetime.now(timezone.utc),
        rationale=rationale.strip() or None,
        model_snapshot=batch.batch_id,
        previous_version=last.decision_id if last else None,
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (review.model_dump_json() + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    fd = os.open(str(path), flags, 0o600)
    try:
        count = os.write(fd, payload)
        if count != len(payload):
            raise OSError("Incomplete review write")
        os.fsync(fd)
    finally:
        os.close(fd)
    return review


def last_reviews(reviews: list[ReviewDecision]) -> dict[tuple[str, str], ReviewDecision]:
    latest: dict[tuple[str, str], ReviewDecision] = {}
    for review in reviews:
        latest[(review.target_type, review.target_id)] = review
    return latest


def result_summary(batch: ResearchBatch, audit: dict[str, Any]) -> dict[str, int]:
    return {
        "documents": len(batch.documents),
        "initiatives": len(batch.initiatives),
        "evidence": len(batch.evidence),
        "commitments": len(batch.coding),
        "links": len(batch.links),
        "review_items": len([e for e in batch.evidence if e.evidence_id in set(audit.get("review_ids", []))]),
        "blocked": len(audit.get("blocked_ids", [])),
    }
