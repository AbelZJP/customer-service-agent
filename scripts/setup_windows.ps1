$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$backendPath = Join-Path $projectRoot 'backend'
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath (Join-Path $backendPath '.env'))) {
    throw 'Create backend\.env from .env.example and set local secrets first.'
}
if (-not (Test-Path -LiteralPath $pythonPath)) {
    python -m venv (Join-Path $projectRoot '.venv')
}
& $pythonPath -m pip install -r (Join-Path $backendPath 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
Push-Location $backendPath
try {
    & $pythonPath -m scripts.bootstrap_mysql
    if ($LASTEXITCODE -ne 0) { throw 'MySQL database setup failed.' }
    & $pythonPath -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Database migration failed.' }
    & $pythonPath -m scripts.check_local
} finally {
    Pop-Location
}
Push-Location (Join-Path $projectRoot 'frontend')
try {
    npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
} finally {
    Pop-Location
}
Write-Output 'Setup complete. Start backend and frontend in separate terminals.'
Write-Output 'Demo data was not seeded or reset. To intentionally rebuild the local demo database, see docs/CHANNEL_ACCOUNTS.md.'
