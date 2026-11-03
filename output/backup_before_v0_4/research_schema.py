#!/usr/bin/env python3
"""BUAN 6399 Milestone A: typed research records and deterministic evidence audit.

This module NEVER calls an LLM and NEVER trusts an LLM's self-declared validity.
It defines the contract future extraction stages must satisfy. Unverifiable records
remain preliminary and cannot be silently promoted to approved research data.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "2.0.0-a1"
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def sha256(text: str | bytes) -> str:
    return hashlib.sha256(text if isinstance(text, bytes) else text.encode("utf-8")).hexdigest()


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _brand_norm(value: str) -> str:
    # Product references may format trademarks with or without surrounding spaces.
    text = unicodedata.normalize("NFKC", value).casefold().replace("®", " ").replace("™", " ")
    return " ".join(text.split())


def has_phrase(haystack: str, needle: str) -> bool:
    # Whole-name matching avoids accidentally equating parent and child products.
    return bool(re.search(r"(?<!\w)" + re.escape(_brand_norm(needle)) + r"(?!\w)", _brand_norm(haystack)))


def paragraph_product_support(section_text: str, quote: str, own_names: list[str],
                              other_names: list[str]) -> bool:
    """A preceding explicit product mention in the *same paragraph* may support a quote.

    Does not use a title, the prior paragraph, the entire chunk, or a different product.
    Requires one unambiguous quote occurrence within that paragraph. Human review
    still applies to interpretation of the claim and the metric itself.
    """
    if not quote or not own_names:
        return False
    candidates = [paragraph for paragraph in section_text.splitlines() if quote in paragraph]
    if len(candidates) != 1 or candidates[0].count(quote) != 1:
        return False
    paragraph = candidates[0]
    before = paragraph[:paragraph.index(quote)]
    if not any(has_phrase(before, name) for name in own_names):
        return False
    # A later, separate product mention must not invalidate the earlier claim.
    # Conversely, any rival mention before or inside the claim remains ambiguous.
    scope = paragraph[:paragraph.index(quote) + len(quote)]
    if any(has_phrase(scope, name) for name in other_names):
        return False
    return True


def heading_product_support(section_text: str, quote: str, own_names: list[str],
                            other_names: list[str], max_lines: int = 4) -> bool:
    """Support a short fact beneath an explicit, nearby product heading.

    Requires a short standalone heading, beginning with that product's FULL name;
    refuses competing or mixed-product headings (unless another product is
    specifically introduced as the technology enabling the headline product).
    Never uses an entire document title or distant paragraph as attribution.
    """
    lines = section_text.splitlines()
    hits = [idx for idx, line in enumerate(lines) if quote in line]
    if len(hits) != 1 or lines[hits[0]].count(quote) != 1 or not own_names:
        return False
    target = hits[0]
    if target == 0:
        return False
    # Another initiative explicitly named in the quote itself is ambiguous.
    if any(has_phrase(quote, name) for name in other_names):
        return False

    def leading_name(line: str, names: list[str]) -> tuple[str, str] | None:
        clean = _brand_norm(line.strip())
        for name in sorted(names, key=len, reverse=True):
            key = _brand_norm(name)
            if clean.startswith(key) and (len(clean) == len(key) or clean[len(key)] in ' :-–—'):
                rest = clean[len(key):].strip()
                if not rest or rest.startswith((':', '—', '–', '-', 'enabled by ', 'powered by ')):
                    return name, rest
        return None

    best: int | None = None
    for idx in range(max(0, target - max_lines), target):
        line = lines[idx].strip()
        if not line or len(line) > 125 or len(line.split()) > 19 or line.endswith('.'):
            continue
        detected_own = leading_name(line, own_names)
        detected_other = leading_name(line, other_names)
        if detected_other:
            best = -1
            continue
        if detected_own:
            _, rest = detected_own
            has_competitor = any(has_phrase(line, name) for name in other_names)
            # "CashPro Chat enabled by Erica" describes Chat, not a shared KPI.
            relational = rest.startswith(('enabled by ', 'powered by '))
            best = idx if not has_competitor or relational else -1
        elif line.endswith(':'):
            # A new unrelated section heading breaks inherited attribution.
            best = -1
    if best is None or best < 0:
        return False
    # Never cross a competing product mention between heading and exact quote.
    prefix = '\n'.join(lines[best+1:target]) + '\n' + lines[target][:lines[target].index(quote)]
    return not any(has_phrase(prefix, name) for name in other_names)


def is_quantitative_metric(value: str) -> bool:
    """Qualitative 'higher satisfaction' is not a measured numerical KPI."""
    return bool(re.search(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|half|thirds|quarter)\b",
                          value, re.I))


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ParserStatus(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    OCR_REQUIRED = "OCR_REQUIRED"
    FAILED = "FAILED"


class IdentityStatus(str, Enum):
    IDENTIFIED = "IDENTIFIED"
    CANDIDATE = "CANDIDATE"
    UNKNOWN = "UNKNOWN"


class EvidenceType(str, Enum):
    COMMITMENT = "COMMITMENT"
    DEPLOYMENT = "DEPLOYMENT"
    CAPABILITY = "CAPABILITY"
    ADOPTION = "ADOPTION"
    OPERATIONAL_OUTCOME = "OPERATIONAL_OUTCOME"
    FINANCIAL_OUTCOME = "FINANCIAL_OUTCOME"
    CONTEXT = "CONTEXT"
    AMBIGUOUS = "AMBIGUOUS"


class EvidenceStatus(str, Enum):
    PRELIMINARY = "PRELIMINARY"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class SupportStatus(str, Enum):
    NOT_CHECKED = "NOT_CHECKED"
    EXACT = "EXACT"
    NORMALIZED_WHITESPACE = "NORMALIZED_WHITESPACE"
    NOT_FOUND = "NOT_FOUND"


class AttributionStatus(str, Enum):
    NOT_CHECKED = "NOT_CHECKED"
    SUPPORTED = "SUPPORTED"
    AMBIGUOUS = "AMBIGUOUS"
    CONTRADICTED = "CONTRADICTED"


class TemporalBasis(str, Enum):
    PUBLICATION_DATE = "PUBLICATION_DATE"
    EVENT_DATE = "EVENT_DATE"
    OBSERVATION_PERIOD = "OBSERVATION_PERIOD"
    UNKNOWN = "UNKNOWN"


class MetricDirection(str, Enum):
    INCREASE = "INCREASE"
    DECREASE = "DECREASE"
    STABLE = "STABLE"
    UNKNOWN = "UNKNOWN"


class Rollout(str, Enum):
    PILOT = "PILOT"
    PHASED = "PHASED"
    FULL = "FULL"
    UNCLEAR = "UNCLEAR"


class LinkType(str, Enum):
    COMMITMENT_TO_FOLLOWUP = "COMMITMENT_TO_FOLLOWUP"
    DEPLOYMENT_TO_LATER_OBSERVATION = "DEPLOYMENT_TO_LATER_OBSERVATION"
    SAME_INITIATIVE_UPDATE = "SAME_INITIATIVE_UPDATE"
    UNRELATED = "UNRELATED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class Comparable(str, Enum):
    COMPARABLE = "COMPARABLE"
    NOT_COMPARABLE = "NOT_COMPARABLE"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Chronology(str, Enum):
    AFTER = "AFTER"
    BEFORE = "BEFORE"
    SAME_OR_OVERLAP = "SAME_OR_OVERLAP"
    UNKNOWN = "UNKNOWN"


class OutcomeSignal(str, Enum):
    FOUND = "FOUND"
    SEARCHED_NO_PUBLIC_SIGNAL = "SEARCHED_NO_PUBLIC_SIGNAL"
    NOT_YET_EVALUABLE = "NOT_YET_EVALUABLE"
    SEARCH_INCOMPLETE = "SEARCH_INCOMPLETE"
    UNKNOWN = "UNKNOWN"


class ReviewChoice(str, Enum):
    CORRECT = "CORRECT"
    INCORRECT = "INCORRECT"
    UNCERTAIN = "UNCERTAIN"


class Document(StrictModel):
    document_id: str = Field(min_length=1)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    filename: str = Field(min_length=1)
    file_type: str = Field(min_length=2)
    source_url: str | None = None
    publication_date: date | None = None
    capture_date: date | None = None
    parser_status: ParserStatus
    coverage_pages: list[int] = Field(default_factory=list)
    content_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    pipeline_version: str = SCHEMA_VERSION

    @model_validator(mode="after")
    def ensure_pages(self):
        if any(p < 1 for p in self.coverage_pages) or len(set(self.coverage_pages)) != len(self.coverage_pages):
            raise ValueError("coverage_pages must contain distinct positive page numbers")
        return self


class Initiative(StrictModel):
    initiative_id: str = Field(min_length=1)
    bank_name: str | None = None
    canonical_name: str = Field(min_length=2)
    aliases: list[str] = Field(default_factory=list)
    parent_initiative_id: str | None = None
    name_evidence_ids: list[str] = Field(default_factory=list)
    identity_status: IdentityStatus = IdentityStatus.CANDIDATE

    @model_validator(mode="after")
    def ensure_parent(self):
        if self.parent_initiative_id == self.initiative_id:
            raise ValueError("initiative cannot be its own parent")
        return self


class SourceSection(StrictModel):
    section_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    source_locator: str = Field(min_length=1)
    text: str = Field(min_length=1)


class Evidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    initiative_id: str | None = None
    section_id: str = Field(min_length=1)
    source_locator: str = Field(min_length=1)
    verbatim_quote: str = Field(min_length=5)
    display_summary: str | None = Field(default=None, max_length=180)  # Optional AI paraphrase; source quote remains authoritative.
    quote_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    evidence_type: EvidenceType
    publication_date: date | None = None
    event_date: date | None = None
    observation_period_start: date | None = None
    observation_period_end: date | None = None
    temporal_basis: TemporalBasis = TemporalBasis.UNKNOWN
    metric_name: str | None = None
    metric_value: str | None = None
    metric_unit: str | None = None
    metric_qualifier: str | None = None
    metric_denominator: str | None = None
    metric_population: str | None = None
    metric_period: str | None = None
    metric_direction: MetricDirection = MetricDirection.UNKNOWN
    extraction_status: EvidenceStatus = EvidenceStatus.PRELIMINARY
    source_support_status: SupportStatus = SupportStatus.NOT_CHECKED
    product_attribution_status: AttributionStatus = AttributionStatus.NOT_CHECKED
    model: str | None = None
    prompt_version: str | None = None
    pipeline_version: str = SCHEMA_VERSION

    @model_validator(mode="after")
    def check_dates_and_quote_hash(self):
        if self.quote_hash is None:
            self.quote_hash = sha256(self.verbatim_quote)
        elif self.quote_hash != sha256(self.verbatim_quote):
            raise ValueError("quote_hash does not match verbatim_quote")
        if self.observation_period_start and self.observation_period_end:
            if self.observation_period_start > self.observation_period_end:
                raise ValueError("observation period start cannot exceed end")
        if self.metric_value is not None and not self.metric_name:
            raise ValueError("a metric value requires metric_name")
        return self


class CommitmentCoding(StrictModel):
    coding_id: str = Field(min_length=1)
    evidence_id: str = Field(min_length=1)
    specificity: int = Field(ge=0, le=2)
    success_metric: int = Field(ge=0, le=1)
    timeframe: int = Field(ge=0, le=2)
    rollout: Rollout
    governance: int = Field(ge=0, le=1)
    tracking: int = Field(ge=0, le=1)
    coding_rationale: str = Field(min_length=10)
    coding_evidence_ids: list[str] = Field(default_factory=list)
    outcome_signal: OutcomeSignal = OutcomeSignal.UNKNOWN
    coding_status: EvidenceStatus = EvidenceStatus.PRELIMINARY


class EvidenceLink(StrictModel):
    link_id: str = Field(min_length=1)
    from_evidence_id: str = Field(min_length=1)
    to_evidence_id: str = Field(min_length=1)
    link_type: LinkType
    chronology_status: Chronology = Chronology.UNKNOWN
    metric_comparability: Comparable = Comparable.UNKNOWN
    relationship_support: str = Field(min_length=5)
    limitations: str = Field(min_length=5)
    review_status: EvidenceStatus = EvidenceStatus.PRELIMINARY

    @model_validator(mode="after")
    def no_self_link(self):
        if self.from_evidence_id == self.to_evidence_id:
            raise ValueError("cannot link evidence to itself")
        return self


class ReviewDecision(StrictModel):
    decision_id: str = Field(min_length=1)
    target_type: str
    target_id: str = Field(min_length=1)
    decision: ReviewChoice
    reviewer_id: str = Field(min_length=1)
    reviewed_at: datetime
    corrected_field: str | None = None
    corrected_value: str | None = None
    rationale: str | None = None
    model_snapshot: str | None = None
    previous_version: str | None = None

    @model_validator(mode="after")
    def correction_required(self):
        if self.reviewed_at.tzinfo is None or self.reviewed_at.utcoffset() is None:
            raise ValueError("reviewed_at must include an explicit timezone")
        if self.target_type not in {"EVIDENCE", "CODING", "LINK"}:
            raise ValueError("invalid review target_type")
        if self.decision == ReviewChoice.INCORRECT and not (self.rationale or self.corrected_field):
            raise ValueError("INCORRECT requires rationale or corrected_field")
        return self


class ResearchBatch(StrictModel):
    batch_id: str = Field(min_length=1)
    documents: list[Document] = Field(default_factory=list)
    initiatives: list[Initiative] = Field(default_factory=list)
    source_sections: list[SourceSection] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    coding: list[CommitmentCoding] = Field(default_factory=list)
    links: list[EvidenceLink] = Field(default_factory=list)

    @model_validator(mode="after")
    def references_exist(self):
        categories = [
            (self.documents, "document_id"), (self.initiatives, "initiative_id"),
            (self.source_sections, "section_id"), (self.evidence, "evidence_id"),
            (self.coding, "coding_id"), (self.links, "link_id"),
        ]
        for items, key in categories:
            ids = [getattr(i, key) for i in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {key}")
        docs = {d.document_id for d in self.documents}
        initiatives = {i.initiative_id for i in self.initiatives}
        sections = {s.section_id: s for s in self.source_sections}
        evidence = {e.evidence_id: e for e in self.evidence}
        for i in self.initiatives:
            if i.parent_initiative_id and i.parent_initiative_id not in initiatives:
                raise ValueError(f"unknown parent initiative {i.parent_initiative_id}")
            for e_id in i.name_evidence_ids:
                if e_id not in evidence:
                    raise ValueError(f"unknown name evidence {e_id}")
        for s in self.source_sections:
            if s.document_id not in docs:
                raise ValueError(f"source section {s.section_id} refers to absent document")
        for e in self.evidence:
            if e.document_id not in docs or e.section_id not in sections:
                raise ValueError(f"evidence {e.evidence_id} has absent source")
            if sections[e.section_id].document_id != e.document_id:
                raise ValueError(f"evidence {e.evidence_id} section belongs to another document")
            if e.initiative_id and e.initiative_id not in initiatives:
                raise ValueError(f"evidence {e.evidence_id} refers to absent initiative")
        for c in self.coding:
            if c.evidence_id not in evidence or evidence[c.evidence_id].evidence_type != EvidenceType.COMMITMENT:
                raise ValueError(f"coding {c.coding_id} must reference a COMMITMENT")
            if any(k not in evidence for k in c.coding_evidence_ids):
                raise ValueError(f"coding {c.coding_id} contains absent evidence")
        for link in self.links:
            if link.from_evidence_id not in evidence or link.to_evidence_id not in evidence:
                raise ValueError(f"link {link.link_id} references absent evidence")
        return self


class Finding(StrictModel):
    code: str
    severity: str  # BLOCK, REVIEW, INFO
    target_type: str
    target_id: str
    message: str


class AuditReport(StrictModel):
    batch_id: str
    findings: list[Finding]
    blocked_ids: list[str]
    review_ids: list[str]

    @property
    def passes(self) -> bool:
        return not self.blocked_ids


def metric_compatibility(a: Evidence, b: Evidence) -> Comparable:
    """A conservative comparison check: missing definitions never imply comparability."""
    if not a.metric_name or not b.metric_name:
        return Comparable.NOT_APPLICABLE
    for x, y in [(a.metric_name, b.metric_name), (a.metric_unit, b.metric_unit),
                 (a.metric_population, b.metric_population), (a.metric_denominator, b.metric_denominator)]:
        if x and y and normalized(x).casefold() != normalized(y).casefold():
            return Comparable.NOT_COMPARABLE
    # 'year over year' and 'against a weekly average' are not the same basis.
    if a.metric_period and b.metric_period and normalized(a.metric_period).casefold() != normalized(b.metric_period).casefold():
        return Comparable.NOT_COMPARABLE
    required = [a.metric_unit, b.metric_unit, a.metric_population, b.metric_population,
                a.metric_denominator, b.metric_denominator, a.metric_period, b.metric_period]
    if not all(required):
        return Comparable.UNKNOWN
    return Comparable.COMPARABLE


def chronology(a: Evidence, b: Evidence) -> Chronology:
    """Use observed/event dates when provided; publication date is only a fallback."""
    start = a.event_date or a.observation_period_end or a.publication_date
    end = b.observation_period_end or b.event_date or b.publication_date
    if not start or not end:
        return Chronology.UNKNOWN
    if end < start:
        return Chronology.BEFORE
    if end == start:
        return Chronology.SAME_OR_OVERLAP
    return Chronology.AFTER


def audit_batch(batch: ResearchBatch) -> AuditReport:
    findings: list[Finding] = []
    evidence = {x.evidence_id: x for x in batch.evidence}
    initiatives = {x.initiative_id: x for x in batch.initiatives}
    sections = {x.section_id: x for x in batch.source_sections}
    documents = {x.document_id: x for x in batch.documents}

    def add(code: str, severity: str, kind: str, identity: str, message: str):
        findings.append(Finding(code=code, severity=severity, target_type=kind,
                                target_id=identity, message=message))

    for d in batch.documents:
        if d.parser_status != ParserStatus.COMPLETE:
            add("INCOMPLETE_PARSING", "REVIEW", "DOCUMENT", d.document_id,
                "Document coverage is incomplete, unavailable or requires OCR")
        if d.capture_date and d.publication_date and d.capture_date < d.publication_date:
            add("CAPTURE_BEFORE_PUBLICATION", "REVIEW", "DOCUMENT", d.document_id,
                "Captured date precedes claimed publication date")
    for e in batch.evidence:
        s = sections[e.section_id]
        d = documents[e.document_id]
        if e.source_locator != s.source_locator:
            add("LOCATOR_MISMATCH", "BLOCK", "EVIDENCE", e.evidence_id, "Locator does not match source section")
        if e.verbatim_quote not in s.text:
            if e.source_support_status == SupportStatus.EXACT:
                add("FALSE_EXACT_SUPPORT", "BLOCK", "EVIDENCE", e.evidence_id,
                    "Model claimed exact source support but original quote does not match")
            if normalized(e.verbatim_quote) in normalized(s.text):
                add("QUOTE_WHITESPACE_NORMALIZED", "REVIEW", "EVIDENCE", e.evidence_id,
                    "Quote matches only after whitespace normalization")
            else:
                add("QUOTE_NOT_FOUND", "BLOCK", "EVIDENCE", e.evidence_id,
                    "Claim quote is not present in the declared original source section")
        if e.publication_date and d.publication_date and e.publication_date != d.publication_date:
            add("PUBLICATION_DATE_MISMATCH", "BLOCK", "EVIDENCE", e.evidence_id,
                "Evidence publication date differs from source document")
        if e.metric_value and e.metric_value not in e.verbatim_quote:
            add("METRIC_NOT_IN_QUOTE", "REVIEW", "EVIDENCE", e.evidence_id,
                "The exact metric value was not found in the quoted source text")
        if e.initiative_id:
            own = initiatives[e.initiative_id]
            own_names = [own.canonical_name] + own.aliases
            owns_mentioned = any(has_phrase(e.verbatim_quote, n) for n in own_names)
            for other in batch.initiatives:
                if other.initiative_id == e.initiative_id:
                    continue
                other_names = [other.canonical_name] + other.aliases
                # Whole-name match is essential; brand name alone is insufficient.
                if any(has_phrase(e.verbatim_quote, n) for n in other_names):
                    if not owns_mentioned:
                        add("OTHER_PRODUCT_NAMED", "BLOCK", "EVIDENCE", e.evidence_id,
                            f"Source quote names {other.canonical_name}, not attributed {own.canonical_name}")
                    else:
                        add("MULTIPLE_PRODUCTS_IN_QUOTE", "REVIEW", "EVIDENCE", e.evidence_id,
                            f"Both {own.canonical_name} and {other.canonical_name} appear; verify KPI attribution")
                    break
            if not owns_mentioned and not any(x.target_id == e.evidence_id and x.code == "OTHER_PRODUCT_NAMED" for x in findings):
                other_names = [name for i in batch.initiatives if i.initiative_id != own.initiative_id
                               for name in [i.canonical_name, *i.aliases]]
                contextual = (paragraph_product_support(s.text, e.verbatim_quote, own_names, other_names)
                              or heading_product_support(s.text, e.verbatim_quote, own_names, other_names))
                if contextual:
                    if e.product_attribution_status != AttributionStatus.SUPPORTED:
                        add("CONTEXTUAL_PRODUCT_UNMARKED", "REVIEW", "EVIDENCE", e.evidence_id,
                            "Verified local paragraph or section heading supports product, but attribution is not marked supported")
                else:
                    if e.product_attribution_status == AttributionStatus.SUPPORTED:
                        add("UNSUPPORTED_PRODUCT_CERTIFICATION", "BLOCK", "EVIDENCE", e.evidence_id,
                            "Product marked supported without quote, same-paragraph or bounded section-heading context")
                    else:
                        add("PRODUCT_SCOPE_UNVERIFIED", "REVIEW", "EVIDENCE", e.evidence_id,
                            "Named initiative absent from quote and no verified local product heading/paragraph")
        if e.metric_value and not e.metric_period:
            if is_quantitative_metric(e.metric_value):
                add("KPI_PERIOD_UNKNOWN", "REVIEW", "EVIDENCE", e.evidence_id,
                    "Quantified KPI lacks a verified measurement/reference period")
            elif e.evidence_type in (EvidenceType.OPERATIONAL_OUTCOME, EvidenceType.FINANCIAL_OUTCOME):
                add("QUALITATIVE_OUTCOME_UNQUANTIFIED", "INFO", "EVIDENCE", e.evidence_id,
                    "Directional outcome statement does not report a measurable numerical result")
        if e.metric_period:
            source_text = "\n".join(x.text for x in batch.source_sections if x.document_id == e.document_id)
            if normalized(e.metric_period).casefold() not in normalized(source_text).casefold():
                add("KPI_PERIOD_NOT_LOCATED", "REVIEW", "EVIDENCE", e.evidence_id,
                    "Metric period is not found verbatim in the originating source document")
    for c in batch.coding:
        e = evidence[c.evidence_id]
        if c.success_metric == 1 and not (e.metric_name or c.coding_evidence_ids):
            add("SUCCESS_METRIC_UNGROUNDED", "REVIEW", "CODING", c.coding_id,
                "Stated future success metric has no associated source evidence")
        if c.outcome_signal == OutcomeSignal.FOUND and not any(
            l.from_evidence_id == c.evidence_id and l.link_type == LinkType.COMMITMENT_TO_FOLLOWUP
            for l in batch.links
        ):
            add("OUTCOME_LINK_MISSING", "REVIEW", "CODING", c.coding_id,
                "Outcome marked found but no commitment follow-up link was supplied")
        if c.outcome_signal == OutcomeSignal.SEARCHED_NO_PUBLIC_SIGNAL:
            add("SEARCH_COVERAGE_UNVERIFIED", "REVIEW", "CODING", c.coding_id,
                "Negative disclosure finding requires a separately verified search coverage log")
    for link in batch.links:
        a, b = evidence[link.from_evidence_id], evidence[link.to_evidence_id]
        kind, ident = "LINK", link.link_id
        if link.link_type != LinkType.UNRELATED:
            if not a.initiative_id or a.initiative_id != b.initiative_id:
                add("CROSS_INITIATIVE_LINK", "BLOCK", kind, ident,
                    "Related link crosses distinct/unknown initiatives")
        actual = chronology(a, b)
        if actual == Chronology.BEFORE and link.link_type not in (LinkType.UNRELATED, LinkType.INSUFFICIENT_EVIDENCE):
            add("REVERSED_CHRONOLOGY", "BLOCK", kind, ident,
                "Later observation predates the supposed baseline")
        elif actual in (Chronology.UNKNOWN, Chronology.SAME_OR_OVERLAP):
            add("CHRONOLOGY_NOT_PROVEN", "REVIEW", kind, ident,
                "A strictly later observation is not established")
        if link.chronology_status != actual:
            add("CHRONOLOGY_LABEL_CONFLICT", "BLOCK", kind, ident,
                f"Reported {link.chronology_status.value}; computed {actual.value}")
        if link.link_type == LinkType.COMMITMENT_TO_FOLLOWUP and a.evidence_type != EvidenceType.COMMITMENT:
            add("NOT_A_COMMITMENT", "BLOCK", kind, ident,
                "A commitment-to-outcome relationship requires an actual COMMITMENT")
        if link.link_type == LinkType.DEPLOYMENT_TO_LATER_OBSERVATION and a.evidence_type != EvidenceType.DEPLOYMENT:
            add("NOT_A_DEPLOYMENT", "BLOCK", kind, ident,
                "Deployment follow-up must originate from a DEPLOYMENT")
        compat = metric_compatibility(a, b)
        if link.metric_comparability == Comparable.COMPARABLE and compat != Comparable.COMPARABLE:
            add("UNSUPPORTED_COMPARABILITY", "BLOCK", kind, ident,
                f"Metrics cannot be certified comparable; computed {compat.value}")
        if compat == Comparable.NOT_COMPARABLE and link.metric_comparability != Comparable.NOT_COMPARABLE:
            add("INCOMPARABLE_METRICS", "BLOCK", kind, ident,
                "Known measurement definitions conflict")
    blocked = sorted({f.target_id for f in findings if f.severity == "BLOCK"})
    review = sorted({f.target_id for f in findings if f.severity == "REVIEW"})
    return AuditReport(batch_id=batch.batch_id, findings=findings, blocked_ids=blocked, review_ids=review)


def check_json_file(path: str) -> tuple[ResearchBatch, AuditReport]:
    from pathlib import Path
    batch = ResearchBatch.model_validate_json(Path(path).read_text(encoding="utf-8"))
    return batch, audit_batch(batch)


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Validate structured research batch without OpenAI or SQLite writes")
    parser.add_argument("input", help="A JSON file compatible with ResearchBatch")
    args = parser.parse_args()
    batch, report = check_json_file(args.input)
    print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
    raise SystemExit(0 if report.passes else 2)
