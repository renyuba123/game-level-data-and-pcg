param(
    [string]$Run = '',
    [ValidateRange(1024,65535)][int]$Port = 8503,
    [string]$Python = '',
    [switch]$NoBrowser
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if (!$Python) {
    $Python = Join-Path (Split-Path -Parent $projectRoot) '.tools\viewer\Scripts\python.exe'
    if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
        $Python = Join-Path $env:LOCALAPPDATA 'RatKingPCG\viewer\Scripts\python.exe'
    }
}
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Viewer Python is missing: $Python" }
$Python = (Resolve-Path -LiteralPath $Python).Path
$arguments = @('--port', "$Port")
if ($Run) { $arguments += @('--run', $Run) }
if ($NoBrowser) { $arguments += '--no-browser' }
Push-Location -LiteralPath $projectRoot
try {
    & $Python -B -m full_pcg.viewer.launch @arguments
    if ($LASTEXITCODE -ne 0) { throw "Viewer launcher exited with code $LASTEXITCODE" }
} finally { Pop-Location }
