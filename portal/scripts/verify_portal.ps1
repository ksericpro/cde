# =============================================================================
#  verify_portal.ps1 — Verify CDE Master Portal UI, Config API, and Health Probes
# =============================================================================
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$portalDir = Split-Path -Parent $scriptDir
Set-Location $portalDir

$portalPort = "8888"
if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        $line = $_.Trim()
        if ($line -match "^PORTAL_PORT=(.+)$") {
            $portalPort = $Matches[1].Trim().Trim('"').Trim("'")
        }
    }
}

$base = "http://127.0.0.1:${portalPort}"

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Verifying CDE Master Portal ($base)                            " -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

Write-Host "[1/4] Checking container status..." -ForegroundColor Yellow
docker compose ps

Write-Host "[2/4] Verifying /health endpoint..." -ForegroundColor Yellow
$health = Invoke-RestMethod -Uri "$base/health" -TimeoutSec 5
Write-Host "[+] PASS: service=$($health.service) status=$($health.status) uptime=$($health.uptimeSec)s" -ForegroundColor Green

Write-Host "[3/4] Verifying Portal UI HTML..." -ForegroundColor Yellow
$ui = Invoke-WebRequest -Uri "$base/" -UseBasicParsing -TimeoutSec 5
if ($ui.StatusCode -eq 200) {
    Write-Host "[+] PASS: Portal UI returned HTTP 200." -ForegroundColor Green
} else {
    Write-Host "[-] FAIL: Portal UI returned HTTP $($ui.StatusCode)." -ForegroundColor Red
    exit 1
}

Write-Host "[4/4] Verifying /api/health live probe matrix..." -ForegroundColor Yellow
$matrix = Invoke-RestMethod -Uri "$base/api/health?refresh=1" -TimeoutSec 15
$s = $matrix.summary
Write-Host "[+] PASS: Probed $($s.total) services ($($s.up) up, $($s.degraded) degraded, $($s.down) offline) & $($s.tunnelsUp)/$($s.tunnelsTotal) Cloudflare tunnels in $($matrix.durationMs)ms" -ForegroundColor Green

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "[+] All CDE Master Portal verification checks passed!" -ForegroundColor Green
Write-Host "=================================================================" -ForegroundColor Cyan
