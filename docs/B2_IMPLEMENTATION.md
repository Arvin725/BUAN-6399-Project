# Historical B2 pilot — completed, fused rejected. Current operation: ANALYSIS_PIPELINE.md. Do not execute old paid instructions.

# B2 implementation — controlled development pilot (2026-11-25)

## Status and research contract
B2 architecture approved to start; not a production-engine replacement yet. Existing methodology.md and R1/R4 formal gate unchanged. Four banks, 25 original documents (16 annual reports); investor materials primary, press releases supplementary. Fixed primary 12 months and separate 24-month sensitivity, maturity/date/provenance/inventory/independent review gates, no causal claims, no ranking. Original sponsor 15–20 company scope vs agreed four-bank deviation must be disclosed. Freeze the actual cutoff/inventory and reviewer capacity before formal cohort evaluation; neither is confirmed by this pilot. No automatic approvals, later-outcome baseline leakage, or inference of absence from partial analysis.

## Implemented in code/b2.py
- Read original R2 source cache and original file, verify hashes and original partition IDs, retain all existing group boundaries and text. Compact request-local IDs and layout (page, box, line geometry, kind, context/target roles). Python reconstructs R1 anchors. Optional narrower phrase must match exactly or uniquely by whitespace alone. No model-calculated coordinates or paraphrase reconstruction.
- Fused extraction/classification returns atomic candidate facts, validates each row with existing R1/R2 contracts. Invalid rows do not discard valid rows; any invalid row conservatively marks all group targets unresolved. Model-accepted response is not evidence of semantic recall. Distinct facts sharing source spans do not overwrite one another; exact repeats dedup within response. Semantic identity/dedup across groups remains pending.
- Separate coding path offers same-original-disclosure nearby source units (two segments on each side) as *possible* baseline evidence; model must cite selected evidence, original fact remains unchanged. Missingness remains UNASSESSABLE; no NOT_STATED from this limited scope. This does not implement complete baseline retrieval or cross-document baseline consolidation.
- Controlled staged comparison uses legacy prompts, discovery/classification validators and unique whitespace-equivalence fallback, fixed partitions and original model. It is not the production R2 recursive retry worker: both trial arms deliberately avoid automatic retries to bound spend. First group already has historical paid R2 attempts; compare group 1 descriptively to those incomplete historical results, no new staged group 1 call in planned paired experiment. Remaining five groups are paired under same cached source and model. Coding can be deferred with --extract-only; coding policies differ and must be evaluated separately.
- Separate pilot folders, frozen plan and exact request records, per-attempt debit before dispatch, raw receipt/usage/elapsed, atomic writes and worker lock. Completed receipts replay without spending; 0 means no new provider requests for this pilot (unlike old R2 remaining-authorization semantics). Missing committed receipts fail closed, uncertain unacknowledged attempts are not automatically retried. Transport/refusal blocks new dispatch for that invocation. No SDK retries. No parallel execution. Bound per-invocation calls, not yet global across production and multiple pilot jobs. New invocation needs explicit approval. No structured-output capability assumption.
- Candidate snapshots/rankings/audit isolated in pilot output; use R1 validation and existing BM25 ranking. Candidate facts/commitments can accumulate before entire document finishes. Ranking does not approve relations. Not integrated into production workspace/UI or formal sample export. Existing source/plan/code/database and historical paid responses preserved; no existing Python file changed.

