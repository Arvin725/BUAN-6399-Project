param([switch]$AuthorizePilot)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$sha = '63475bb17dd1aa4c39c33107f5285e7c163a4879b86ddea1c327d045913b6fdf'
$run = 'ai-teammate-quality-1'
$review = 'b930bf6ff49dc85df6f2b82addb1a522bec512da2211d2dccf5862928db16b95'
$receiptSha = '0d37d1a0379d738d1c6498eaa9063c55d9cf8c3d798859ac672ed3fac961804e'
$grant = 'ai-teammate-quality-1-continuation-5-to-7'
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required; do not rebuild.' }
$out = Join-Path $root ('BankAI_AI_Teammate_Continuation_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
function Invoke-PilotStage([int]$StopAt) {
    $lines = & uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --run-id $run --max-calls 7 --stop-at $StopAt
    $exitCode = $LASTEXITCODE
    $text = $lines -join "`n"
    Write-Host $text
    if ($exitCode -ne 0) { throw "Reader failed (exit $exitCode). Do not redispatch." }
    return ($text | ConvertFrom-Json)
}
$failure = $null
try {
    if ($AuthorizePilot) {
        # Human source review of the exact prior quality receipt, not automatic
        # approval; original raw response and prior cap remain unchanged.
        # This explicit flag authorizes both the reviewed product write and two
        # additional calls, with a fixed, idempotent grant ID.
        & uv run --no-sync python code/semantic_product_continuation.py --document-sha $sha --run-id $run --quality-receipt $review --receipt-sha $receiptSha --reviewer 'DEVELOPER_SOURCE_REVIEW_CONFIRMED_FOR_PILOT_CONTINUATION' --grant-id $grant --previous-cap 5 --confirm-reviewed-and-authorize-two
        if ($LASTEXITCODE -ne 0) { throw 'Free reviewed-write/authorization preparation failed; do not dispatch.' }
        $stage = Invoke-PilotStage 6
        if ($stage.attempts_used -eq 6 -and $stage.decision_status.PENDING_REVIEW -eq 1 -and $stage.quality_pilot -eq $true -and $stage.quality_status.QUALITY_REVIEW_APPLIED -eq 1) {
            $stage = Invoke-PilotStage 7
        } else { Write-Host 'No further dispatch: second group not eligible or continuation already stopped.' }
    } else { Write-Host 'Free export and archive only; no new approval, grant or API dispatch.' }
} catch { $failure = $_; Write-Warning "Pilot stopped: $_" }
& uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --export "$out"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Export failed. Return complete console output; do not repeat a paid command.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_AI_Teammate_Quality_Resume_Result_20261126_231636_846.zip' = 'cf41194dda11b9fcb649bae4d2c352c27e890c6b6052ba40b56c0ca24b4dbb8b'
    'BankAI_AI_Teammate_Reference_Recovery_Update.zip' = '8c641d068892f96483080eea2c04d61dfa5564df2b816d995161c39f60c8856a'
    'BankAI_AI_Teammate_Quality_Actual_Review_Update.zip' = '153e3f3796430b0f3285d5cd7bdb0c1577f504dfe6c4c7a4d543504c22273863'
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
