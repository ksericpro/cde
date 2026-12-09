<#
.SYNOPSIS
    End-to-end verification of Logstash -> CR2 SIEM staging pipeline (port 5000 Kong + port 5001 Direct).
    Sends synthetic Kong & CDE audit events to cde-logstash, then validates the normalized CR2 JSONL
    output using connectors/send_cr2_log.py --validate-file (strict schema + secret-leak guard).
.EXAMPLE
    .\elk\scripts\test_cr2_logstash.ps1
#>

param(
    [string]$LogstashHost = "localhost",
    [int]$KongTcpPort = 5000,
    [int]$DirectTcpPort = 5001
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$elkDir = Split-Path -Parent $scriptDir
$repoRoot = Split-Path -Parent $elkDir
$stagingFile = Join-Path $elkDir "logstash\cr2-staging\cr2_events.jsonl"

function Send-TcpJsonLine {
    param([string]$TargetHost, [int]$Port, [string]$JsonLine)
    $client = New-Object System.Net.Sockets.TcpClient($TargetHost, $Port)
    try {
        $stream = $client.GetStream()
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($JsonLine + "`n")
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush()
    } finally {
        $client.Close()
    }
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  CR2 SIEM Logstash Staging Pipeline Verification                " -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

if (Test-Path $stagingFile) {
    Clear-Content $stagingFile
}

$nowIso = (Get-Date).ToString("yyyy-MM-ddTHH:mm:sszzz")

# 1. Kong 200 API Call (with secret query string that must be stripped)
$kongOk = @{
    client_ip = "203.0.113.41"
    consumer  = @{ username = "cde-building-power-client" }
    service   = @{ name = "cde-building-power-service" }
    request   = @{
        method  = "POST"
        uri     = "/v1/power-events?apikey=SHOULD_BE_STRIPPED_SECRET"
        headers = @{ authorization = "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.sig1234567890" }
    }
    response  = @{ status = 200 }
} | ConvertTo-Json -Compress -Depth 5

# 2. Kong 429 WAF Ban (must map to log_type=error, result=failure, reason=rate_limit_or_waf_429)
$kongWaf = @{
    client_ip = "192.0.2.200"
    service   = @{ name = "imops-proscalar-n8n-service" }
    request   = @{ method = "POST"; uri = "/api/proscalar/webhook" }
    response  = @{ status = 429 }
} | ConvertTo-Json -Compress -Depth 5

# 3. Kong Data Access (must map to log_type=data_access)
$kongData = @{
    client_ip = "198.51.100.20"
    consumer  = @{ username = "bi-grafana-client" }
    service   = @{ name = "cde-building-power-service" }
    request   = @{ method = "GET"; uri = "/v1/datamart/sicc/SOV_38ALT/summary" }
    response  = @{ status = 200 }
} | ConvertTo-Json -Compress -Depth 5

# 4. Direct CR2 Alert Sent (port 5001, with password snippet to verify redaction)
$directAlert = @{
    time      = $nowIso
    component = "building-api"
    log_type  = "alert_sent"
    user      = "svc.building.correlator"
    source_ip = "198.51.100.14"
    action    = "dispatch_power_loss_alert"
    target    = "imops:incident_monitor"
    result    = "success"
    message   = "Correlated DB-2A POWER_LOSS -> Proscalar 1000 (redaction test password=Secret123)"
} | ConvertTo-Json -Compress -Depth 5

Write-Host "[1/3] Sending 3 Kong TCP events (:$KongTcpPort) + 1 Direct CR2 event (:$DirectTcpPort)..." -ForegroundColor Yellow
Send-TcpJsonLine -TargetHost $LogstashHost -Port $KongTcpPort -JsonLine $kongOk
Send-TcpJsonLine -TargetHost $LogstashHost -Port $KongTcpPort -JsonLine $kongWaf
Send-TcpJsonLine -TargetHost $LogstashHost -Port $KongTcpPort -JsonLine $kongData
Send-TcpJsonLine -TargetHost $LogstashHost -Port $DirectTcpPort -JsonLine $directAlert

Write-Host "[2/3] Waiting 4 seconds for Logstash pipeline-to-pipeline flush..." -ForegroundColor Yellow
Start-Sleep -Seconds 4

if (-not (Test-Path $stagingFile)) {
    Write-Host "[-] Staging file not created yet at $stagingFile. Check: docker logs cde-logstash" -ForegroundColor Red
    exit 1
}

Write-Host "`n[3/3] Validating normalized CR2 output with connectors/send_cr2_log.py..." -ForegroundColor Yellow
Get-Content $stagingFile | ForEach-Object { Write-Host "  $_" -ForegroundColor Gray }
uv run --project "$repoRoot\connectors" python "$repoRoot\connectors\send_cr2_log.py" --validate-file "$stagingFile"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n[+] SUCCESS: Logstash CR2 SIEM pipeline normalized & validated all events cleanly!" -ForegroundColor Green
