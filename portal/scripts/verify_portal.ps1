# =============================================================================
#  verify_portal.ps1 — Verify CDE Master Portal & Logto SSO (OIDC + Probes)
# =============================================================================
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$portalDir = Split-Path -Parent $scriptDir
Set-Location $portalDir

$portalPort = "8888"
$logtoPort = "3001"
$logtoAdminPort = "3002"
if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        $line = $_.Trim()
        if ($line -match "^PORTAL_PORT=(.+)$")      { $portalPort = $Matches[1].Trim().Trim('"').Trim("'") }
        if ($line -match "^LOGTO_PORT=(.+)$")       { $logtoPort = $Matches[1].Trim().Trim('"').Trim("'") }
        if ($line -match "^LOGTO_ADMIN_PORT=(.+)$") { $logtoAdminPort = $Matches[1].Trim().Trim('"').Trim("'") }
    }
}

$base = "http://127.0.0.1:${portalPort}"

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Verifying CDE Master Portal & Logto SSO ($base)                " -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

Write-Host "[1/6] Checking container status..." -ForegroundColor Yellow
docker compose ps

Write-Host "[2/6] Verifying Portal /health & /login endpoints..." -ForegroundColor Yellow
$health = Invoke-RestMethod -Uri "$base/health" -TimeoutSec 5
Write-Host "[+] PASS: service=$($health.service) authMode=$($health.authMode) uptime=$($health.uptimeSec)s" -ForegroundColor Green
$loginResp = Invoke-WebRequest -Uri "$base/login" -UseBasicParsing -TimeoutSec 5
if ($loginResp.StatusCode -eq 200) {
    Write-Host "[+] PASS: Portal /login returned HTTP 200." -ForegroundColor Green
}

Write-Host "[3/6] Verifying Logto OIDC Discovery on :${logtoPort}..." -ForegroundColor Yellow
$oidc = Invoke-RestMethod -Uri "http://127.0.0.1:${logtoPort}/oidc/.well-known/openid-configuration" -TimeoutSec 5
Write-Host "[+] PASS: Logto OIDC issuer ready -> $($oidc.issuer)" -ForegroundColor Green

Write-Host "[4/6] Verifying Logto Admin Console on :${logtoAdminPort}..." -ForegroundColor Yellow
$logtoUi = Invoke-WebRequest -Uri "http://127.0.0.1:${logtoAdminPort}/" -UseBasicParsing -TimeoutSec 5
if ($logtoUi.StatusCode -eq 200) {
    Write-Host "[+] PASS: Logto Admin Console returned HTTP 200." -ForegroundColor Green
}

Write-Host "[5/6] Verifying Portal UI HTML..." -ForegroundColor Yellow
$ui = Invoke-WebRequest -Uri "$base/" -UseBasicParsing -TimeoutSec 5
Write-Host "[+] PASS: Portal UI returned HTTP $($ui.StatusCode)." -ForegroundColor Green

Write-Host "[6/6] Verifying /api/health live probe matrix..." -ForegroundColor Yellow
try {
    $matrix = Invoke-RestMethod -Uri "$base/api/health?refresh=1" -TimeoutSec 15
    $s = $matrix.summary
    Write-Host "[+] PASS: Probed $($s.total) services ($($s.up) up, $($s.degraded) degraded, $($s.down) offline) & $($s.tunnelsUp)/$($s.tunnelsTotal) Cloudflare tunnels in $($matrix.durationMs)ms" -ForegroundColor Green
} catch {
    if ($_.Exception.Response.StatusCode.value__ -eq 401) {
        Write-Host "[+] PASS: /api/health is protected by Logto SSO (HTTP 401 when unauthenticated)." -ForegroundColor Green
    } else {
        throw
    }
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "[+] All CDE Master Portal & Logto verification checks passed!" -ForegroundColor Green
Write-Host "=================================================================" -ForegroundColor Cyan
