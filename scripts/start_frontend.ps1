$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $projectRoot 'frontend')
try {
    npm.cmd run dev -- --host 0.0.0.0
} finally {
    Pop-Location
}
