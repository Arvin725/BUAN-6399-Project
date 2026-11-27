param([switch]$AuthorizePilot)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$sha = '63475bb17dd1aa4c39c33107f5285e7c163a4879b86ddea1c327d045913b6fdf'
$run = 'ai-teammate-quality-1'
$cap = 5
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required; do not rebuild.' }
if (-not $AuthorizePilot) {
    Write-Host 'No paid authorization supplied. No API dispatch.'
    return
}
# Check the frozen plan before sending any request. No model call here.
& uv run --no-sync python code/semantic_product_reader.py --document-sha $sha
if ($LASTEXITCODE -ne 0) { throw 'Free preflight failed; no paid command dispatched.' }
$out = Join-Path $root ('BankAI_AI_Teammate_Quality_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
function Invoke-PilotStage([int]$StopAt) {
    $lines = & uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --run-id $run --max-calls $cap --stop-at $StopAt
    $exitCode = $LASTEXITCODE
    $text = $lines -join "`n"
    Write-Host $text
    if ($exitCode -ne 0) { throw "Reader failed (exit $exitCode). Do not redispatch." }
    return ($text | ConvertFrom-Json)
}
$failure = $null
try {
    # Three frozen reading requests plus at most one event-group request.
    $stage = Invoke-PilotStage 4
    # Only a valid first group, after all three reads, allows the quality call.
    if ($stage.attempts_used -eq 4 -and $stage.reading_complete -eq $true -and $stage.decision_status.PENDING_REVIEW -eq 1 -and $stage.quality_pilot -eq $true) {
        $stage = Invoke-PilotStage 5
    }
    else { Write-Host 'No further dispatch: group not eligible or pilot already stopped.' }
}
catch { $failure = $_; Write-Warning "Pilot stopped: $_" }
# Free export only, including any receipts saved before a failure.
& uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --export "$out"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Export failed. Return complete console output; do not repeat a paid command.' }
# Only exact, previously verified exchange artifacts. Never move DB/source/receipts.
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_AI_Teammate_Plan_20261126_224530_056.zip' = '12ec6476ce76c3f061468411b143b043c0af2f783d4b9d150cef1f5a9f5ee466'
    'BankAI_Quality_Gate_Pilot_Preparation_Update.zip' = '60f1f61cbb61450f50bebadfcba38dc764d51d92233ec5cb95b4b86d72ac1d09'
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
