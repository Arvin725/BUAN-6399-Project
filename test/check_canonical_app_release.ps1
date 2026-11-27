# Read-only verification and archive confirmed superseded artifacts. No API calls.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required. Do not rebuild.' }
$out = Join-Path $root ('BankAI_Canonical_App_Release_Audit_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.json')
& uv run --no-sync python code/product_release_audit.py --root $root --out $out
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Read-only audit failed. No API. Return console output.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_Cross_Document_Source_Review_Result_20261127_010825_676.json' = '78ff3fe4947fb4d3384a22b48701ed1f085432cd1954b97345254ac67115c7b3'
    'BankAI_Cross_Document_Source_Review_Update.zip' = 'b6dc6d313db7a23c2d66bb88ea48dcd58ce737c2bcf01a2f2e5b96630f97100e'
    'BankAI_Windows_Acceptance_and_Research_Traceability_Staging_Update.zip' = '2977c116cb0e6920ff902121a27afd292133b0608b672c9addbb5e4f5735d18c'
}
foreach ($name in $known.Keys) {
    $src = Join-Path $root $name; $dst = Join-Path $archive $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Write-Host "[NOT FOUND IN ROOT] $name"; continue }
    if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $known[$name]) { Write-Host "[HASH MISMATCH - RETAINED] $name"; continue }
    if (Test-Path -LiteralPath $dst) { Write-Host "[DESTINATION EXISTS - RETAINED] $name"; continue }
    try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; Write-Host "[ARCHIVED] $name" }
    catch { Write-Warning "Archive failed; retained: $name : $_" }
}
Write-Host 'FREE CANONICAL APP AUDIT COMPLETE. No dispatch or database writes. Keep result until reviewed.'
Write-Host "RETURN_THIS_FILE: $out"
