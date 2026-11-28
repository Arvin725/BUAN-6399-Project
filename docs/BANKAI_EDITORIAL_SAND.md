# BankAI — Editorial Sand v1.2

Status: approved visual direction, 2026-11-27. Supersedes Prism's cool-color presentation, not its data or analytical architecture.

## Direction
- Product: a banking AI research workspace that connects source disclosures to reviewed subsequent evidence.
- Character: precise, composed, editorial.
- World: financial research on warm archival paper, with restrained ink and forest green.
- Moment: the selected evidence pair and its source-grounded key figure; secondary bank distribution.
- Signature: a thin chronological line connecting earlier disclosure and later evidence. It is not a numerical trend chart.

## Tokens
| Role | Value |
|---|---|
| Canvas | #F4EFE7 |
| Paper | #FBF8F3 |
| Raised surface | #EFE7DC |
| Ink | #23202A |
| Secondary text | #514B47 |
| Muted text | #6D645C |
| Forest | #2F6B57 |
| Dark forest | #244F42 |
| Sage | #AAB8A2 |
| Muted indigo | #6D6A8D |
| Warm ochre | #9B713C |
| Hairline | #D8D0C5 |

Typography: serif headlines and figures (Georgia / Noto Serif TC / PMingLiU / system serif); sans-serif controls and long Chinese text (Noto Sans TC / Microsoft JhengHei / Segoe UI / system). No required font download. Desktop heading 40–52 px, body 15–16 px, labels 12–14 px, large metric 38–64 px. Use tabular numerals where supported. Spacing on 4px rhythm; controls radius 6–8, content radius 0–8; no colored glows or decorative gradients. Color carries meaning, not decoration.

## Pages
- Research insights: compact horizontal navigation, focused editorial heading, bank/program/relation selection, main evidence spread, secondary bank distribution and related tracked initiatives. Only include programs with verified follow-up/progress. Keep earlier/later source and modality distinct. Prioritize original evidence drawer; retain English quotes unchanged.
- Analyze documents: upload first, clear actual workflow and status; retain existing native Streamlit controls and permissions. No invented progress indicators.
- Document library: searchable source inventory, dates and status; preserve real download and metadata. Do not invent covers, source abstracts or document counts.

## Interaction and verification
Keyboard focus is visible; responsive single column on mobile; reduced motion respected. No fabricated values or citations from conceptual mockups. Preserve real data, language switching, upload, analysis, permissions and archive functionality. Verify actual browser layout after local installation. Initial implementation is a visual refresh of existing Prism components and shared shell; full redesign of native analysis and library layout is not included.

Design process informed by Unslop, Damir Sokolovsky (@heydamir), CC BY 4.0: https://github.com/heydamir/unslop . This is an application of the design principles, not a native Codex skill invocation.

## v1.1 — approved refinements (2026-11-27)
- Canvas #ECE2D3, raised #F3EBDD, paper #F8F2E8 / #FBF7F0, table #F6F0E6; hairline #D4C7B6. Forest and ink retained.
- Brand: original flat three ascending bars (CSS, no SVG sanitizer dependency), next to BankAI wordmark.
- All bank display names remain English in both languages, including translated titles and summaries; original evidence unchanged.
- Radius: panels 22 px, secondary 18 px, fields/buttons 16 px, drawer 24 px.
- Native library uses a semantic, escaped, scrollable table with sort control and original source links; verified download remains unchanged.
- Reuse `test/capture_prism_ui.py` for the actual three-page browser audit.

## v1.2 — native workspace redesign
- Current tokens (override original v1 token table): canvas #ECE2D3, raised #F3EBDD, paper #F8F2E8, hairline #D4C7B6, forest #2F6B57, panels 18–22px, fields/buttons 8–16px. Retain English bank names, flat brand and verified evidence. Bronze #B18B59 is a restrained chronological/section accent, not a status claim.
- Analysis: upload/workflow split, one selected registered document at a time, real reading-unit progress (not overall completion), native controls and spending gates unchanged.
- Library: horizontal search/bank/sort toolbar; compact inventory and selected-document metadata/download area, with all original metadata and verified download available. No invented previews or cover art.
- Nav and mobile: compact underline, warm language controls, stacked mobile workspaces, chronology without implying numeric growth.
- Unslop (Damir Sokolovsky, CC BY 4.0, https://github.com/heydamir/unslop): apply spacing, color, copy, typography, layout, detail, visualization and motion review to actual v1.1 capture. No native Codex invocation.
- Verification: isolated source/HTML/interaction tests; actual Streamlit browser audit is required after installation. Keep `test/capture_prism_ui.py` current; captures all 3 mobile pages.


<!-- BANKAI-SOURCE-VERIFICATION-20261128 -->
## 2026-11-28 — Desktop coverage and independent source verification

- Baseline: actual post-Codex Unslop export at 10:09 Central. Preserve its existing design.
- Coverage details retain their open state through render/filter changes and resize the component frame; ALL lists all tracked-bank groups and individual filters use their selected bank. The desktop capture script now exercises this behavior.
- Separate original-source verification from analysis state. The dated, per-document receipt in `docs/BANKAI_SOURCE_VERIFICATION_20261128.json` records byte identity, exact stored anchors and accepted quote matching; it is invalidated if source identity, evidence fingerprint or local file stat changes. It never changes candidate decisions, engine diagnostics, analysis progress or cost gates.
- 31/31 original hashes match; 2,384/2,384 saved quote spans match; 147/147 accepted excerpts found in original text, including 130/130 accepted PDF excerpts at their recorded page. 2,329/2,384 all stored excerpts matched the independent normalized text; 55 unaccepted excerpts did not, so no whole-corpus extraction completeness claim. Eleven flagged visual pages independently inspected; limitations recorded per document. Four documents have active reading records; incomplete reading/held candidates remain visible in analysis details.
- The previous yellow visual-scope banner is a neutral, collapsed disclosure. The source audit does not approve pending semantic proposals or claim all files have been read in full. No DB writes, no provider calls, no Codex.
- Install only against hash-matching files and matching per-document evidence. Stop the app for updates. Backup under BankAI_Archive; run desktop capture for local acceptance.


## 2026-11-28 — Source-review eligibility correction

- The identity audit receipt is internal evidence, not a document analysis completion badge. The UI checks current reading state before source review: planned/zero processed = current analysis not started; incomplete current reading = analysis incomplete. Neither is eligible for the source verification label or fingerprint verification in the UI.
- Completed reading or historical imported accepted results can display **accepted excerpts verified** only with an eligible matching receipt and nonzero accepted excerpts. Historical full-reading uncertainty remains explicit. Documents without accepted excerpts do not display a completion badge.
- Actual snapshot: Citi Stylus HTML has 0/62 current reading units but 4 migrated accepted details; preserve them and their prior provenance, never infer that the new reading is complete. No candidate approvals, DB changes or paid dispatch. This supersedes the previous all-documents display rule; original audit receipts remain intact.
