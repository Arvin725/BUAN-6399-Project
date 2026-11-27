param([switch]$ApplyReviewed)
# No provider dispatch or fee authorization. Explicit product review only.
$ErrorActionPreference = 'Stop'
if (-not $ApplyReviewed) { throw 'Review is not applied. Use -ApplyReviewed only if you accept the explicit source review.' }
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required. Do not rebuild.' }
$packet = Join-Path $root 'docs/CROSS_DOCUMENT_SOURCE_REVIEW_20261127.json'
$packetHash = '7ae784c3f6b6537c3395a504501ba717fbbbc10ad3f488fc161b168122062c24'
if ((Get-FileHash -LiteralPath $packet -Algorithm SHA256).Hash -ne $packetHash) { throw 'Reviewed packet hash differs. No writes.' }
$out = Join-Path $root ('BankAI_Cross_Document_Source_Review_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.json')
& uv run --no-sync python code/semantic_product_tracking_audit.py --root $root --out $out --review-packet $packet --apply-reviewed
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Review or export failed. Return console output; no model calls. If export failed after commit, reviewed writes are idempotent.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_Cross_Document_Tracking_Audit_20261127_005757_483.json' = 'b31e8ecac15ffa24c0d69cd0b09b1c5ff9dcac906ae36243fdb52dcb787887ca'
    'BankAI_Cross_Document_Tracking_and_Registry_Preview_Update.zip' = '60f9320a74408dd0fc62a41c28899464e2c21f08b4ee65b1a9d0ffab1043203e'
}
foreach ($name in $known.Keys) {
    $src = Join-Path $root $name; $dst = Join-Path $archive $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Write-Host "[NOT FOUND IN ROOT] $name"; continue }
    if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $known[$name]) { Write-Host "[HASH MISMATCH - RETAINED] $name"; continue }
    if (Test-Path -LiteralPath $dst) { Write-Host "[DESTINATION EXISTS - RETAINED] $name"; continue }
    try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; Write-Host "[ARCHIVED] $name" }
    catch { Write-Warning "Archive failed; retained: $name : $_" }
}
Write-Host 'FREE EXPLICIT PRODUCT REVIEW COMPLETE. No API dispatch. Keep new result until reviewed.'
Write-Host "RETURN_THIS_FILE: $out"
