param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('backend', 'frontend', 'all')]
    [string]$Service
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pidDir = Join-Path $root 'var'
$pidFile = Join-Path $pidDir 'local-processes.json'
$services = @{
    backend = @{ Port = 8001; Script = 'start_backend.ps1'; ProcessNames = @('python', 'powershell') }
    frontend = @{ Port = 6173; Script = 'start_frontend.ps1'; ProcessNames = @('powershell') }
}

function Test-LocalPort([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $client.Connect('127.0.0.1', $Port)
        return $true
    } catch [System.Net.Sockets.SocketException] {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Wait-LocalPort([int]$Port, [bool]$ShouldBeOpen) {
    for ($attempt = 0; $attempt -lt 50; $attempt++) {
        if ((Test-LocalPort $Port) -eq $ShouldBeOpen) { return $true }
        Start-Sleep -Milliseconds 200
    }
    return $false
}

$tracked = @{}
if (Test-Path -LiteralPath $pidFile) {
    $saved = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
    foreach ($name in @('backend', 'frontend')) {
        if ($saved.PSObject.Properties.Name -contains $name) {
            $tracked[$name] = [int]$saved.$name
        }
    }
}

$selected = if ($Service -eq 'all') { @('backend', 'frontend') } else { @($Service) }
foreach ($name in $selected) {
    $config = $services[$name]
    $oldPid = $tracked[$name]
    if ($oldPid) {
        $process = Get-Process -Id $oldPid -ErrorAction SilentlyContinue
        if ($process) {
            # A stale PID file must not terminate an unrelated, newer process.
            $savedAt = (Get-Item -LiteralPath $pidFile).LastWriteTime
            if ($process.ProcessName -notin $config.ProcessNames -or $process.StartTime -gt $savedAt.AddSeconds(2)) {
                throw "Saved $name PID $oldPid does not match the original service. Stop the process using port $($config.Port) manually."
            }
            Write-Host "Stopping $name (PID $oldPid)..."
            & taskkill.exe /PID $oldPid /T /F | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "Could not stop $name (PID $oldPid)." }
        }
    }
    if (-not (Wait-LocalPort $config.Port $false)) {
        throw "Port $($config.Port) is still in use. The $name service was not restarted."
    }

    $scriptPath = Join-Path $PSScriptRoot $config.Script
    Write-Host "Starting $name in a new console..."
    $process = Start-Process -FilePath 'powershell.exe' -ArgumentList @(
        '-NoProfile', '-NoExit', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $scriptPath + '"')
    ) -WorkingDirectory $root -WindowStyle Normal -PassThru
    $tracked[$name] = $process.Id
    New-Item -ItemType Directory -Path $pidDir -Force | Out-Null
    [System.IO.File]::WriteAllText($pidFile, ($tracked | ConvertTo-Json), [System.Text.UTF8Encoding]::new($false))
    if (-not (Wait-LocalPort $config.Port $true)) {
        throw "$name did not open port $($config.Port) within 10 seconds. Check its console window."
    }
    Write-Host "$name is running on port $($config.Port) (console PID $($process.Id))."
}
