# BankAI — GitHub release / local demo

BankAI is a local financial research intelligence application for tracing publicly disclosed bank AI initiatives and verified follow-up evidence. The main pages are Research Insights, Analyze Documents, and Document Library, in English and Traditional Chinese. The desktop workflow is the supported demo target.

## Run the existing local demo

Use Python 3.12 and the repository's `uv.lock` (`uv sync --locked` in the repository). If the existing Windows `.venv` is already provisioned, launch from the project root:

```powershell
.\.venv\Scripts\python.exe -m streamlit run demo/bankai.py --server.address 127.0.0.1
```

Capture the actual desktop UI with:

```powershell
.\.venv\Scripts\python.exe test/capture_prism_ui.py
```

No API key is needed merely to display an installed registry. Paid analysis is controlled by the existing local owner authorization and request journal. Never enable it for release checks. The app is intentionally local-only; a GitHub source repository is not a publicly deployed web service.

## Data boundary and installation

The canonical research registry lives in `output/semantic_review/product.sqlite3`; the original files remain at their registered local paths. These local research assets, receipts, credentials, and backups are **not** part of the normal code repository. Keep them in a separate access-controlled backup. A clean clone without a compatible registry cannot display the populated demo; the app intentionally refuses to fall back to fake or stale results. Do not rebuild or overwrite the canonical registry to fix this. For a separate distributable demo, curate and validate an explicitly approved, sanitized data bundle with its original-source provenance and rights review.

## Release checks

Run `python test/github_preflight.py` in the provisioned project environment before staging/committing. It does not stage, commit, push, or dispatch paid requests. Review the report for SQLite integrity, current registry projection, original file hashes, isolated offline regression tests, local-only path exposure, candidate and staged content, and history path warnings. It is a limited secret-pattern screen, not a guarantee that no sensitive data exists in Git history. Inspect the Git diff and repository visibility before publication. Some real provider-replay tests need original local archives; a missing archive is not a passing test. The frozen dev environment must include pytest for pytest-style tests; use `uv add --dev pytest` if it is absent from the manifest and lock, and review the resulting dependency diff.

The current source-verification display distinguishes accepted excerpt verification from analysis completion; pending candidates and incomplete reading jobs remain explicit. Research completeness and formal sponsor qualification are not implied by this demo. For design and engineering history, see `BANKAI_EDITORIAL_SAND.md`, `PROJECT_STATE.md`, and `HANDOFF.md`.

The UI design process uses Unslop by Damir Sokolovsky, CC BY 4.0: https://github.com/heydamir/unslop .
