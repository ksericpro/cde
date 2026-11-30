# =============================================================================
#  deploy_portal.ps1 — Build and launch CDE / dat-shift AI Master Portal
# =============================================================================
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$portalDir = Split-Path -Parent $scriptDir

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Deploying CDE / dat-shift AI Master Portal & Launchpad         " -ForegroundColor Cyan
Write-Host "  Directory: $portalDir                                          " -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

Set-Location $portalDir

if (-not (Test-Path ".env")) {
    Write-Host "[*] .env file not found. Copying from .env.example..." -ForegroundColor Yellow
    Copy-Item ".env.example" ".env"
}

$portalPort = "8888"
Get-Content ".env" | ForEach-Object {
    $line = $_.Trim()
    if ($line -match "^PORTAL_PORT=(.+)$") {
        $portalPort = $Matches[1].Trim().Trim('"').Trim("'")
    }
}

$netCheck = docker network ls --filter "name=^cde-network$" -q
if (-not $netCheck) {
    Write-Host "[+] Creating external Docker network 'cde-network'..." -ForegroundColor Yellow
    docker network create cde-network | Out-Null
} else {
    Write-Host "[+] Docker network 'cde-network' already exists." -ForegroundColor Green
}

Write-Host "[+] Building and starting cde-portal via docker compose..." -ForegroundColor Yellow
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { throw "docker compose up failed." }

Write-Host ""
Write-Host "[+] CDE Master Portal deployed successfully!" -ForegroundColor Green
Write-Host "    - Portal Web UI:   http://localhost:${portalPort}" -ForegroundColor Green
Write-Host "    - Health API:      http://localhost:${portalPort}/api/health" -ForegroundColor Green
Write-Host "    - Config API:      http://localhost:${portalPort}/api/config" -ForegroundColor Green
