# Explicit historical source-reviewed product write and free audit. No API calls.
param([switch]$ApplyReviewed)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required. Do not rebuild.' }
if (-not $ApplyReviewed) { throw 'Explicit -ApplyReviewed required for four reviewed historical details; no API.' }
$out = Join-Path $root ('BankAI_Historical_Intake_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.json')
& uv run --no-sync python code/historical_source_review.py --root $root --review (Join-Path $root 'docs/HISTORICAL_SOURCE_REVIEW_BATCH_20261127.json') --out $out --apply-reviewed
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Source review/audit stopped. No API. Return console output; do not assume no write.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_Canonical_App_Release_Audit_20261127_012041_189.json' = 'd309e649d25e0281bde65f7ae36fb6524bcb5dee9f9f5926fd708507875d786f'
    'BankAI_Canonical_App_Cutover_Update.zip' = 'b3eb5ba57a53233604fb24dedfe3f4008720d0f4daa36ee1abae68e93495215f'
}
foreach ($name in $known.Keys) {
    $src = Join-Path $root $name; $dst = Join-Path $archive $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Write-Host "[NOT FOUND IN ROOT] $name"; continue }
    if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $known[$name]) { Write-Host "[HASH MISMATCH - RETAINED] $name"; continue }
    if (Test-Path -LiteralPath $dst) { Write-Host "[DESTINATION EXISTS - RETAINED] $name"; continue }
    try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; Write-Host "[ARCHIVED] $name" }
    catch { Write-Warning "Archive failed; retained: $name : $_" }
}
Write-Host 'FREE HISTORICAL SOURCE REVIEW COMPLETE. No API dispatch. Keep result until reviewed.'
Write-Host "RETURN_THIS_FILE: $out"