## Actual validation
Linux Python 3.13.5: 16 synthetic contract/ledger/control tests pass; see b2_pilot_evidence/test_log.txt. Zero-provider execution of both prepared plans passed; outputs b2_pilot_evidence/*_zero_run.json contain no candidates (not analysis results). Real-source checks: all 104 compact group targets conserved; six planned groups, 454 targets, payload bytes 318485 -> 247243 (22.37%, excludes instructions and later classification/coding; not measured tokens). Actual 77 historical Citi anchors verified against original HTML bytes and cache; six old annual rejection responses revalidated under control whitespace rule: #2/#5/#6/#8 pass, #1/#7 still reject. 29 original annual job files in copied snapshot unchanged. None is new model output; no API, no approval, no production UAT. Windows and live provider behavior untested. Seven fixed source probes (AI-assisted, selected, not exhaustive or independent gold) in reference_probes.json. Do not report precision/recall from these probes as formal accuracy.

## Next decision gate: bounded paid comparison (authorized 6 + 14 attempts; not yet executed)
One installation of this experimental module is sufficient; no Annual Report Integration Update installation or old 20-call command. Authorized max 20 new attempts total: fused 6, staged 14, both extraction-only. Fused groups 1,2,19,20,79,104; staged groups 2,19,20,79,104. Group 1 old historical stress case; groups 2/19/20 include AI launch and risk/conditional disclosures; group 79 dense unrelated financial tables; group 104 exhibit index. Not a random sample or full report; remaining 98 groups not excluded from future full analysis. Same-model comparison on five pairs; if cap prevents completion, report missing pairs and no misleading comparison. Do not run paid experiment without explicit approval. After results compare evidence and semantic probes, accepted coverage vs unresolved, useful candidates, actual token/time/retries and coding readiness; evaluate wider original-disclosure baseline coding separately, with distinct budget. No infinite tuning; one targeted iteration or conservative fallback if quality unacceptable. Formal evaluation thresholds remain unchanged and not established by this pilot.

PowerShell from existing project root, after installing this ZIP and explicit approval of the two ceilings:
```powershell
$old = 'job_4cb5cd156bfb45c893affed6'
$fused = 'output/b2/fused_pilot'
$staged = 'output/b2/staged_pilot'

if ((Test-Path $fused) -or (Test-Path $staged)) {
    throw 'Pilot folder exists. Do not repeat paid execution.'
}

try {
    uv run python code/b2.py prepare --legacy-job $old --groups 1 2 19 20 79 104 --out $fused
    if ($LASTEXITCODE -ne 0) { throw 'Fused preparation failed' }

    uv run python code/b2.py prepare --legacy-job $old --groups 2 19 20 79 104 --engine staged --out $staged
    if ($LASTEXITCODE -ne 0) { throw 'Staged preparation failed' }

    uv run python code/b2.py run --out $fused --authorize-calls 6 --extract-only
    if ($LASTEXITCODE -ne 0) { throw 'Fused pilot failed' }

    $summary = Get-Content "$fused/summary.json" -Raw | ConvertFrom-Json
    if (-not $summary.dispatch_blocked) {
        uv run python code/b2.py run --out $staged --authorize-calls 14 --extract-only
        if ($LASTEXITCODE -ne 0) { throw 'Staged pilot failed' }
    }
} finally {
    $paths = @($fused, $staged) | Where-Object { Test-Path $_ }
    if ($paths) {
        Compress-Archive -Path $paths -DestinationPath 'BankAI_B2_Pilot_Results.zip' -Force
    }
}
```
Run once only after explicit approval; no reused old authorization. The finally block packages any existing pilot folders even on failure. If archive creation itself fails, manually zip existing pilot folders; no rerun to obtain ZIP. Prepare alone and `run --authorize-calls 0 --extract-only` are zero-provider operations. Do not distribute simulated fixtures as production data.

## Remaining B2 production tasks (not claimed implemented)
- Establish actual tokenizer/output limits and adaptive token-based packing after controlled comparison; paragraph/sentence/table reconstruction requires separate source-layout validation. Current pilot retains block/segment layout, not complete visual extraction.
- Bounded targeted retry scheduling, stable semantic version migration, global authorization across concurrent requests; only after evidence supports approach. Source/parser/request/validator compatibility separation not yet fully implemented; trial binds relevant validator files and prompts deliberately.
- Baseline full-document retrieval and commitment dedup/identity, semantic relation review with scope/date, persistent review queue and deterministic auditable exclusions, exploratory/approved tiers, reviewer capacity and dated verified source inventory; no automatic promotion.
- Production workspace adapter, partial candidate view, UI and bilingual summaries; preserve formal gate and independent review. Full annual proof, realistic budget, four-bank campaign, statistics/report, final regression/UAT. These are critical work, not optional polish.

Current official research counts unchanged: 2/25 newer completed documents, 0/16 complete annual reports, 49 candidate facts, 3 coded candidate commitments, 10 later-observed ranked candidates in completed press release case, 0 formal commitments/evidence/matches/sample, Sponsor 0/5. Total historical API attempts 40; new B2 attempts 0. Historical authorization exhausted; new B2 comparison explicitly authorized for 6 fused + 14 staged attempts, not yet executed. Deadline 2026-12-08. R6.2 current.


## Mandatory R7 production consolidation and cleanup
最終生產架構確定後、完整回歸與 UAT 前，執行 R7 必要交付關卡：將選定 B2／staged／混合方案整合至功能導向的正式模組；移除 b2 等臨時版本名稱、被取代的舊執行路徑、重複函數、無效相容分支、過時測試、過時文件與無價值暫存。保留有效測試及必要功能；先核對引用、依賴、資料相容與實際使用路徑。舊引擎與原始開發歷史若為重現已付費研究所必需，封存於活躍交付目錄之外，不留在正式執行路徑。保留原始文件、付費原始回應、研究資料庫、必要稽核與可重現證據，不刪除研究資料。以備份及乾淨完整資料夾替換交付，不要求使用者逐一手動刪除；在乾淨交付樹執行必要完整回歸、真實研究資料載入與 UAT，確認無舊模組依賴。此為必要驗收條件而非額外功能，避免清理變成另一次無限重構。


## Latest verified B2 experiment result — 2026-11-25 (supersedes earlier unexecuted instructions)
Windows user completed B2 pilot: 6 fused + 10 staged provider attempts (16 actual / 20 authorized, cumulative 56). Fused 6 facts, all group 1; staged 27 facts; matched five groups 0 vs 27; output truncation, invalid JSON, semantic over-extraction and grounding issues. No coding, no approvals. No automatic reuse of unused 4 calls. Do not rerun old PowerShell or old pilot. Current official research baseline remains 2/25 newer full documents, 0/16 annual reports, 49 press-release case facts, 3 coded candidates, 10 ranked evidence candidates, 0 formal approvals/sample; annual development candidates separate. Pilot receipts reviewed and stored separately. Original fused not adopted; staged semantic separation plus B2 deterministic source-ID and per-item preservation is next production candidate, not yet implemented or proven. Scope/eligibility unchanged, complete baseline/review/matching/workspace and final R7 code consolidation still mandatory. See B2_Pilot_Decision.md and paid_response_review.json. No new API calls or production code changes in this review. Next action: implement a consolidated bounded source-ID staged workflow rather than repeat the broad comparison; no user operation currently required.
