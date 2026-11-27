param([switch]$AuthorizePilot)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$sha = '754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1'
$rid = '5a25a344e357e952bf4305c4501ea0c12dc3ff18c9e07e43430c574cbc46b36b'
$left = '9832c6a501f2f3c8870ac4fe018b9478d4d0b783fd666a65a37535312d42f8ac'
$right = 'a922c291b2fb19c161870379d871457656646ab96b74d194b6ec1c48adc329e7'
$reader = 'code/semantic_product_reader.py'
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required. Do not rebuild.' }
# Free, idempotent preparation. Source window IDs, not reference answers.
& uv run --no-sync python $reader --document-sha $sha --replan-event-group $rid --supplement-block $left --supplement-block $right
if ($LASTEXITCODE -ne 0) { throw 'Preparation failed. No dispatch. Return console output.' }
# Safe archive of already superseded packages / verified original snapshot.
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    '新增資料夾 (2).zip' = '37b85337fc768eb4bc1064fa766bc4f9875c6b4deda1e92925a37b52443886ff'
    'BankAI_Event_Group_Prototype_Update.zip' = 'c28c648493ee7b0eaafaf7c0939d5d8b54d03137a7351d8a55d0e35e08448a03'
    'BankAI_Decision_Schema_Revision_Update.zip' = 'e8453504d00440cfdc8aac1f3f1748ff43ccbd3f43ca0547617e26134f5e773d'
}
foreach ($name in $known.Keys) {
    $src = Join-Path $root $name; $dst = Join-Path $archive $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Write-Host "[NOT FOUND IN ROOT] $name"; continue }
    if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $known[$name]) { Write-Host "[HASH MISMATCH - RETAINED] $name"; continue }
    if (Test-Path -LiteralPath $dst) { Write-Host "[DESTINATION EXISTS - RETAINED] $name"; continue }
    try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; Write-Host "[ARCHIVED] $name" }
    catch { Write-Warning "Archive failed; retained: $name : $_" }
}
if (-not $AuthorizePilot) { Write-Host 'FREE PREPARATION COMPLETE. No API dispatch.'; exit 0 }
# Both invocations share the original 12-call authorization and explicit
# cumulative diagnostic ceilings. No new Run ID, no auto-approval.
$out = Join-Path $root ('BankAI_Design_Assistant_Event_Group_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
try {
    $lines = & uv run --no-sync python $reader --document-sha $sha --run-id design-assistant-blind-1 --max-calls 12 --stop-at 7
    $exitCode = $LASTEXITCODE
    $lines | ForEach-Object { Write-Host $_ }
    if ($exitCode -ne 0) { throw 'Supplement failed. Stop; no group dispatch.' }
    $state = ($lines -join "`n") | ConvertFrom-Json
    # Resume after a saved supplement only. A re-invocation at the ceiling may
    # return PAUSED_PILOT_LIMIT; require the durable successful supplement too.
    $supplementOK = ($state.status -eq 'SUPPLEMENT_SAVED_NOT_APPROVED' -or $state.status -eq 'PAUSED_PILOT_LIMIT') -and ($state.attempts_used -eq 7) -and ($state.supplement_status.SUPPLEMENT_APPLIED -eq 1)
    if ($supplementOK) {
        & uv run --no-sync python $reader --document-sha $sha --run-id design-assistant-blind-1 --max-calls 12 --stop-at 8
        if ($LASTEXITCODE -ne 0) { throw 'Group pilot stopped. Do not retry.' }
    } else { Write-Host 'STOP: supplement not eligible for the next paid request, or pilot already stopped.' }
} finally {
    & uv run --no-sync python $reader --document-sha $sha --export $out
    if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $out -PathType Leaf)) { Write-Host "RETURN_THIS_FILE: $out" }
    else { Write-Warning 'Export unavailable. Return complete console output; do not dispatch again.' }
}
