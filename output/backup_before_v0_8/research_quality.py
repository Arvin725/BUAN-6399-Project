"""Independent, read-only recall screening for BankAI research batches.

This module does not manufacture evidence, assert negative findings, or use an
LLM. It searches *already parsed source text* for high-value initiative-related
statements that lack an overlapping extracted quotation. It provides a
reproducible checklist for targeted review, not a measured recall rate.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

# Sentence-level hints only. Never use these patterns to create an Evidence row.
_FUTURE = re.compile(
    r"\b(?:will|plans? to|intend(?:s)? to|set to|scheduled to|expects? to|aims? to)\b"
    r".{0,170}?\b(?:launch|roll[ -]?out|pilot|deploy|introduce|expand|provide|offer|build|use)\b",
    re.I,
)
_METRIC = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:million|billion|thousand|percent|%|"
    r"users|employees|customers|interactions|requests|transactions|hours|minutes)\b",
    re.I,
)
_LIVE = re.compile(r"\b(?:launched|deployed|rolled[ -]?out|now available|in use|handled|processed|implemented)\b", re.I)
_AI_ANCHOR = re.compile(
    r"\b(?:artificial intelligence|gen(?:erative)?\s+AI|AI[ -]powered|"
    r"AI[ -]driven|machine learning|virtual assistant|copilot|"
    r"conversational AI|agentic AI|large language models?|LLMs?|"
    r"AI\s+(?:tools?|platforms?|models?|agents?|applications?|systems?|solutions?|assistants?))\b",
    re.I,
)


def _plain(text: str) -> str:
    return " ".join(str(text or "").casefold().split())


def _sentences(source: str) -> list[str]:
    # A paragraph in PDFs can contain layout line-breaks. Normalize *within*
    # candidate detection only; never change stored authoritative source text.
    flat = " ".join(source.split())
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\u201c\d])", flat)
            if len(s.strip()) >= 35]


def _named_product(sentence: str, initiative: Any) -> bool:
    name = str(initiative.canonical_name or "").strip()
    bank = str(initiative.bank_name or "").strip()
    aliases = [name, *getattr(initiative, "aliases", [])]
    # Product names may be a suffix of the corporate name.  In particular,
    # 'Fargo' in 'Wells Fargo & Company' is NOT a mention of the AI assistant.
    # Remove the full corporate name AND its legal-suffix-free short form;
    # a later, separate 'Fargo' in the same sentence will still be visible.
    shortened = re.sub(
        r"\s*(?:&\s*(?:company|co\.?))\s*$", "", bank, flags=re.I
    ).strip()
    bank_forms = {x for x in (bank, shortened) if x}
    for alias in aliases:
        if not alias or len(alias) < 4:
            continue
        testing = sentence
        if bank and not re.search(re.escape(bank), alias, re.I):
            for form in sorted(bank_forms, key=len, reverse=True):
                testing = re.sub(r"(?<!\w)" + re.escape(form) + r"(?!\w)",
                                 " ", testing, flags=re.I)
        if re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", testing, re.I):
            return True
    return False


def _covered(sentence: str, evidence: list[Any]) -> bool:
    statement = _plain(sentence)
    for ev in evidence:
        quote = _plain(ev.verbatim_quote)
        # A quote must cover substantial text, not just the name "Fargo".
        if len(quote) >= 32 and (quote in statement or statement in quote):
            return True
        # If PDF whitespace or line wraps split an otherwise overlapping quote,
        # require both meaningful text overlap and the same numeric anchor.
        if len(quote) >= 50:
            terms = [t for t in re.findall(r"[a-z0-9]{5,}", quote) if t not in
                     {"their", "about", "which", "these", "there", "would", "could", "years", "through"}]
            if len(terms) >= 8 and sum(t in statement for t in set(terms)) >= 0.8 * len(set(terms)):
                numbers = set(re.findall(r"\d[\d,]*(?:\.\d+)?", statement))
                if not numbers or numbers.intersection(re.findall(r"\d[\d,]*(?:\.\d+)?", quote)):
                    return True
    return False


def screen_extraction_gaps(batch: Any, *, limit: int = 24, per_document: int = 8) -> dict[str, Any]:
    """Return potential missed source passages, not validated omissions.

    No known initiative is required: an explicit AI cue with a future action or
    strong quantified outcome can be flagged without inventing an identity.
    Candidate counts are deliberately capped and must never be reported as an
    estimate of extraction recall or the total number of missing findings.
    """
    evidence_by_section: dict[str, list[Any]] = defaultdict(list)
    for ev in batch.evidence:
        evidence_by_section[ev.section_id].append(ev)
    initiatives = list(batch.initiatives)
    documents = {d.document_id: d for d in batch.documents}
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for section in batch.source_sections:
        for sent in _sentences(section.text):
            kind = ("QUANTIFIED_OUTCOME_CUE" if _METRIC.search(sent) else
                    "FUTURE_COMMITMENT_CUE" if _FUTURE.search(sent) else
                    "DEPLOYMENT_CUE" if _LIVE.search(sent) else None)
            if not kind:
                continue
            named = [i for i in initiatives if _named_product(sent, i)]
            # Only use an explicit AI cue if no known product name anchors the
            # sentence. This helps identify completely omitted AI initiatives.
            if not named and not _AI_ANCHOR.search(sent):
                continue
            if _covered(sent, evidence_by_section.get(section.section_id, [])):
                continue
            for identity in named or [None]:
                name = identity.canonical_name if identity is not None else None
                key = (section.document_id, str(name), _plain(sent)[:110])
                if key in seen:
                    continue
                seen.add(key)
                candidates.append({
                    "document": documents[section.document_id].filename,
                    "document_id": section.document_id,
                    "section_id": section.section_id,
                    "source_locator": section.source_locator,
                    "initiative": name,
                    "signal": kind,
                    "excerpt": sent[:420] + ("…" if len(sent) > 420 else ""),
                    # Higher priority for product-specific quantitative evidence.
                    "_priority": (0 if name and kind == "QUANTIFIED_OUTCOME_CUE" else
                                  1 if name else 2 if kind == "QUANTIFIED_OUTCOME_CUE" else 3),
                })
    candidates.sort(key=lambda c: (c["_priority"], c["document"], c["source_locator"]))
    selected: list[dict[str, Any]] = []
    counts: dict[str, int] = defaultdict(int)
    for item in candidates:
        if len(selected) >= limit:
            break
        if counts[item["document_id"]] >= per_document:
            continue
        counts[item["document_id"]] += 1
        selected.append({k: v for k, v in item.items() if k != "_priority"})
    return {
        "status": "UNVERIFIED_RECALL_SCREEN",
        "scanned_source_sections": len(batch.source_sections),
        "potential_gaps": selected,
        "shown": len(selected),
        "capped": len(candidates) > len(selected),
        "interpretation": ("These are source passages worth checking against model extraction. "
                           "They are NOT verified omissions, confirmed AI outcomes, "
                           "or a measure of recall."),
    }
