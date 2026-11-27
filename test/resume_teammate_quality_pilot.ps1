param([switch]$AuthorizePilot)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$sha = '63475bb17dd1aa4c39c33107f5285e7c163a4879b86ddea1c327d045913b6fdf'
$rid = 'ac6a9d9a5319dfb5eb66e09b2fbb93cddeb0cbe4eaf5281ba66c88f9342fd520'
$run = 'ai-teammate-quality-1'
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required; do not rebuild.' }
$out = Join-Path $root ('BankAI_AI_Teammate_Quality_Resume_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
$failure = $null
try {
    # Free: revalidate the exact saved response, not a new request.
    & uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --recover-packet-aliases $rid
    if ($LASTEXITCODE -ne 0) { throw 'Free recovery failed; no API dispatch.' }
    if ($AuthorizePilot) {
        # Original run and original cap; only the independent review can follow a pending group.
        # Existing review links / receipt journal prevent redispatch.
        & uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --run-id $run --max-calls 5 --stop-at 5
        if ($LASTEXITCODE -ne 0) { throw 'Quality stage failed. Do not redispatch.' }
    } else { Write-Host 'Free recovery only. No API dispatch.' }
} catch { $failure = $_; Write-Warning "Pilot stopped: $_" }
& uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --export "$out"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Export failed. Return complete console output; do not repeat a paid command.' }
# Exact exchange artifacts already verified, never DB, PDF source or native receipts.
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_AI_Teammate_Quality_Result_20261126_225205_966.zip' = 'fb39f38e3b232be31365a2ff3f30eb06e97ae72aaf75614549c48c971e05fd8e'
    'BankAI_AI_Teammate_Quality_Pilot_Update.zip' = 'ea8ca55222e6ab6e3f6cf60a6eb38c5405311bf8efbfdd193bacc2dcb6020727'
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
if ($failure) { throw 'Pilot stopped with an error. Return the ZIP and complete console output.' }
