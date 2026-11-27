# Corpus batch execution review — 2026-11-25

Actual Windows batch: 359/400 new provider attempts (261 discovery, 86 classification, 12 coding), all provider-completed; 5,214,433 tokens; 1,228.45 seconds wall. Cumulative actual 559. Unused 41 not transferable. 310 planned groups, 261 dispatched, 238 response-accounted, 23 dispatched unresolved, 49 undispatched (Citi 2022:21; Citi 2025:28). 20,872/24,981 target units sent. 231 located candidates, 200 classified, 193 facts, 12 commitment-kind facts, 5 original codes, 3 mechanical recoveries, 4 unresolved codes. 18/48 stated features, 30/48 unassessable across the 8 mechanically valid new codes. 718/718 request and receipt hashes, 20/20 snapshot hashes verified. Aggregating distinct IDs from prior combined snapshot and current ten candidate snapshots: 13 sources, 348 facts, 20 commitment-kind facts, 8 original coded candidates, 7 additional mechanical recoveries across prior annual and current batch. No formal approvals or formal sample; no claim these candidates are all correct or independent commitments. 11/25 sources have full dispatch including two prior news documents, 2/16 annuals have full dispatch (Citi 2023 and 2024), 12 other annual reports not yet begun. Prior confirmed complete-analysis baseline 2/25; do not treat dispatch as formal completion.

## Root cause and decision

Purpose: dispatch every planned target under shared cap, preserve each receipt, distinguish dispatch exhaustion from semantic completion. Former scheduler used delta < allowance as completion while reserving up to four calls for coding. If no more code work existed, a document could stop with unused reserve and pending discovery, then be incorrectly skipped on resume. Verified 49 actual undispatched groups. Increasing budget without fixing done flag cannot solve. Do not change frozen pipeline contract or reset ledgers. Rather than build a new scheduler or attempt to auto-resolve all semantic errors, remove fixed reserve for corpus batches, check exact group coverage before marking dispatch drained when allowance remains, and reopen legacy completion flags once under corrected policy. Full allowance never certifies drained; next invocation can replay then continue. Semantic unresolved rows remain for separate review; no automatic retries. Only corpus_analysis.py changed, not analysis_pipeline.py or source contracts. Six dispatcher tests, ten existing pipeline tests, six research recovery tests pass. Two real source zero-budget replays reproduced original snapshot hashes with 97 and 96 historical attempts, zero new calls. Frozen contract matches actual manifest. No paid calls, no DB/approval modifications. Windows execution of corrected scheduler pending.

## Deferred work (mandatory where stated)

- R3/R4: review 31 unclassified new candidates, rejected discovery rows, invalid classification decisions, initiative labels and metrics, duplicates, observed versus expected value; source dates and scope. Keep original errors. Do not pay for blanket retries.
- R1/R4: 30/48 unassessable fields among eight newly mechanically valid codes; construct original-disclosure baseline sets, determine NOT_STATED only with adequate coverage, no look-ahead. Four unresolved codes, weak/duplicate commitments, seven earlier recoveries require semantic review. Do not impute zero or assert approval.
- R3–R5: merge cross-document candidate revisions, prioritize identity/outcome evidence, formal eligibility, bilingual app and export; do not wait for all remaining annuals to start review.
- R2/R6: discovery efficiency and controlled concurrency only if material; no new A/B loop. Independent benchmark and semantic recall, visual/source coverage retained.
- R7: integrate selected code, remove redundant historical execution paths/version file names, preserve reproducible source and paid records, final regression/UAT.

## Next action

Install only BankAI_Corpus_Resume_Update.zip over existing project; resume same batch, never prepare/reset. Proposed additional shared cap 100 (not yet authorized):

```powershell
uv run python code/corpus_analysis.py --plan docs/corpus_batch_plan.json --out output/analysis/corpus_batch --archive BankAI_Corpus_Analysis_Results.zip --authorize-calls 100 --resume
```

49 missing discovery calls plus any never-dispatched classification/coding; 100 is cap, not guaranteed completion. Previously paid ledger keys reused by unchanged engine. Upload updated archive. Remaining 12 annuals not included in this resume. No authorization rollover.

## Standing problem-solving rule

Before proposing a remedy for each newly discovered issue, establish objective, evidence, root cause, actual constraints, alternatives and counterarguments; reconstruct from first principles if necessary. Converge, then choose immediate fix, tracked later integration, or reasoned non-action by blocking impact, quality, reversibility, dependencies, and opportunity cost. Do not interrupt core work for local improvements; mandatory deferred items must remain tracked and verified. Avoid analysis paralysis. Applicable to all tasks, not solely BankAI.
