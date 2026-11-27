$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $batches = @(
        @{ Plan = 'docs/corpus_bofa_plan.json'; Out = 'output/analysis/corpus_bofa'; Archive = 'BankAI_BofA_Annual_Results.zip'; Cap = 400 },
        @{ Plan = 'docs/corpus_wells_fargo_plan.json'; Out = 'output/analysis/corpus_wells_fargo'; Archive = 'BankAI_Wells_Fargo_Annual_Results.zip'; Cap = 400 },
        @{ Plan = 'docs/corpus_us_bancorp_plan.json'; Out = 'output/analysis/corpus_us_bancorp'; Archive = 'BankAI_US_Bancorp_Annual_Results.zip'; Cap = 300 }
    )
    if (-not (Test-Path -LiteralPath 'code/corpus_analysis.py' -PathType Leaf)) { throw 'Missing corpus_analysis.py; install the previously accepted resume update.' }
    $engineHash = (Get-FileHash -LiteralPath 'code/corpus_analysis.py' -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($engineHash -ne '2aae1c4e12384216d3d8c8a0b52c142f3cf86796771be6f87d7c7e044f454b67') { throw 'Corpus runner differs from the accepted resume update; inspect before paid execution.' }
    Get-Command uv -ErrorAction Stop | Out-Null
    $seen = @{}
    foreach ($b in $batches) {
        if ((Test-Path -LiteralPath $b.Out) -or (Test-Path -LiteralPath $b.Archive)) { throw "Existing output or archive: $($b.Out). Do not rerun; inspect existing results." }
        $plan = Get-Content -LiteralPath $b.Plan -Raw | ConvertFrom-Json
        if ($plan.max_additional_calls -ne $b.Cap -or $plan.model -ne 'gpt-6-luna' -or @($plan.documents).Count -ne 4) { throw "Unexpected plan: $($b.Plan)" }
        foreach ($d in $plan.documents) {
            if ($seen.ContainsKey($d.path)) { throw "Duplicate source: $($d.path)" }
            $seen[$d.path] = $true
            if (-not (Test-Path -LiteralPath $d.path -PathType Leaf)) { throw "Missing source: $($d.path)" }
            $actual = (Get-FileHash -LiteralPath $d.path -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actual -ne $d.sha256) { throw "Source hash differs: $($d.path)" }
        }
    }
    if ($seen.Count -ne 12) { throw 'Expected exactly 12 disjoint original sources.' }
    foreach ($b in $batches) {
        Write-Host "Starting $($b.Plan); maximum $($b.Cap) additional calls."
        uv run python code/corpus_analysis.py --plan $b.Plan --out $b.Out --archive $b.Archive --authorize-calls $b.Cap
        if ($LASTEXITCODE -ne 0) { throw "Batch stopped: $($b.Plan). Preserve output and archive; do not restart this script." }
        if (-not (Test-Path -LiteralPath $b.Archive -PathType Leaf)) { throw "Expected archive missing: $($b.Archive). Stop before next batch." }
        $manifest = Get-Content -LiteralPath (Join-Path $b.Out 'batch_manifest.json') -Raw | ConvertFrom-Json
        $invocation = @($manifest.invocations)[-1]
        if ($invocation.status -ne 'FINISHED' -or $invocation.new_attempts -gt $b.Cap) { throw "Unexpected batch ledger: $($b.Out). Stop before next batch." }
        Write-Host "Archive: $($b.Archive); actual additional calls: $($invocation.new_attempts)."
    }
    Write-Host 'All three bounded invocations returned. Upload the three result archives. This is not a research-completion claim.'
} finally {
    Pop-Location
}
