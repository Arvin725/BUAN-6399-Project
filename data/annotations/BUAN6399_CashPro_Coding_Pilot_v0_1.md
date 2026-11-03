# BUAN 6399 — CashPro Chat Manual Coding Pilot v0.1

**Status:** Provisional working annotation; **not** an independently adjudicated gold-standard dataset.

**Purpose:** Test commitment-versus-deployment/outcome definitions, initiative attribution, chronology, evidence traceability, and outcome matching before rebuilding the pipeline.

## Primary sources

| ID | Official publication date | Original title | Official URL | Saved PDF pages |
|---|---|---|---|---|
| DOC-23 | 2023-09-18 | Enhancements to BofA’s CashPro Chat Create Greater Efficiencies for Business Clients | https://newsroom.bankofamerica.com/content/newsroom/press-releases/2023/09/enhancements-to-bofa-s-cashpro--chat-create-greater-efficiencies.html | 10 |
| DOC-25 | 2025-10-27 | BofA’s AI-Driven CashPro Chat and Transaction Search Capabilities Reach Record Usage by Corporate Clients | https://newsroom.bankofamerica.com/content/newsroom/press-releases/2025/10/bofa-s-ai-driven-cashpro-chat-and-transaction-search-capabilitie | 8 |

*The saved-PDF page numbers are not the same as a printed document page number. The PDF's browser-capture date in November 2026 is not the original publication date.*

## 1. Evidence-level manual annotations

`In scope` means the statement can be used for the **CashPro Chat** case. It does not mean that the assertion establishes causation, target achievement, or independent verification of the bank's reported figures.

| ID | Source/page | Identified entity | Class | Factual statement | Decision / risk |
|---|---|---|---|---|---|
| E01 | DOC-23 p.1–2 | CashPro Chat | Deployment | The service includes Erica AI/machine-learning capabilities. | Include; already implemented at time of announcement. |
| E02 | DOC-23 p.2 | CashPro Chat | Capability | Provides transaction/account information, navigation and routing of complex requests. | Include; not itself a measurable outcome. |
| E03 | DOC-23 p.3 | CashPro Chat | Observed outcome | Chat volume grew **41%** relative to the **2023 weekly average**, after launch. | Include; baseline differs from the 2025 YoY indicator. |
| E04 | DOC-23 p.3 | CashPro Chat | Observed outcome | Live-agent chats decreased **16%**. | Include; no automatic claim of cost reduction or AI causation. |
| E05 | DOC-23 p.3 | CashPro Chat | Vague future-facing statement | The company expects the virtual advisor to become smarter as clients use it. | **Ambiguous inclusion**: aspiration versus codable commitment; must resolve as a coding-rule question. |
| E06 | DOC-23 p.1,3 | CashPro overall | Context | CashPro platform served **40,000+** clients. | Exclude from CashPro Chat adoption metric; it is a platform-level client count. |
| E07 | DOC-23 p.4 | CashPro Insights | Future commitment | Planned CashPro Insights and an initial Security Meter. | Exclude from CashPro Chat; separate initiative candidate. |
| E08 | DOC-23 p.4 | CashPro Forecasting | Observed outcome | 2022H1 to 2023H1 enrollments increased **141%**, active users **105%**, sign-ins **375%**. | Exclude from CashPro Chat; separate initiative. |
| E09 | DOC-23 p.4 | CashPro Supply Chain Solutions | Future commitment | Upcoming launch of supply chain solutions. | Exclude from CashPro Chat; separate initiative candidate. |
| E10 | DOC-25 p.1 | CashPro Chat | Observed outcome | Chat client use grew **21% year-over-year**. | Include; not a direct comparison with 2023 +41%. |
| E11 | DOC-25 p.1 | CashPro Chat | Adoption | Nearly **70%** of corporate clients use CashPro Chat. | Include; do not generalize denominator to every bank customer. |
| E12 | DOC-25 p.2 | CashPro Chat | Capability | 24/7 support with live experts available 24/5. | Include; service availability is not an adoption KPI. |
| E13 | DOC-25 p.2 | CashPro Chat | Operational metric | Average response time was **under 30 seconds**. | Include; measurement channel/definition not fully specified. |
| E14 | DOC-25 p.2 | CashPro Chat | Operational metric | **43% containment rate** in **Q3 2025**. | Include; no equivalent baseline or definition for direct effect attribution. |
| E15 | DOC-25 p.1 | CashPro Search | Observed outcome | Search surpassed **18 million** cumulative searches and about **2.4 million** searches in Q3 2025. | Exclude from CashPro Chat; different product. |
| E16 | DOC-25 p.3 | CashPro Search | Observed outcome | Phone/email inquiries fell **20%** among early adopters. | Exclude from Chat; appears within CashPro Search section. |
| E17 | DOC-25 p.3 | CashPro Chat | Future commitment | Planned support for **credit inquiries through CashPro Chat**. | Include as qualified feature commitment; no outcome follow-up supplied. |
| E18 | DOC-25 p.3 | CashPro broadly | Future intention | Planned streamlined workflows for routine treasury tasks. | Do not automatically attribute to CashPro Chat; confirm initiative identity. |

