param(
    [switch]$AllowOfflineAttendance,
    [string]$TunnelHost = "127.0.0.1",
    [int]$TunnelPort = 15001
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
$PythonExe = Join-Path $RepoRoot ".venv312\Scripts\python.exe"
$DesktopScript = Join-Path $RepoRoot "run_desktop.py"

if (-not (Test-Path $PythonExe)) {
    Write-Host "ERROR: Desktop Python virtual environment not found at $PythonExe" -ForegroundColor Red
    exit 1
}

if (-not $env:INDICPRO_DESKTOP_ENV) {
    $env:INDICPRO_DESKTOP_ENV = "staging"
}
if (-not $env:INDICPRO_API_URL) {
    $env:INDICPRO_API_URL = "http://118.139.164.30:5000"
}
if (-not $env:INDICPRO_ERP_API_URL) {
    $env:INDICPRO_ERP_API_URL = "http://${TunnelHost}:${TunnelPort}"
}

function Test-TcpPort {
    param([string]$TargetHost, [int]$TargetPort, [int]$TimeoutMs = 1500)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($TargetHost, $TargetPort, $null, $null)
        $connected = $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if (-not $connected) {
            return $false
        }
        $client.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

Write-Host "=== IndicPro School ERP Staging Launcher ===" -ForegroundColor Cyan
Write-Host "Desktop Env      : $($env:INDICPRO_DESKTOP_ENV)"
Write-Host "Attendance API   : $($env:INDICPRO_API_URL)"
Write-Host "ERP Staging URL  : $($env:INDICPRO_ERP_API_URL)"

$tunnelUp = Test-TcpPort -TargetHost $TunnelHost -TargetPort $TunnelPort
if (-not $tunnelUp) {
    Write-Host ""
    Write-Host "ERROR: Staging ERP SSH tunnel is not reachable at ${TunnelHost}:${TunnelPort}." -ForegroundColor Red
    Write-Host "Open the SSH tunnel in another terminal first:" -ForegroundColor Yellow
    Write-Host "  ssh -N -L 15001:127.0.0.1:5001 yogmath@118.139.164.30" -ForegroundColor White
    Write-Host ""
    if (-not $AllowOfflineAttendance) {
        Write-Host "To launch Staff Attendance only without ERP, pass -AllowOfflineAttendance." -ForegroundColor DarkGray
        exit 2
    }
    Write-Host "Continuing in Attendance-only mode (-AllowOfflineAttendance specified). Use Reconnect ERP after opening the tunnel." -ForegroundColor Yellow
} else {
    try {
        $readyResp = Invoke-RestMethod -Uri "$($env:INDICPRO_ERP_API_URL)/api/erp/ready" -TimeoutSec 3 -Method Get
        $readyStatus = $readyResp.data.status
        $migrations = $readyResp.data.applied_migrations
        Write-Host "ERP Readiness    : OK (status=$readyStatus, applied_migrations=$migrations)" -ForegroundColor Green
    } catch {
        Write-Host "WARNING: Tunnel port ${TunnelHost}:${TunnelPort} is open, but /api/erp/ready probe failed: $($_.Exception.Message)" -ForegroundColor Yellow
        if (-not $AllowOfflineAttendance) {
            Write-Host "Verify the staging Gunicorn ERP service on VPS 127.0.0.1:5001, or pass -AllowOfflineAttendance to continue." -ForegroundColor Yellow
            exit 3
        }
    }
}

Push-Location $RepoRoot
try {
    & $PythonExe $DesktopScript
} finally {
    Pop-Location
}
