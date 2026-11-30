param(
    [string]$DataRoot = $PSScriptRoot,
    [int]$Port = 8875,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$resolvedRoot = (Resolve-Path -LiteralPath $DataRoot).Path
$env:MOVIELENS_ROOT = $resolvedRoot
& uv sync --extra movielens
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed' }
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