## 2. Commitment coding against the Phase 1 framework

Phase 1 codes: specificity **0 vague / 1 defined / 2 highly defined**; success metric **0 absent / 1 stated**; timeframe **0 none / 1 broad / 2 specific**; rollout **Pilot / Phased / Full / Unclear**; governance **0/1**; tracking **0/1**; outcome strength **0 no public evidence / 1 indirect / 2 direct qualitative / 3 direct quantitative**.

| Item | Strict commitment decision | Specificity | Success metric | Timeframe | Rollout | Governance | Tracking | Follow-up evaluation |
|---|---|---|---|---|---|---|---|---|
| E05: 2023 'become smarter' | **Unresolved**: can be a vague intent/aspiration; no verifiable target specified | *0 if included* | 0 | 0 | Unclear | 0 | 0 | Do not automatically match the 2025 usage metrics to this expectation. |
| E17: 2025 future credit-inquiry support | **Include**: identifiable planned functionality for named initiative | **1** (defined feature, no quantified goal) | **0** | **0** (the word 'upcoming' has no bounded deadline) | **Unclear** | **0** | **0** | **Not yet evaluable** from the two supplied files; do not force an Outcome Strength of 0. |

**Critical methodological decision:** For `Timeframe`, unbounded wording such as "upcoming" is provisionally scored 0, while a bounded but imprecise period (e.g., "within the next few years") is proposed as 1. This rule must be fixed in the codebook before independent annotation and model evaluation.

**Critical methodological decision:** A future-facing marketing aspiration is not automatically a measurable commitment. The inclusion rule needs positive/negative examples so vague-but-real commitments are not systematically omitted. E05 is intentionally left unresolved, rather than used as ground truth.

**What 0 means:** Governance=0 or Tracking=0 means **not reported in these disclosures**, not that the organization lacks the practices. A missing future outcome must be distinguished from a systematically established lack of public evidence after an adequate follow-up window.

## 3. Relationship review

| Link | Earlier item | Later item | Supported conclusion | Not supported |
|---|---|---|---|---|
| M01 | E01: 2023 Erica-related deployment | E10–E14: 2025 CashPro Chat usage/operational metrics | Same named initiative and later product-level observations. A plausible **deployment → later observations** link. | Not proof that an explicit 2023 success target was met, not proof that integration caused performance growth, and not a comparable longitudinal KPI sequence without aligned definitions. |
| M02 | E17: 2025 planned credit inquiry feature | No later document in the pair | Follow-up evidence required. | Cannot classify as fulfilled, failed, or 'no public evidence' without subsequent source discovery and a defined observation window. |

## 4. Proposed extraction/matching rules to test

1. **Preserve provenance:** store publication date, captured-file date, official URL, source document identifier, saved PDF page, original excerpt, and product entity.
2. **Separate event type:** `commitment`, `deployment`, `capability`, `observed_outcome`, `context`, and `ambiguous_future_statement` must not be collapsed into one generic claim.
3. **Detect all named initiatives:** capture CashPro Chat, Search, Forecasting, Insights, and Supply Chain Solutions as separate entities; avoid attributing data across them.
4. **Keep KPI basis:** value, unit, reference period, numerator/denominator where stated, observation scope, and unclear definitions.
5. **Evaluate link type:** distinguish `commitment → later evidence` from `deployment → later observation`, and from an unsupported causal claim.
6. **Missingness is explicit:** `not_stated`, `not_evaluable`, `not_found_after_search`, and `unresolved` are distinct statuses.
7. **Do not invent causal claims:** temporal sequence and association are not attribution of ROI or investment impact.
8. **Keep human decisions reversible:** provisional coding and approved records must not overwrite the original source or one another.

## 5. Why this is NOT yet a benchmark/gold dataset

- This is an initial human coding pilot, not a second-coder-adjudicated set.
- The disputed future-facing item E05 requires a fixed coding policy.
- Recall cannot be estimated until the full in-scope source corpus is exhaustively annotated.
- Accuracy evaluation must include previously unseen banking disclosures as a holdout set.
- The two supplied PDFs are press releases; they do not by themselves satisfy the Sponsor's investor-material cohort and correlation-analysis requirements.

**Next action:** finalize the E05 commitment-inclusion rule and the Outcome Strength / missingness policy; then have a second annotator independently label the same documents and resolve disagreements before freezing v1.0.
