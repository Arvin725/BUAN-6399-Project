"""BankAI models — consolidated production module."""
from __future__ import annotations

# --- Research Schema ---
#!/usr/bin/env python3

import hashlib
import re
import unicodedata
from datetime import date, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator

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


# Versioned attribution policy. Stored historical evidence keeps its original
# policy until an explicitly requested new analysis creates a new snapshot.
CONTEXT_POLICY_VERSION = 'fva3.2-context-intent-1'


def attribution_names(own, competitors):
    """Canonical names take precedence over overlapping model-proposed aliases.

    A product family and its named features are not interchangeable identities.
    Do not use a generic alias or another product's canonical name as a shortcut.
    """
    generic = {'it', 'platform', 'the platform', 'solution', 'the solution',
               'service', 'the service', 'tool', 'assistant', 'the assistant',
               'product', 'the product', 'system', 'technology', 'application'}
    def names(item, others):
        reserved = {_brand_norm(x.canonical_name) for x in others}
        return [item.canonical_name, *[a for a in item.aliases
                if _brand_norm(a) not in reserved | generic and len(_brand_norm(a)) >= 3]]
    return names(own, competitors), [n for i in competitors
                                    for n in names(i, [own, *[x for x in competitors if x.initiative_id != i.initiative_id]])]


def _independent_product_mentions(text: str, own_names: list[str], other_names: list[str], issuer_names: tuple[str, ...] = ()) -> tuple[bool, bool]:
    """Count independent whole-name mentions, not nested substrings.

    'CashPro Chat' alone is not a separate mention of 'CashPro'. A separate
    occurrence of CashPro remains a competing mention. Equal-name conflicts
    are intentionally left ambiguous.
    """
    clean = _brand_norm(text)
    spans = []
    for label, names in ((0, own_names), (1, other_names), (2, issuer_names)):
        for name in set(names):
            key = _brand_norm(name)
            if not key:
                continue
            spans.extend((m.start(), m.end(), label) for m in
                         re.finditer(r'(?<!\w)' + re.escape(key) + r'(?!\w)', clean))
    kept = {label for start, end, label in spans if not any(
        a <= start and b >= end and (a < start or b > end or (other_label == 2 and label != 2))
        for a, b, other_label in spans)}
    return 0 in kept, 1 in kept


_ANAPHOR = re.compile(r'^(?:(?:launched|introduced|deployed|first launched)\s+in\s+20\d{2}\s*[,;]\s*|'
                       r'(?:since launch|to date|as of 20\d{2})\s*,\s*)?'
                       r'(?:it|the (?:platform|service|solution|tool|product|assistant|system|application))\b', re.I)


def product_attribution(section_text: str, quote: str, own_names: list[str], other_names: list[str], *, issuer_names: tuple[str, ...] = ()) -> str:
    """Source-local, bounded product attribution; never rewrites the quote.

    A single exact occurrence is necessary for contextual support. Explicit
    rival mentions, intervening headings and cross-section inheritance are
    never silently resolved. A one-paragraph reference requires a grammatical
    reference to the preceding named product, not merely proximity.
    """
    if not quote or quote not in section_text:
        return 'UNRESOLVED'
    own, other = _independent_product_mentions(quote, own_names, other_names, issuer_names)
    if own or other:
        return 'MULTIPLE' if own and other else 'EXPLICIT' if own else 'COMPETING'
    if section_text.count(quote) != 1:
        return 'UNRESOLVED'
    # An issuer-wide statement is not implicitly about its named product.
    # In particular, Fargo within Wells Fargo cannot certify product usage.
    if any(has_phrase(quote, name) for name in issuer_names if name) and not re.search(
            r'\b(?:it|its|this (?:platform|service|solution|tool)|the (?:platform|service|solution|tool|assistant|product))\b', quote, re.I):
        return 'UNRESOLVED'
    lines = section_text.splitlines()
    hits = [i for i, line in enumerate(lines) if quote in line]
    if len(hits) != 1:
        return 'UNRESOLVED'
    idx = hits[0]
    line = lines[idx]
    before = line[:line.index(quote)]
    own, other = _independent_product_mentions(before, own_names, other_names, issuer_names)
    if own and not other and len(before) <= 1200:
        return 'SAME_PARAGRAPH'
    if other:
        return 'UNRESOLVED'
    # Preserve existing bounded heading support without treating a distant
    # headline as a document-wide identity.
    if heading_product_support(section_text, quote, own_names, other_names):
        return 'HEADING'
    if idx == 0 or len(before) > 700 or not _ANAPHOR.match(line.strip()):
        return 'UNRESOLVED'
    # Only the immediately preceding paragraph. Do not skip blank lines or
    # intervening headings. A named sentence must precede the anaphoric text.
    previous = lines[idx - 1].strip()
    if not previous or len(previous) > 1200 or not previous.endswith(('.', '!', '?')):
        return 'UNRESOLVED'
    own, other = _independent_product_mentions(previous, own_names, other_names, issuer_names)
    return 'ADJACENT_REFERENCE' if own and not other else 'UNRESOLVED'


