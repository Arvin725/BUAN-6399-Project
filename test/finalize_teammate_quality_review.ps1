param([switch]$ApplyReviewed)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$sha = '63475bb17dd1aa4c39c33107f5285e7c163a4879b86ddea1c327d045913b6fdf'
$rid = '01f71e4f56129162f4fc54b29349e594a957465e1dd0d0ba5cf0678e3cbccc2d'
$receiptSha = 'a79f57064a0d202e00fd78571e06f55d4f00ee619b94b43703690a670016b9ac'
$run = 'ai-teammate-quality-1'
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required; do not rebuild.' }
$out = Join-Path $root ('BankAI_AI_Teammate_Final_Review_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
$cli = @('run','--no-sync','python','code/semantic_product_quality.py','--document-sha',$sha,'--run-id',$run,'--quality-receipt',$rid,'--receipt-sha',$receiptSha,'--export',$out)
if ($ApplyReviewed) { $cli += @('--apply-reviewed','--reviewer','DEVELOPER_SOURCE_REVIEW_CONFIRMED_FOR_PILOT_COMPLETION') }
& uv @cli
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Free recovery/review/export failed. Return console output; do not run a paid command.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_AI_Teammate_Continuation_Quality_Result_20261127_004435_441.zip' = '86efd6889ae50d467d3cd858de83e3750d717c282d6adc5754ad469d1df9994e'
    'BankAI_AI_Teammate_Continuation_Recovery_Update.zip' = '0ac9305eddaef71a72b79fc5d5170e812b48e25188b1e50bf893665f26a48f12'
}
foreach ($name in $known.Keys) {
    $src = Join-Path $root $name; $dst = Join-Path $archive $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Write-Host "[NOT FOUND IN ROOT] $name"; continue }
    if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $known[$name]) { Write-Host "[HASH MISMATCH - RETAINED] $name"; continue }
    if (Test-Path -LiteralPath $dst) { Write-Host "[DESTINATION EXISTS - RETAINED] $name"; continue }
    try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; Write-Host "[ARCHIVED] $name" }
    catch { Write-Warning "Archive failed; retained: $name : $_" }
}
Write-Host "RETURN_THIS_FILE: $out"
