# Free read-only registry and historical tracking audit. Never authorizes API calls.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required. Do not rebuild.' }
$out = Join-Path $root ('BankAI_Cross_Document_Tracking_Audit_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.json')
& uv run --no-sync python code/semantic_product_tracking_audit.py --root $root --out $out
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Free audit failed. Return console output; do not dispatch any model requests.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_AI_Teammate_Final_Review_Result_20261127_005022_085.zip' = '3763d82e0a00edcf9930957a2a74b32f684a7007fc060bf8394d4e7131ce4022'
    'BankAI_AI_Teammate_Final_Review_Update.zip' = '7974a91f3020f11f31bc490c6775305ccebc5893f2e56a19161a1a3d55814d10'
}
foreach ($name in $known.Keys) {
    $src = Join-Path $root $name; $dst = Join-Path $archive $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Write-Host "[NOT FOUND IN ROOT] $name"; continue }
    if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $known[$name]) { Write-Host "[HASH MISMATCH - RETAINED] $name"; continue }
    if (Test-Path -LiteralPath $dst) { Write-Host "[DESTINATION EXISTS - RETAINED] $name"; continue }
    try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; Write-Host "[ARCHIVED] $name" }
    catch { Write-Warning "Archive failed; retained: $name : $_" }
}
Write-Host 'FREE AUDIT COMPLETE. No API dispatch, no database writes. Keep the new audit JSON in the root until reviewed.'
Write-Host "RETURN_THIS_FILE: $out"