def evidence_attribution(batch, evidence, initiative, section):
    others = competing_initiatives(batch, evidence, initiative)
    own_names, other_names = attribution_names(initiative, others)
    from identity import bank_forms
    issuers = tuple(dict.fromkeys(n for i in [initiative, *others] for n in bank_forms(i.bank_name) if n))
    return product_attribution(section.text, evidence.verbatim_quote, own_names, other_names, issuer_names=issuers)


SUPPORTED_ATTRIBUTIONS = frozenset({'EXPLICIT', 'SAME_PARAGRAPH', 'HEADING', 'ADJACENT_REFERENCE'})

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
    analysis_scope: Literal["FOCUSED_EXPLORATORY"] | None = Field(default=None, exclude_if=lambda v: v is None)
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
    navigation: dict[str, str] | None = Field(default=None, exclude_if=lambda v: v is None)  # Display-only, never research evidence.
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


def competing_initiatives(batch: ResearchBatch, e: Evidence, own: Initiative):
    """Do not treat an identically named product from another issuer and document
    as a second product mention in this quote. Keep same-document ambiguity and
    all distinct product-name checks intact.
    """
    from identity import bank_key
    own_name=_brand_norm(own.canonical_name)
    local={x.initiative_id for x in batch.evidence if x.document_id==e.document_id}
    return [i for i in batch.initiatives if i.initiative_id!=own.initiative_id and not (
        i.initiative_id not in local and _brand_norm(i.canonical_name)==own_name
        and bank_key(i.bank_name)!=bank_key(own.bank_name))]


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
        if e.initiative_id and e.pipeline_version == CONTEXT_POLICY_VERSION:
            own = initiatives[e.initiative_id]
            attribution = evidence_attribution(batch, e, own, s)
            if attribution == 'COMPETING':
                add('OTHER_PRODUCT_NAMED', 'BLOCK', 'EVIDENCE', e.evidence_id,
                    'Quote independently names another product, not the attributed product')
            elif attribution == 'MULTIPLE':
                add('MULTIPLE_PRODUCTS_IN_QUOTE', 'REVIEW', 'EVIDENCE', e.evidence_id,
                    'Distinct products appear in the same quote; verify scope and metric ownership')
            elif attribution not in SUPPORTED_ATTRIBUTIONS:
                add('PRODUCT_SCOPE_UNVERIFIED', 'REVIEW', 'EVIDENCE', e.evidence_id,
                    'No unique source-local product attribution established')
            if e.product_attribution_status == AttributionStatus.SUPPORTED and attribution not in SUPPORTED_ATTRIBUTIONS:
                add('UNSUPPORTED_PRODUCT_CERTIFICATION', 'BLOCK', 'EVIDENCE', e.evidence_id,
                    'Product marked supported without a unique source-local attribution')
            elif attribution in SUPPORTED_ATTRIBUTIONS and e.product_attribution_status != AttributionStatus.SUPPORTED:
                add('CONTEXTUAL_PRODUCT_UNMARKED', 'REVIEW', 'EVIDENCE', e.evidence_id,
                    'Source-local attribution is available but not marked supported')
        elif e.initiative_id:
            own = initiatives[e.initiative_id]
            own_names = [own.canonical_name] + own.aliases
            owns_mentioned = any(has_phrase(e.verbatim_quote, n) for n in own_names)
            competitors=competing_initiatives(batch,e,own)
            for other in competitors:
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
                other_names = [name for i in competitors for name in [i.canonical_name, *i.aliases]]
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
        if e.pipeline_version == CONTEXT_POLICY_VERSION and e.evidence_type in {
            EvidenceType.DEPLOYMENT, EvidenceType.CAPABILITY, EvidenceType.ADOPTION,
            EvidenceType.OPERATIONAL_OUTCOME, EvidenceType.FINANCIAL_OUTCOME}:
            from identity import prospective_not_observed
            if prospective_not_observed(e.verbatim_quote):
                add('PROSPECTIVE_NOT_OBSERVED','REVIEW','EVIDENCE',e.evidence_id,
                    'Future-action wording requires classification review; not a verified observed outcome')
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


