param([switch]$AuthorizePilot)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$sha = '754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1'
$rid = '4d748acb1bc1c06eabbeaefe3166bef76732aa8304cdb29a0cfb1dbc27d35ec4'
$prev = 'b23faf5e088d91ca0e45a9672b4f897928dffda8358bb2a031d5d926b9548639'
$reader = 'code/semantic_product_reader.py'
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required. Do not rebuild.' }
& uv run --no-sync python $reader --document-sha $sha --replan-identity $rid $prev
if ($LASTEXITCODE -ne 0) { throw 'Preparation failed. No dispatch. Return console output.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    '新增資料夾 (2).zip' = '37b85337fc768eb4bc1064fa766bc4f9875c6b4deda1e92925a37b52443886ff'
    'BankAI_Event_Group_Prototype_Update.zip' = 'c28c648493ee7b0eaafaf7c0939d5d8b54d03137a7351d8a55d0e35e08448a03'
    'BankAI_Decision_Schema_Revision_Update.zip' = 'e8453504d00440cfdc8aac1f3f1748ff43ccbd3f43ca0547617e26134f5e773d'
    'BankAI_Event_Group_Integration_Update.zip' = '8e68f7948d4c0b3ca4eabd76f39da11dedaade78e77754029252ab6f78c613cc'
    'BankAI_Design_Assistant_Event_Group_Result_20261126_221828_434.zip' = 'd1e66f37e8c0e05e3fa98ab2a87cd66654b213dc5ab942f9fcbdce8f315af1c6'
    'BankAI_Identity_Declaration_and_Coverage_Update.zip' = '7558402fd083e1b59c689d5c99f889c6ad0efbfc6ac0d17abf6f0532b621cd38'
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
$out = Join-Path $root ('BankAI_Design_Assistant_Identity_Coverage_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
try {
    $lines = & uv run --no-sync python $reader --document-sha $sha --run-id design-assistant-blind-1 --max-calls 12 --stop-at 9
    $exitCode = $LASTEXITCODE
    $lines | ForEach-Object { Write-Host $_ }
    if ($exitCode -ne 0) { throw 'Coverage failed. Stop; no group dispatch.' }
    $state = ($lines -join "`n") | ConvertFrom-Json
    $ok = ($state.status -eq 'SUPPLEMENT_SAVED_NOT_APPROVED' -or $state.status -eq 'PAUSED_PILOT_LIMIT') -and ($state.attempts_used -eq 9) -and ($state.supplement_status.SUPPLEMENT_APPLIED -eq 2) -and ($state.identity_revision.stop_at -eq 10)
    if ($ok) {
        & uv run --no-sync python $reader --document-sha $sha --run-id design-assistant-blind-1 --max-calls 12 --stop-at 10
        if ($LASTEXITCODE -ne 0) { throw 'Identity group stopped. Do not retry.' }
    } else { Write-Host 'STOP: coverage structurally ineligible or pilot already stopped.' }
} finally {
    & uv run --no-sync python $reader --document-sha $sha --export $out
    if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $out -PathType Leaf)) { Write-Host "RETURN_THIS_FILE: $out" }
    else { Write-Warning 'Export unavailable. Return complete console output; do not dispatch again.' }
}
