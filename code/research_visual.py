#!/usr/bin/env python3
"""Plain-language, source-backed presentation helpers for research_app.py.

This module is read-only. No API, filesystem writes, or implicit KPI comparison.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any

from research_schema import ResearchBatch
from research_view import build_lookup, evidence_rows

TYPE_NAMES = {
    "COMMITMENT": ("未來承諾", "Future commitment"),
    "DEPLOYMENT": ("已部署", "Deployed"),
    "CAPABILITY": ("產品功能", "Product capability"),
    "ADOPTION": ("使用情況", "Adoption"),
    "OPERATIONAL_OUTCOME": ("營運成果", "Operational outcome"),
    "FINANCIAL_OUTCOME": ("財務成果", "Financial outcome"),
    "CONTEXT": ("背景資訊", "Context"),
    "AMBIGUOUS": ("分類待確認", "Unclear classification"),
}
TYPE_COLORS = {
    "COMMITMENT": "#b87938",
    "DEPLOYMENT": "#2a7c70",
    "CAPABILITY": "#5278a3",
    "ADOPTION": "#8460a4",
    "OPERATIONAL_OUTCOME": "#267f98",
    "FINANCIAL_OUTCOME": "#416eab",
    "CONTEXT": "#8e98a1",
    "AMBIGUOUS": "#a3a7ad",
}
ISSUE_NAMES = {
    "PRODUCT_SCOPE_UNVERIFIED": ("產品歸屬需確認", "Product attribution needs review"),
    "MULTIPLE_PRODUCTS_IN_QUOTE": ("引文涉及多個產品", "Multiple products in one quote"),
    "KPI_PERIOD_UNKNOWN": ("數據期間未說明", "Metric period not stated"),
    "KPI_PERIOD_NOT_LOCATED": ("數據期間找不到來源", "Metric period not sourced"),
    "METRIC_NOT_IN_QUOTE": ("數值無法在引文中核對", "Value not verified against quote"),
    "QUOTE_NOT_EXACT": ("原文引用需確認", "Quotation needs verification"),
}


def term(code: str, language: str = "zh") -> str:
    values = TYPE_NAMES.get(str(code), (str(code).replace("_", " ").title(), str(code).replace("_", " ").title()))
    return values[0 if language == "zh" else 1]


def issue_term(code: str, language: str = "zh") -> str:
    values = ISSUE_NAMES.get(str(code), ("其他需要核對的問題", "Other review needed"))
    return values[0 if language == "zh" else 1]


def summary(batch: ResearchBatch, audit: dict[str, Any]) -> dict[str, int]:
    evidence_ids = {e.evidence_id for e in batch.evidence}
    review_ids = set(audit.get("review_ids", [])) & evidence_ids
    blocked_ids = set(audit.get("blocked_ids", [])) & evidence_ids
    return {
        "documents": len(batch.documents),
        "initiatives": len(batch.initiatives),
        "evidence": len(batch.evidence),
        "commitments": sum(e.evidence_type.value == "COMMITMENT" for e in batch.evidence),
        "observations": sum(e.evidence_type.value in {"ADOPTION", "OPERATIONAL_OUTCOME", "FINANCIAL_OUTCOME"} for e in batch.evidence),
        "links": len(batch.links),
        "review_items": len(review_ids),
        "blocked": len(blocked_ids),
    }


def source_banks(batch: ResearchBatch) -> list[str]:
    return sorted({i.bank_name for i in batch.initiatives if i.bank_name})


def type_counts(batch: ResearchBatch) -> list[dict[str, Any]]:
    counts = Counter(e.evidence_type.value for e in batch.evidence)
    return [{"type": k, "count": counts[k]} for k in TYPE_NAMES if counts[k] > 0]


def initiative_counts(batch: ResearchBatch) -> list[dict[str, Any]]:
    lookup = build_lookup(batch)
    counts = Counter(e.initiative_id for e in batch.evidence)
    return sorted([
        {"initiative_id": i.initiative_id, "name": i.canonical_name,
         "bank": i.bank_name, "evidence": counts.get(i.initiative_id, 0)}
        for i in batch.initiatives
    ], key=lambda item: (-item["evidence"], item["name"]))


def chronological_events(batch: ResearchBatch, initiative: str | None = None) -> list[dict[str, Any]]:
    rows = evidence_rows(batch)
    events = []
    for row in rows:
        if initiative and row["initiative"] != initiative:
            continue
        try:
            when = date.fromisoformat(row["date"])
        except (ValueError, TypeError):
            when = None
        events.append({**row, "when": when})
    return sorted(events, key=lambda r: (r["when"] is None, r["when"] or date.max,
                                        r["initiative"], r["evidence_id"]))


def kpi_records(batch: ResearchBatch, initiative: str | None = None) -> list[dict[str, Any]]:
    rows = evidence_rows(batch)
    return [r for r in rows if r["value"] and (not initiative or r["initiative"] == initiative)]


def commitment_cards(batch: ResearchBatch, initiative: str | None = None) -> list[dict[str, Any]]:
    lookup = build_lookup(batch)
    linked_ids = {link.from_evidence_id for link in batch.links
                  if link.link_type.value == "COMMITMENT_TO_FOLLOWUP"}
    result = []
    for item in batch.coding:
        e = lookup["evidence"].get(item.evidence_id)
        if not e or e.evidence_type.value != "COMMITMENT":
            continue
        ini = lookup["initiatives"].get(e.initiative_id)
        name = ini.canonical_name if ini else "Unassigned"
        if initiative and initiative != name:
            continue
        result.append({"evidence_id": e.evidence_id, "initiative": name,
                       "date": str(e.publication_date or "Unknown"),
                       "quote": e.verbatim_quote,
                       "has_candidate_followup": e.evidence_id in linked_ids,
                       "specificity": item.specificity,
                       "timeframe": item.timeframe,
                       "outcome_signal": item.outcome_signal.value})
    return sorted(result, key=lambda r: (r["date"], r["initiative"], r["evidence_id"]))


def issues_for_evidence(audit: dict[str, Any], evidence_id: str, language: str = "zh") -> list[str]:
    codes = [f.get("code", "") for f in audit.get("findings", [])
             if f.get("target_type") == "EVIDENCE" and f.get("target_id") == evidence_id]
    return list(dict.fromkeys(issue_term(code, language) for code in codes))


def evidence_status(audit: dict[str, Any], evidence_id: str) -> str:
    if evidence_id in audit.get("blocked_ids", []):
        return "BLOCKED"
    if evidence_id in audit.get("review_ids", []):
        return "REVIEW"
    return "PRELIMINARY"


def safe_dataset_info(batch: ResearchBatch, filename: str) -> dict[str, Any]:
    # Only descriptors, never raw identifiers or sensitive local paths.
    days = sorted(str(d.publication_date) for d in batch.documents if d.publication_date)
    return {"filename": filename,
            "bank": " / ".join(source_banks(batch)) or "Unknown",
            "period": (days[0][:4] + "–" + days[-1][:4]) if days else "Unknown",
            "evidence": len(batch.evidence)}