# --- R1: versioned research contract (not a migration of legacy batches) ---
# Existing model classes remain authoritative for historical records. New engines
# must explicitly opt into this contract; never infer R1 labels from M3 labels.
R1_VERSION = 'r1.0-research-contract'

class R1Anchor(StrictModel):
    """Exact span in a versioned source block; offsets are Python Unicode indices."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=False)
    anchor_id: str = Field(min_length=1)
    file_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    block_id: str = Field(min_length=1)
    locator: str = Field(min_length=1)
    block_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: str = Field(min_length=1)

    @model_validator(mode='after')
    def span(self):
        if self.end - self.start != len(self.quote) or not self.quote.strip():
            raise ValueError('Invalid exact quote span')
        return self

    def verify(self, raw: bytes, block_text: str, block_id: str, locator: str) -> bool:
        return (sha256(raw) == self.file_sha256 and sha256(block_text) == self.block_sha256
                and block_id == self.block_id and locator == self.locator
                and block_text[self.start:self.end] == self.quote)


class R1DateRange(StrictModel):
    """Source-supported interval, never a fabricated exact day for a broad date."""
    earliest: date
    latest: date
    anchor_ids: list[str] = Field(min_length=1)

    @model_validator(mode='after')
    def bounds(self):
        if self.earliest > self.latest or len(set(self.anchor_ids)) != len(self.anchor_ids):
            raise ValueError('Invalid date range or duplicate anchors')
        return self


class R1Source(StrictModel):
    file_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    issuer_id: str = Field(min_length=1)
    source_type: Literal['FILING','ANNUAL_REPORT','INVESTOR_DECK','EARNINGS_TRANSCRIPT','PRESS_RELEASE','OFFICIAL_METADATA','OTHER']
    publication: R1DateRange | None = None
    publication_basis: Literal['SOURCE_DATELINE','OFFICIAL_RECORD'] | None = None
    publication_record_match_anchor_ids: list[str] = Field(default_factory=list)
    publication_reviewer: str | None = None
    fiscal_year: int | None = Field(default=None, ge=1900, le=2200)
    source_url: str | None = None
    provenance: Literal['VERIFIED','UNVERIFIED'] = 'UNVERIFIED'
    coverage: Literal['COMPLETE','PARTIAL','UNKNOWN'] = 'UNKNOWN'


class R1Alias(StrictModel):
    name: str = Field(min_length=1)
    anchor_ids: list[str] = Field(min_length=1)


class R1Initiative(StrictModel):
    """Canonical identity after resolution; unbranded initiatives are allowed."""
    initiative_id: str = Field(min_length=1)
    issuer_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    identity_status: Literal['CANDIDATE','CONFIRMED'] = 'CANDIDATE'
    anchor_ids: list[str] = Field(min_length=1)
    aliases: list[R1Alias] = Field(default_factory=list)
    parent_initiative_id: str | None = None
    parent_anchor_ids: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def parent_support(self):
        if self.parent_initiative_id == self.initiative_id or bool(self.parent_initiative_id) != bool(self.parent_anchor_ids):
            raise ValueError('Parent relationship requires distinct identity and evidence')
        return self


class R1Fact(StrictModel):
    """Atomic claim, not the investment, commitment, or match itself."""
    fact_id: str = Field(min_length=1)
    issuer_id: str = Field(min_length=1)
    initiative_id: str | None = None
    kind: Literal['COMMITMENT','DEPLOYMENT','CAPABILITY','ADOPTION','OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT','CONTEXT','AMBIGUOUS']
    modality: Literal['PROSPECTIVE','OBSERVED','CONDITIONAL','UNCLEAR']
    anchor_ids: list[str] = Field(min_length=1)
    event_period: R1DateRange | None = None
    scope: dict[str, str] = Field(default_factory=dict)
    metric_name: str | None = None
    metric_value: str | None = None  # preserve qualifiers; do not invent a number
    metric_unit: str | None = None
    metric_baseline: str | None = None
    metric_population: str | None = None
    metric_direction: Literal['INCREASE','DECREASE','STABLE','UNKNOWN'] = 'UNKNOWN'
    value_direction: Literal['POSITIVE','NEGATIVE','MIXED','NEUTRAL','UNKNOWN'] = 'UNKNOWN'
    direction_anchor_ids: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def consistency(self):
        if self.metric_value is not None and not self.metric_name:
            raise ValueError('Metric value requires metric name')
        if self.value_direction != 'UNKNOWN' and (self.modality != 'OBSERVED' or self.kind not in {'OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT'} or not self.direction_anchor_ids):
            raise ValueError('Value direction requires observed value/adverse evidence and anchors')
        if self.kind == 'COMMITMENT' and self.modality not in {'PROSPECTIVE','CONDITIONAL'}:
            raise ValueError('Commitment requires prospective intent')
        if not set(self.direction_anchor_ids) <= set(self.anchor_ids):
            raise ValueError('Direction anchors must support the same fact')
        return self


class R1Code(StrictModel):
    value: StrictInt | StrictStr | None = None
    status: Literal['STATED','NOT_STATED','UNASSESSABLE']
    rationale: str = Field(min_length=1)
    anchor_ids: list[str]

    @model_validator(mode='after')
    def missingness(self):
        if (self.value is None) != (self.status == 'UNASSESSABLE'):
            raise ValueError('Unassessable codes must be null; absence of disclosure is distinct')
        if self.status != 'UNASSESSABLE' and not self.anchor_ids:
            raise ValueError('Assessed codes require supporting anchors')
        return self


R1_CODING_VALUES = {'specificity': (0,1,2), 'success_metric': (0,1), 'timeframe': (0,1,2),
                    'rollout': ('PILOT_ONLY','PHASED','ALL_AT_ONCE','NOT_STATED'),
                    'governance': (0,1), 'tracking': (0,1)}

class R1Commitment(StrictModel):
    commitment_id: str = Field(min_length=1)
    issuer_id: str = Field(min_length=1)
    initiative_id: str = Field(min_length=1)
    origin_fact_ids: list[str] = Field(min_length=1)
    baseline_anchor_ids: list[str] = Field(min_length=1)
    scope_type: Literal['AI','DIGITAL','BOTH','UNDETERMINED']
    investment_type: str | None = None  # open source-grounded taxonomy; no forced category
    stated_goal: str | None = None
    delivery_timeframe: str | None = None  # original wording, not publication date
    delivery_period: R1DateRange | None = None
    field_anchor_ids: dict[str, list[str]] = Field(default_factory=dict)
    coding: dict[str, R1Code]
    review_status: Literal['CANDIDATE','CONFIRMED','EXCLUDED'] = 'CANDIDATE'

    @model_validator(mode='after')
    def contract(self):
        if set(self.coding) != set(R1_CODING_VALUES):
            raise ValueError('All six coding dimensions are required')
        baseline = set(self.baseline_anchor_ids)
        fields = {'scope_type','investment_type','stated_goal','delivery_timeframe'}
        if not set(self.field_anchor_ids) <= fields:
            raise ValueError('Unknown descriptive field')
        for k in fields:
            ids = self.field_anchor_ids.get(k, [])
            if not set(ids) <= baseline or (getattr(self,k) not in (None,'UNDETERMINED') and not ids):
                raise ValueError('Descriptive fields require baseline evidence')
        if self.delivery_period and not set(self.delivery_period.anchor_ids) <= baseline:
            raise ValueError('Delivery period requires baseline evidence')
        for key, c in self.coding.items():
            vals=R1_CODING_VALUES[key]
            if c.value is not None and (type(c.value) is not type(vals[0]) or c.value not in vals):
                raise ValueError(f'Invalid R1 code: {key}')
            if not set(c.anchor_ids) <= baseline:
                raise ValueError('Coding cannot use follow-up anchors')
            absent = 'NOT_STATED' if key == 'rollout' else 0
            if c.status == 'NOT_STATED' and c.value != absent:
                raise ValueError('Not-stated value inconsistent with status')
            if c.status == 'STATED' and (c.value == 'NOT_STATED' or (key != 'specificity' and c.value == 0)):
                raise ValueError('Stated code inconsistent with value')
        return self


class R1Relation(StrictModel):
    commitment_id: str = Field(min_length=1)
    fact_id: str = Field(min_length=1)
    identity: Literal['SAME','RELATED','DIFFERENT','UNRESOLVED']
    scope: Literal['DIRECT','PARTIAL','INITIATIVE','CONTEXTUAL','UNRESOLVED']
    attribution: Literal['EXPLICIT','SUPPORTED_TREND','CONTEXT_ONLY','UNRESOLVED']
    review: Literal['PENDING','SUPPORTED','REJECTED']
    rationale: str = Field(min_length=1)
    anchor_ids: list[str] = Field(min_length=1)


class R1Search(StrictModel):
    commitment_id: str = Field(min_length=1)
    window_start: date
    window_end: date
    horizon_months: Literal[12,24] = 12
    cutoff: date
    expected_source_hashes: list[str] = Field(min_length=1)
    reviewed_source_hashes: list[str] = Field(default_factory=list)
    inventory_complete: bool = False
    unresolved_material: bool = True
    reviewer: str | None = None
    protocol_version: str = Field(min_length=1)

    @model_validator(mode='after')
    def search_consistency(self):
        if self.window_start >= self.window_end:
            raise ValueError('Invalid observation window')
        for hashes in (self.expected_source_hashes,self.reviewed_source_hashes):
            if any(not SHA256.fullmatch(h) for h in hashes) or len(set(hashes)) != len(hashes):
                raise ValueError('Invalid or duplicate source hashes')
        if not set(self.reviewed_source_hashes) <= set(self.expected_source_hashes):
            raise ValueError('Reviewed documents must belong to declared scope')
        return self


class R1ResearchSnapshot(StrictModel):
    """Separate R1 contract. The historical SQLite schema is not modified."""
    version: Literal['r1.0-research-contract'] = R1_VERSION
    sources: list[R1Source]
    anchors: list[R1Anchor]
    initiatives: list[R1Initiative]
    facts: list[R1Fact]
    commitments: list[R1Commitment]
    relations: list[R1Relation]
    searches: list[R1Search]

    @model_validator(mode='after')
    def references(self):
        def index(rows,key):
            d={getattr(r,key):r for r in rows}
            if len(d)!=len(rows): raise ValueError(f'Duplicate {key}')
            return d
        sources=index(self.sources,'file_sha256'); anchors=index(self.anchors,'anchor_id')
        initiatives=index(self.initiatives,'initiative_id')
        facts=index(self.facts,'fact_id'); commitments=index(self.commitments,'commitment_id')
        index(self.searches,'commitment_id')
        def refs(ids):
            if not set(ids)<=anchors.keys(): raise ValueError('Unknown source anchor')
        def dates(d):
            if d: refs(d.anchor_ids)
        for a in self.anchors:
            if a.file_sha256 not in sources: raise ValueError('Unknown anchor source')
        for s in self.sources:
            dates(s.publication);refs(s.publication_record_match_anchor_ids)
            if bool(s.publication)!=bool(s.publication_basis):
                raise ValueError('Publication interval and evidence basis must both be present or absent')
            if s.publication_basis=='SOURCE_DATELINE':
                if any(anchors[a].file_sha256!=s.file_sha256 for a in s.publication.anchor_ids) or s.publication_record_match_anchor_ids:
                    raise ValueError('Dateline must identify that source')
            elif s.publication_basis=='OFFICIAL_RECORD':
                record_hashes={anchors[a].file_sha256 for a in s.publication.anchor_ids}
                match_hashes={anchors[a].file_sha256 for a in s.publication_record_match_anchor_ids}
                if (not s.publication_reviewer or s.file_sha256 in record_hashes or len(record_hashes)!=1 or
                    not {s.file_sha256,*record_hashes}<=match_hashes or
                    any(sources[h].issuer_id!=s.issuer_id or sources[h].source_type!='OFFICIAL_METADATA' or
                        sources[h].provenance!='VERIFIED' or not sources[h].source_url for h in record_hashes) or
                    any(sources[h].issuer_id!=s.issuer_id for h in match_hashes)):
                    raise ValueError('Official date requires matched verified metadata, target evidence and review')
            elif s.publication_record_match_anchor_ids or s.publication_reviewer:
                raise ValueError('Missing publication cannot have a date-review attestation')
        for i in self.initiatives:
            ids=[*i.anchor_ids,*i.parent_anchor_ids,*(a for alias in i.aliases for a in alias.anchor_ids)]
            refs(ids)
            if any(sources[anchors[a].file_sha256].issuer_id!=i.issuer_id for a in ids):
                raise ValueError('Cross-issuer identity evidence')
            visited={i.initiative_id}; parent=i.parent_initiative_id
            while parent:
                if parent in visited or parent not in initiatives or initiatives[parent].issuer_id!=i.issuer_id:
                    raise ValueError('Invalid initiative parent graph')
                visited.add(parent);parent=initiatives[parent].parent_initiative_id
        for f in self.facts:
            if f.initiative_id is not None and (f.initiative_id not in initiatives or initiatives[f.initiative_id].issuer_id!=f.issuer_id):
                raise ValueError('Invalid or cross-issuer initiative reference')
            refs(f.anchor_ids); dates(f.event_period)
            if f.event_period and not set(f.event_period.anchor_ids)<=set(f.anchor_ids):
                raise ValueError('Event period requires fact evidence')
            if any(sources[anchors[a].file_sha256].issuer_id!=f.issuer_id for a in f.anchor_ids):
                raise ValueError('Cross-issuer fact attribution')
        used_origins=set()
        for c in self.commitments:
            if len(set(c.origin_fact_ids))!=len(c.origin_fact_ids) or used_origins.intersection(c.origin_fact_ids):
                raise ValueError('An atomic origin fact cannot create duplicate commitments')
            used_origins.update(c.origin_fact_ids)
            refs(c.baseline_anchor_ids); dates(c.delivery_period)
            if c.initiative_id not in initiatives or initiatives[c.initiative_id].issuer_id!=c.issuer_id:
                raise ValueError('Commitment must reference issuer initiative')
            if any(i not in facts or facts[i].kind!='COMMITMENT' or facts[i].issuer_id!=c.issuer_id or facts[i].initiative_id!=c.initiative_id for i in c.origin_fact_ids):
                raise ValueError('Invalid commitment origin')
            origin_anchors={a for i in c.origin_fact_ids for a in facts[i].anchor_ids}
            if not origin_anchors<=set(c.baseline_anchor_ids): raise ValueError('Origin evidence missing from baseline')
            origin_sources=[sources[anchors[a].file_sha256] for a in origin_anchors]
            baseline_sources=[sources[anchors[a].file_sha256] for a in c.baseline_anchor_ids]
            if any(s.issuer_id!=c.issuer_id for s in baseline_sources): raise ValueError('Cross-issuer baseline')
            if c.review_status=='CONFIRMED':
                if initiatives[c.initiative_id].identity_status!='CONFIRMED' or c.scope_type=='UNDETERMINED' or any(s.provenance!='VERIFIED' or s.coverage!='COMPLETE' or not s.publication for s in origin_sources+baseline_sources):
                    raise ValueError('Confirmed baseline requires verified complete dated sources and scope')
                earliest=min(s.publication.earliest for s in origin_sources)
                # Same original disclosure may have imprecise publication dates;
                # other baseline documents must unambiguously predate the origin.
                origin_hashes={s.file_sha256 for s in origin_sources}
                if any(s.file_sha256 not in origin_hashes and s.publication.latest>earliest for s in baseline_sources) or len(origin_hashes)!=1:
                    raise ValueError('Freeze one original disclosure; later repeats are not baseline coding')
        pairs=set()
        for r in self.relations:
            refs(r.anchor_ids)
            pair=(r.commitment_id,r.fact_id)
            if pair in pairs or r.commitment_id not in commitments or r.fact_id not in facts: raise ValueError('Duplicate or unknown relation')
            pairs.add(pair)
            c=commitments[r.commitment_id]; f=facts[r.fact_id]
            if r.fact_id in c.origin_fact_ids: raise ValueError('Origin cannot be own follow-up')
            if r.review=='SUPPORTED':
                if f.issuer_id!=c.issuer_id or not set(f.anchor_ids)&set(r.anchor_ids):
                    raise ValueError('Supported relation requires same issuer and cited follow-up')
                if r.identity=='SAME' and f.initiative_id!=c.initiative_id:
                    raise ValueError('Same initiative relation requires a resolved common identity')
                if r.scope=='DIRECT' and r.attribution=='EXPLICIT' and r.identity!='SAME':
                    raise ValueError('Direct attributed evidence requires same initiative')
                if r.identity not in {'SAME','RELATED'}:
                    raise ValueError('Unresolved identity cannot be supported')
        for s in self.searches:
            if s.commitment_id not in commitments or not set(s.expected_source_hashes)<=sources.keys(): raise ValueError('Unknown search scope')
            if any(sources[h].issuer_id!=commitments[s.commitment_id].issuer_id or sources[h].source_type=='OFFICIAL_METADATA' for h in s.expected_source_hashes): raise ValueError('Cross-issuer or metadata-only search scope')
        return self
