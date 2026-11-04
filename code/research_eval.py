#!/usr/bin/env python3
"""Source-anchored, read-only evaluation of BankAI ResearchBatch snapshots.

Source-checked pilot cases are NOT gold-standard precision/recall denominators.
Never silently turn an incomplete annotation sheet into a published performance claim.
No API calls, no SQLite writes, no model retraining.

Examples (run from project root):
  uv run python code/research_eval.py validate --cases data/annotations/research_eval_seed_v0_1.json --source-root data
  uv run python code/research_eval.py evaluate --cases data/annotations/research_eval_seed_v0_1.json --db output/research.sqlite3 --out output/quality_evaluation.json
  uv run python code/research_eval.py evaluate --cases data/annotations/research_eval_seed_v0_1.json --batch output/cashpro_milestone_b_v0_5_rechecked.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from difflib import SequenceMatcher
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from research_schema import ResearchBatch, EvidenceType, audit_batch

# The selection labels are deliberately strict; do not infer ground truth from AI output.
VALID_STATUS = {"DRAFT", "SOURCE_CHECKED_PILOT", "ADJUDICATED"}
VALID_DECISIONS = {"REQUIRED", "FORBIDDEN_ATTRIBUTION"}


def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def _document_digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _check_cases(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not isinstance(raw.get("cases"), list):
        raise ValueError("Evaluation data must be an object containing cases[]")
    if not raw.get("protocol_version"):
        raise ValueError("protocol_version is required")
    if not isinstance(raw.get("documents"), list) or not raw["documents"]:
        raise ValueError("documents[] is required")
    indexed = {}
    for doc in raw["documents"]:
        if not isinstance(doc, dict) or not re.fullmatch(r"[a-f0-9]{64}", str(doc.get("sha256", ""))):
            raise ValueError("Each reference document requires a valid SHA256 hash")
        if not isinstance(doc.get("relative_path"), str) or not doc["relative_path"].strip():
            raise ValueError("Each reference document requires relative_path")
        indexed[doc["sha256"]] = doc
    if len(indexed) != len(raw["documents"]):
        raise ValueError("Duplicate document SHA256 in evaluation catalog")
    ids = set()
    for c in raw["cases"]:
        if not isinstance(c, dict):
            raise ValueError("Every case must be an object")
        case_id = c.get("case_id")
        if not case_id or case_id in ids:
            raise ValueError("Case ID is missing or duplicated")
        ids.add(case_id)
        if c.get("document_sha256") not in indexed:
            raise ValueError(f"{case_id}: unknown source document SHA256")
        if not isinstance(c.get("page"), int) or c["page"] < 1:
            raise ValueError(f"{case_id}: invalid page")
        if len(str(c.get("quote_anchor", "")).strip()) < 25:
            raise ValueError(f"{case_id}: quote_anchor must be >=25 characters")
        if c.get("decision") not in VALID_DECISIONS:
            raise ValueError(f"{case_id}: invalid decision")
        if c.get("annotation_status") not in VALID_STATUS:
            raise ValueError(f"{case_id}: invalid annotation status")
        if not c.get("rationale"):
            raise ValueError(f"{case_id}: missing rationale")
        if c["annotation_status"] == "ADJUDICATED":
            reviewers = c.get("independent_reviewers")
            if (not isinstance(reviewers, list) or len(set(reviewers)) < 2 or
                    not all(str(r).strip() for r in reviewers) or not c.get("adjudicator")):
                raise ValueError(f"{case_id}: independent second review and adjudicator required")
        if c["decision"] == "REQUIRED":
            types = c.get("accepted_types")
            if not isinstance(types, list) or not types or any(t not in EvidenceType._value2member_map_ for t in types):
                raise ValueError(f"{case_id}: accepted_types must be EvidenceType names")
            if not c.get("initiative"):
                raise ValueError(f"{case_id}: initiative is required")
        if c["decision"] == "FORBIDDEN_ATTRIBUTION" and not c.get("forbidden_initiative"):
            raise ValueError(f"{case_id}: forbidden_initiative is required")
    if raw.get("exhaustive_annotation"):
        if any(d.get("coverage") != "FULL_IN_SCOPE" for d in raw["documents"]):
            raise ValueError("Exhaustive annotation requires FULL_IN_SCOPE coverage for every document")
        if any(c["annotation_status"] != "ADJUDICATED" for c in raw["cases"]):
            raise ValueError("Exhaustive annotation requires adjudicated cases")
    return raw


def read_cases(path: str | Path) -> dict[str, Any]:
    return _check_cases(json.loads(Path(path).read_text(encoding="utf-8")))


def verify_source_anchors(catalog: dict[str, Any], source_root: Path) -> dict[str, Any]:
    """Independently confirm each reference excerpt exists on claimed PDF page or HTML text.

    No OCR and no silent fallback when page extraction fails. HTML references have page=1.
    """
    from pathlib import PurePosixPath
    import fitz
    from bs4 import BeautifulSoup
    doc_contents = {}
    failures = []
    root = source_root.resolve()
    for d in catalog["documents"]:
        path = (root / PurePosixPath(d["relative_path"])).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            failures.append({"source": d["relative_path"], "reason": "missing or outside root"})
            continue
        content = path.read_bytes()
        if _document_digest(content) != d["sha256"]:
            failures.append({"source": d["relative_path"], "reason": "SHA256 mismatch"})
            continue
        if path.suffix.lower() == ".pdf":
            with fitz.open(stream=content, filetype="pdf") as pdf:
                doc_contents[d["sha256"]] = [norm(page.get_text()) for page in pdf]
        else:
            from research_pipeline import prepare
            prep = prepare([(path.name, content)])
            doc_contents[d["sha256"]] = [norm(" ".join(s.text for s in prep.sections))]
    for case in catalog["cases"]:
        pages = doc_contents.get(case["document_sha256"])
        if not pages:
            continue
        p = case["page"]
        if p > len(pages) or norm(case["quote_anchor"]) not in pages[p-1]:
            failures.append({"case_id": case["case_id"], "reason": "anchor not on declared page"})
    return {"checked_cases": len(catalog["cases"]), "source_documents_present": len(doc_contents),
            "failures": failures, "passed": not failures}


def _models_from_batch(batch: ResearchBatch) -> list[dict[str, Any]]:
    docs = {d.document_id: d for d in batch.documents}
    initiatives = {i.initiative_id: i for i in batch.initiatives}
    sections = {s.section_id: s for s in batch.source_sections}
    blocked = set(audit_batch(batch).blocked_ids)
    records = []
    for ev in batch.evidence:
        doc = docs[ev.document_id]
        init = initiatives.get(ev.initiative_id)
        section = sections[ev.section_id]
        records.append({
            "document_sha256": doc.file_sha256,
            "quote": ev.verbatim_quote,
            "evidence_type": ev.evidence_type.value,
            "initiative": init.canonical_name if init else None,
            "aliases": init.aliases if init else [],
            "metric_value": ev.metric_value,
            "metric_unit": ev.metric_unit,
            "source_text": section.text,
            "evidence_id": ev.evidence_id,
            "blocked": ev.evidence_id in blocked,
        })
    return records


def _matched_source(quote_anchor: str, quote: str) -> str | None:
    """Exact match or clearly marked partial/variant overlap from older HTML parsers.

    Never treat a fuzzy hit as exact citation support. Require shared numeric
    anchors AND six ordered consecutive tokens to avoid topic-only matches.
    """
    if norm(quote_anchor) in norm(quote):
        return "EXACT_ANCHOR"
    tokenize = lambda s: re.findall(r"[a-z]+|\d+(?:[.,]\d+)*%?", norm(s))
    want, got = tokenize(quote_anchor), tokenize(quote)
    if len(want) < 8 or len(got) < 8:
        return None
    numbers = lambda words: {w for w in words if re.search(r"\d", w)}
    if not numbers(want).issubset(numbers(got)):
        return None
    blocks = SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks()
    overlap = sum(b.size for b in blocks)
    if max(b.size for b in blocks) < 6 or overlap < 0.6 * min(len(want),len(got)):
        return None
    return "SOURCE_VARIANT_OR_PARTIAL_QUOTE"


def _metric_token_present(token: str | None, row: dict[str, Any]) -> bool:
    if not token:
        return True
    actual = " ".join((row.get("metric_value") or "", row.get("metric_unit") or ""))
    expected = norm(token)
    if re.fullmatch(r"\d+(?:\.\d+)?", expected):
        return bool(re.search(r"(?<![\d.])" + re.escape(expected) + r"(?![\d.])",actual))
    return expected in norm(actual)


def _named(model: dict[str, Any], target: str) -> bool:
    return norm(target) in {norm(model["initiative"]), *(norm(a) for a in model["aliases"])}


def evaluate(catalog: dict[str, Any], batches: list[ResearchBatch]) -> dict[str, Any]:
    """Evaluate selected source-anchored cases, NOT population recall or precision.

    Each case is counted at most once even if multiple model rows match the anchor.
    No scoring against an absent document: it is NOT_ATTEMPTED, not a model miss.
    """
    raw_records = [record for b in batches for record in _models_from_batch(b)]
    distinct = {}
    for r in raw_records:
        key = (r["document_sha256"], norm(r["quote"]), norm(r["initiative"] or ""),r["evidence_type"])
        distinct.setdefault(key,r)
    records = list(distinct.values())
    available_documents = {d.file_sha256 for b in batches for d in b.documents}
    results = []
    for case in catalog["cases"]:
        case_id = case["case_id"]
        status = case["annotation_status"]
        if case["document_sha256"] not in available_documents:
            results.append({"case_id": case_id, "result": "NOT_ATTEMPTED", "annotation_status": status})
            continue
        matches = [(r, _matched_source(case["quote_anchor"],r["quote"]))
                   for r in records if r["document_sha256"] == case["document_sha256"]]
        matches = [(r, match) for r, match in matches if match]
        exact_matches = [r for r,match in matches if match == "EXACT_ANCHOR"]
        any_matches = [r for r,_ in matches]
        if case["decision"] == "FORBIDDEN_ATTRIBUTION":
            wrong = [m for m in any_matches if _named(m,case["forbidden_initiative"])]
            verdict = "FORBIDDEN_ATTRIBUTION" if wrong else "NO_FORBIDDEN_ATTRIBUTION_FOUND"
            results.append({"case_id":case_id,"result":verdict,"annotation_status":status,
                            "candidate_ids": [m["evidence_id"] for m in wrong[:5]]})
            continue
        if not matches:
            verdict = "ANCHOR_NOT_EXTRACTED"
            kept = []
        else:
            typed = [m for m in any_matches if m["evidence_type"] in case["accepted_types"]]
            named = [m for m in typed if _named(m,case["initiative"])]
            supported = [m for m in named if not m["blocked"] and norm(m["quote"]) in norm(m["source_text"])]
            met = [m for m in supported if _metric_token_present(case.get("required_metric_token"),m)]
            if met:
                matched_exact = any(m in exact_matches for m in met)
                verdict, kept = ("MATCHED" if matched_exact else "MATCHED_SOURCE_VARIANT"), met
            elif supported: verdict,kept = "METRIC_NOT_STRUCTURED",supported
            elif named: verdict,kept = "SOURCE_OR_AUDIT_BLOCKED",named
            elif typed: verdict,kept = "WRONG_OR_MISSING_INITIATIVE",typed
            else: verdict,kept = "WRONG_EVIDENCE_TYPE",any_matches
        results.append({"case_id":case_id,"result":verdict,"annotation_status":status,
                        "candidate_ids":[m["evidence_id"] for m in kept[:5]]})
    counts = Counter(r["result"] for r in results)
    positive = [r for r in results if r["result"] != "NOT_ATTEMPTED" and
                next(c for c in catalog["cases"] if c["case_id"]==r["case_id"])["decision"] == "REQUIRED"]
    excluded = [r for r in results if r["result"] != "NOT_ATTEMPTED" and
                next(c for c in catalog["cases"] if c["case_id"]==r["case_id"])["decision"] == "FORBIDDEN_ATTRIBUTION"]
    return {
        "evaluation_protocol":catalog["protocol_version"],
        "reference_status":"SOURCE_CHECKED_PILOT_NOT_GOLD" if any(c["annotation_status"] != "ADJUDICATED" for c in catalog["cases"]) else "ADJUDICATED_SELECTED_CASES_NOT_EXHAUSTIVE",
        "batches":len(batches), "unique_model_records":len(records),
        "case_results":results,"result_counts":dict(sorted(counts.items())),
        "targeted_case_hit_rate":round(sum(x["result"] in {"MATCHED","MATCHED_SOURCE_VARIANT"} for x in positive)/len(positive),4) if positive else None,
        "exact_anchor_hit_rate":round(sum(x["result"] == "MATCHED" for x in positive)/len(positive),4) if positive else None,
        "targeted_required_cases":len(positive),
        "forbidden_attribution_cases_checked":len(excluded),
        "forbidden_attribution_violations":sum(x["result"] == "FORBIDDEN_ATTRIBUTION" for x in excluded),
        "precision":None,"recall":None,"f1":None,
        "warning":"Selected source-checked cases are NOT an independently adjudicated exhaustive gold dataset. Source-variant hits are partial matches requiring human interpretation. Hit rates are NOT recall; Precision/Recall/F1 must not be claimed.",
    }


def compare_evaluations(reference: dict[str, Any], baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """A case-by-case regression gate; not a substitute for a statistical benchmark."""
    old={r["case_id"]:r["result"] for r in baseline["case_results"]}
    new={r["case_id"]:r["result"] for r in candidate["case_results"]}
    score={"MATCHED":2,"MATCHED_SOURCE_VARIANT":1,"METRIC_NOT_STRUCTURED":0,
           "WRONG_EVIDENCE_TYPE":0,"WRONG_OR_MISSING_INITIATIVE":0,
           "SOURCE_OR_AUDIT_BLOCKED":0,"ANCHOR_NOT_EXTRACTED":0,
           "NO_FORBIDDEN_ATTRIBUTION_FOUND":2,"FORBIDDEN_ATTRIBUTION":0}
    deltas=[]
    for case in reference["cases"]:
        cid=case["case_id"]
        a,b=old.get(cid,"NOT_ATTEMPTED"),new.get(cid,"NOT_ATTEMPTED")
        if a not in score or b not in score:
            change="NOT_COMPARABLE"
        else:
            change="IMPROVED" if score[b]>score[a] else "REGRESSED" if score[b]<score[a] else "UNCHANGED"
        deltas.append({"case_id":cid,"baseline":a,"candidate":b,"change":change})
    return {"comparison":"SELECTED_CASE_REGRESSION_ONLY", "case_changes":deltas,
            "change_counts":dict(sorted(Counter(r["change"] for r in deltas).items())),
            "warning":"Selected-case comparison cannot establish overall model quality. A source variant vs exact anchor is a citation-alignment difference, not necessarily a semantic accuracy improvement."}


def load_batches_from_db(db_path: Path, job_ids: list[str] | None = None) -> list[ResearchBatch]:
    """Latest SQLite snapshots only, including revisions; database is opened read-only."""
    if not db_path.is_file():
        raise ValueError(f"SQLite file not found: {db_path}")
    db = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "app_batches" not in tables:
            return []
        if job_ids:
            rows = db.execute("SELECT job_id,batch_json FROM app_batches WHERE job_id IN (" +
                              ",".join("?" for _ in job_ids) + ")",tuple(job_ids)).fetchall()
        else:
            rows = db.execute("SELECT job_id,batch_json FROM app_batches").fetchall()
        has_rev = "app_batch_revisions" in tables
        batches = []
        for row in rows:
            content = row["batch_json"]
            if has_rev:
                revision = db.execute("SELECT batch_json FROM app_batch_revisions WHERE job_id=? "
                                      "ORDER BY revision DESC LIMIT 1",(row["job_id"],)).fetchone()
                if revision:content = revision["batch_json"]
            batches.append(ResearchBatch.model_validate_json(content))
        if job_ids and len(rows) < len(set(job_ids)):
            raise ValueError("One or more requested jobs have no completed research batch")
        return batches
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    p=argparse.ArgumentParser(description="Read-only source-anchored BankAI evaluation")
    p.add_argument("action", choices=("validate","evaluate","compare"))
    p.add_argument("--cases",required=True,type=Path)
    p.add_argument("--source-root",type=Path,default=Path("data"))
    p.add_argument("--batch",action="append",type=Path,default=[])
    p.add_argument("--baseline-batch",type=Path)
    p.add_argument("--candidate-batch",type=Path)
    p.add_argument("--db",type=Path)
    p.add_argument("--job-id",action="append",default=[])
    p.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    catalog=read_cases(args.cases)
    if args.action == "validate":
        answer=verify_source_anchors(catalog,args.source_root)
        print(json.dumps(answer,ensure_ascii=False,indent=2))
        return 0 if answer["passed"] else 2
    if args.action == "compare":
        if not args.baseline_batch or not args.candidate_batch:
            raise ValueError("compare requires --baseline-batch and --candidate-batch")
        load = lambda f: ResearchBatch.model_validate_json(f.read_text(encoding="utf-8"))
        report = compare_evaluations(catalog,evaluate(catalog,[load(args.baseline_batch)]),
                                    evaluate(catalog,[load(args.candidate_batch)]))
        payload=json.dumps(report,ensure_ascii=False,indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True,exist_ok=True)
            tmp=args.out.with_suffix(args.out.suffix+".tmp")
            tmp.write_text(payload+"\n",encoding="utf-8")
            tmp.replace(args.out)
        print(payload)
        return 0
    batches = [ResearchBatch.model_validate_json(f.read_text(encoding="utf-8")) for f in args.batch]
    if args.db: batches.extend(load_batches_from_db(args.db,args.job_id or None))
    if not batches:
        raise ValueError("No completed research batches available for evaluation")
    report=evaluate(catalog,batches)
    payload=json.dumps(report,ensure_ascii=False,indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        # Snapshot only: never change source SQLite, model outputs, or reference cases.
        tmp=args.out.with_suffix(args.out.suffix+".tmp")
        tmp.write_text(payload+"\n",encoding="utf-8")
        tmp.replace(args.out)
    print(payload)
    return 0

if __name__=='__main__':
    raise SystemExit(main())
