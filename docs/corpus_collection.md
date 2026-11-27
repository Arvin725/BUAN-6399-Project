# Research corpus acquisition

Inventory date: 2026-11-24. The current supplied project contains 25 distinct original documents, including all sixteen FY2022–FY2025 annual reports and nine supplemental disclosures. The manifest also lists candidate supplemental disclosures. Candidate sources are not yet approved research evidence.

## Collection procedure

1. Use the existing `download_corpus.py` from the project root. Keep original documents and their registered SHA-256 values.
2. From the root: `uv run python download_corpus.py --preflight`. This downloads only missing annual PDFs; validates PDF readability, computes hashes, and invokes the existing local document-preparation function for each document. It does not execute extraction or call an LLM, and does not access the research database. Results are saved to `output/validation/<timestamp>/corpus_acquisition.csv`.
3. If direct downloads fail, use the official index below, download the specific annual report in a browser and save using the exact target_path from the manifest. Repeat `uv run python download_corpus.py --check-only --preflight` to confirm coverage without network requests.
4. Keep unmodified full originals. Do not replace them with summaries or shortened PDFs. For browser-only supplemental items use the original web page and save/print its complete article, with title and publication date. Retain the source URL from the manifest. If text is truncated or missing, do not admit the file without review.
5. The optional `--include-supplement-pdfs` also checks/downloads the direct PDF supplements listed in the manifest; browser-only candidates are manual and are not downloaded by the helper. Wait to select supplemental items until the annual-report baseline is ready. No paid reanalysis until the independent quality protocol and authorization permit it.

## Official annual report indexes (manual fallback)

- Wells Fargo: https://www.wellsfargo.com/about/investor-relations/annual-reports/
- Bank of America: https://investor.bankofamerica.com/annual-reports-and-proxy-statements
- Citi: https://www.citigroup.com/global/investors/annual-reports-and-proxy-statements
- U.S. Bancorp: https://ir.usbank.com/financials/annual-reports/

Bank of America direct CDN URLs were found on its official index, but automated retrieval returned access or size errors in the research environment. The local browser is the fallback. No live downloads were completed in this environment (network DNS and download tool failed). The helper checks structural readability, not authenticity or exact report year; visually confirm company and fiscal year for each acquired document before analysis. The manifest's year for annual reports is the fiscal year, not publication date. Supplemental year is the candidate publication year, to be confirmed on source.

## Consistent source search policy

Proposed cohort: original commitments disclosed in 2022–2025; subsequent evidence publicly available through 2026-11-24, with identical cutoff across companies. Verify that the observation period and actual publication date are distinct. Fiscal 2025 reports released during 2026 are valid evidence when published before the cutoff. A future commitment disclosed in 2026 may be retained for context but not automatically included in this proposed cohort. Report right censoring, and do not equate absence of evidence with failure. This is a proposed research choice, not a sponsor-approved date restriction.

Search the same source classes for each bank: full annual reports; quarterly earnings presentations (particularly FY2025, Q1–Q3 2026); investor-day or equivalent strategy presentations; dated official initiative announcements. Record search and inclusion decisions, including missing sources. The 22 suggested supplement candidates are not an exhaustive or outcome-selected research cohort. Do not include only documents reporting positive outcomes. Annual report and 10-K overlap is not independent evidence.

- Wells Fargo quarterly earnings: https://www.wellsfargo.com/about/investor-relations/quarterly-earnings/
- Bank of America investor day: https://investor.bankofamerica.com/events-and-presentations/investor-day
- Bank of America presentations: https://investor.bankofamerica.com/events-and-presentations/presentations
- Citi events and presentations: https://www.citigroup.com/global/investors/events-and-presentations
- Citi 2022 Investor Day: https://www.citigroup.com/global/investors/events-and-presentations/investor-day-2022
- U.S. Bancorp quarterly results: https://ir.usbank.com/financials/quarterly-results/default.aspx
- U.S. Bancorp presentations: https://ir.usbank.com/news-events/webcasts-presentations/default.aspx?page=1

## Analysis limits

FV-A5.1 uses a 64,000,000 normalized-character session guard, 1,200,000-character/100-group internal work units and 13,000-character API groups. The full PDF remains intact and is not truncated. Re-run `uv run python download_corpus.py --check-only --preflight` with the updated helper. It reports per-file characters, calls, work units and blank/decorative/unresolved page numbers. A readable PDF or successful preflight does not by itself certify full visual coverage. Preflight calls are counts of baseline extraction groups, not dollar forecasts; combined-session packing can differ from the sum of individual counts. The latest user-local CSV confirmed all sixteen PDFs readable; the new developer-side helper was checked against the available Wells Fargo 2025 original (83 calls, two normal blank skips, no unresolved pages). All sixteen annual PDFs are now in the supplied corpus; the earlier local full-corpus preflight passed. The current reorganization has not rerun full corpus preflight. No paid calls are required.
