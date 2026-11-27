param([switch]$AuthorizePilot)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$sha = '63475bb17dd1aa4c39c33107f5285e7c163a4879b86ddea1c327d045913b6fdf'
$rid = 'bdd052d1404efc8829628f4f0ad55df3de1c7293f51ce0e0d7199e4a8cd3d67d'
$run = 'ai-teammate-quality-1'
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required; do not rebuild.' }
$out = Join-Path $root ('BankAI_AI_Teammate_Continuation_Quality_Result_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
$failure = $null
try {
    # Reuse exact sixth provider response; the original failure is retained in audit.
    $lines = & uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --recover-packet-aliases $rid
    $exitCode = $LASTEXITCODE
    $text = $lines -join "`n"
    Write-Host $text
    if ($exitCode -ne 0) { throw 'Free recovery failed; no API dispatch.' }
    # Require the first JSON line to attest the recovered request and state.
    # The reader also checks the frozen grant, run binding and durable ceiling.
    $recovery = $lines[0] | ConvertFrom-Json
    if ($recovery.request_id -ne $rid -or $recovery.status -ne 'PENDING_REVIEW' -or $recovery.paid_calls -ne 0) { throw 'Recovery is not eligible; no API dispatch.' }
    if ($AuthorizePilot) {
        & uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --run-id $run --max-calls 7 --stop-at 7
        if ($LASTEXITCODE -ne 0) { throw 'Quality stage failed; do not redispatch.' }
    } else { Write-Host 'Free recovery only. No API dispatch or approval.' }
} catch { $failure = $_; Write-Warning "Pilot stopped: $_" }
& uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --export "$out"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Export failed. Return complete console output; do not repeat a paid command.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_AI_Teammate_Continuation_Result_20261127_003328_758.zip' = '50940541b98583ce08c6debf900e43066917a83eef3093a505c005f915fd02db'
    'BankAI_AI_Teammate_Continuation_Update.zip' = '329059f60de3644866275ab25b11e9521c3ea1744acac3ba21e74c996623af55'
    'BankAI_Progress_Alignment_and_Candidate_ID_Staging_Update.zip' = '71d9b594cf2b984aab67b01f8a89cf407d245df774539a5d380d2c86f975a1eb'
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
