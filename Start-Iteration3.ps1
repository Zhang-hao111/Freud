param(
    [string]$DataRoot = $PSScriptRoot,
    [int]$Port = 8875,
    [switch]$SkipBuild,
    [switch]$SkipPrepare
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$resolvedRoot = (Resolve-Path -LiteralPath $DataRoot).Path
$env:MOVIELENS_ROOT = $resolvedRoot
& uv sync --extra movielens
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed' }
if (-not $SkipPrepare) {
    & uv run --extra movielens python tools/setup_hadoop.py
    if ($LASTEXITCODE -ne 0) { throw 'Hadoop runtime preparation failed' }
    & uv run --extra movielens python tools/prepare_iteration3.py --data-root $resolvedRoot
    if ($LASTEXITCODE -ne 0) { throw 'MovieLens artifact preparation failed' }
}
if (-not $SkipBuild -or -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'agent/web_dist/index.html'))) {
    Push-Location -LiteralPath (Join-Path $PSScriptRoot 'web')
    try {
        & pnpm install --frozen-lockfile
        if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed' }
        & pnpm build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
    }
    finally { Pop-Location }
}
& uv run --extra movielens freud-web --port $Port
