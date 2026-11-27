param([string]$Pdf = (Join-Path $HOME 'Downloads\Wells_Fargo_AI_Teammate.pdf'))
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
if (-not (Test-Path -LiteralPath 'output/semantic_review/product.sqlite3' -PathType Leaf)) { throw 'Existing product DB required. Do not rebuild.' }
if (-not (Test-Path -LiteralPath $Pdf -PathType Leaf)) { throw "Missing original PDF: $Pdf" }
$url = 'https://newsroom.wf.com/news-releases/news-details/2026/Wells-Fargo-introduces-AI-Teammate-bringing--AI-powered-support-to-the-advisor-experience/default.aspx'
$out = Join-Path $root ('BankAI_AI_Teammate_Plan_' + (Get-Date -Format yyyyMMdd_HHmmss_fff) + '.zip')
# FREE ONLY: no run ID, no call authorization, no approval, no model dispatch.
& uv run --no-sync python code/semantic_product_reader.py --file "$Pdf" --bank Wells_Fargo --model gpt-6-luna --published 2026-07-15 --url "$url" --quality-pilot --export "$out"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $out -PathType Leaf)) { throw 'Free plan failed. Return console output; do not run a paid command.' }
$archive = Join-Path $root 'BankAI_Archive'
New-Item -ItemType Directory -Path $archive -Force | Out-Null
$known = [ordered]@{
    'BankAI_Identity_Coverage_Integration_Update.zip' = 'a89d2ad5ae3e3bfd7a5a4b917a4e87255ac53a0dbe038aa5dd920216ec92bfba'
    'BankAI_Identity_Actual_Review_Update.zip' = 'ae49bdb913740d7d2d4e56b2d8867ee09caba63bb6151163e902cae9344d86a4'
    'BankAI_Design_Assistant_Identity_Coverage_Result_20261126_223334_596.zip' = '385a2cfe9b617c3735f67ca393bb1bbdc6c70355d739ae05cf9415a3848fdec8'
}
foreach ($name in $known.Keys) {
    $src = Join-Path $root $name; $dst = Join-Path $archive $name
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { Write-Host "[NOT FOUND IN ROOT] $name"; continue }
    if ((Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash -ne $known[$name]) { Write-Host "[HASH MISMATCH - RETAINED] $name"; continue }
    if (Test-Path -LiteralPath $dst) { Write-Host "[DESTINATION EXISTS - RETAINED] $name"; continue }
    try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; Write-Host "[ARCHIVED] $name" }
    catch { Write-Warning "Archive failed; retained: $name : $_" }
}
Write-Host 'FREE PLAN COMPLETE. No API dispatch. Keep the new plan ZIP in the root.'
Write-Host "RETURN_THIS_FILE: $out"
