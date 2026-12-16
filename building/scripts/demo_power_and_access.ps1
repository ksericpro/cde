<#
.SYNOPSIS
    Resets Boys & Girls Schools (Power + HikCentral Access) to clean NORMAL state,
    then plays a live animated sequence of faults & access events with pauses so you
    can watch power_digital_twin_simulator.html refresh in real time via MQ.
.EXAMPLE
    # Run against Production Cloudflare (default):
    .\building\scripts\demo_power_and_access.ps1

    # Run against Local Docker Kong (:8088):
    .\building\scripts\demo_power_and_access.ps1 -Local

    # Reset everything back to green NORMAL / CLOSED only:
    .\building\scripts\demo_power_and_access.ps1 -ResetOnly
    .\building\scripts\demo_power_and_access.ps1 -Local -ResetOnly
#>

param(
    [string]$BaseUrl = "https://isems-office-cde.somesolutions.xyz",
    [string]$ApiKey = "cde-building-power-key-2026",
    [switch]$Local,
    [switch]$ResetOnly,
    [switch]$KeepFaults,
    [int]$DelaySeconds = 3
)

$ErrorActionPreference = "Stop"

if ($Local) {
    $BaseUrl = "http://localhost:8088"
}
$BaseUrl = $BaseUrl.TrimEnd("/")
$Headers = @{
    "Content-Type" = "application/json"
    "X-API-Key"    = $ApiKey
}

function Send-Power([string]$VendorKey, [hashtable]$Overrides = @{}) {
    $status = @{
        "Main_SCECO_Input_L1"           = "Phase Available"
        "Main_SCECO_Input_L2"           = "Phase Available"
        "Main_SCECO_Input_L3"           = "Phase Available"
        "UPS_Output_L1"                 = "Phase Available"
        "UPS_Output_L2"                 = "Phase Available"
        "UPS_Output_L3"                 = "Phase Available"
        "Fire_Alarm_Status"             = "Normal"
        "Fire_Alarm_Panel_Power_Status" = "Power Available"
    }
    foreach ($k in $Overrides.Keys) { $status[$k] = $Overrides[$k] }
    $body = @{ $VendorKey = @{ "System Status" = $status } } | ConvertTo-Json -Depth 5
    $resp = Invoke-RestMethod -Method Post -Uri "$BaseUrl/v1/niagara/power-status" -Headers $Headers -Body $body
    $s = $resp.schools[0]
    Write-Host ("  [POWER ] {0,-16} -> overall={1,-8} mode={2,-14} cov={3} mq={4}" -f $s.school_id, $s.overall_status, $s.power_mode, $s.state_changes_detected, ($s.mqtt_published_topics.Count)) -ForegroundColor Cyan
}

function Send-Access([string]$SchoolId, [string]$DoorIndex, [string]$DoorName, [int]$EventType, [string]$ReaderName = "Cardreader 01") {
    $nowIso = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    $evId = "DEMO-$SchoolId-$EventType-$(Get-Date -Format 'yyyyMMddHHmmssfff')"
    $body = @{
        method    = "OnEventNotify"
        params    = @{
            sendTime = $nowIso
            ability  = "event_acs"
            events   = @(
                @{
                    eventId    = $evId
                    srcIndex   = $DoorIndex
                    srcType    = "door"
                    srcName    = $DoorName
                    eventType  = $EventType
                    status     = 0
                    happenTime = $nowIso
                    data       = @{
                        cardNo            = "18446744073609551872"
                        personId          = "4"
                        personCode        = "1234567"
                        personType        = "0"
                        checkInAndOutType = 0
                        readerIndexCode   = "1"
                        readerName        = $ReaderName
                    }
                }
            )
        }
        isHistory = 0
    } | ConvertTo-Json -Depth 6
    $resp = Invoke-RestMethod -Method Post -Uri "$BaseUrl/v1/hikvision/events/$SchoolId" -Headers $Headers -Body $body
    $e = $resp.events[0]
    Write-Host ("  [ACCESS] {0,-16} -> {1,-13} state={2,-13} sev={3,-8} mq={4}" -f $e.school_id, $e.door_name, $e.door_state, $e.severity, ($e.mqtt_published_topics.Count)) -ForegroundColor Magenta
}

Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host "  CDE Live Power & Access Demo -> $BaseUrl" -ForegroundColor Cyan
Write-Host "  Watch power_digital_twin_simulator.html in your browser!" -ForegroundColor Cyan
Write-Host "==================================================================" -ForegroundColor Cyan

Write-Host "`n[Step 1] Resetting BOTH schools (Power + Access) to GREEN / NORMAL..." -ForegroundColor Green
Send-Power "Boys_School"
Send-Power "Girls_School"
Send-Access "MOE_BOYS_SCHOOL"  "7"   "Door 01"       199169 "Cardreader 01"
Send-Access "MOE_GIRLS_SCHOOL" "101" "Girls Door 01" 199169 "Girls Cardreader 01"

if ($ResetOnly) {
    Write-Host "`n[+] Reset complete! Both schools are NORMAL / CLOSED." -ForegroundColor Green
    exit 0
}

Start-Sleep -Seconds $DelaySeconds

Write-Host "`n[Step 2] Boys School -> SCECO Phase L1 Failure (WARNING / ON_UPS_BATTERY)..." -ForegroundColor Yellow
Send-Power "Boys_School" @{ "Main_SCECO_Input_L1" = "Phase Failure" }
Start-Sleep -Seconds $DelaySeconds

Write-Host "`n[Step 3] Girls School -> Face Access Granted (196893 -> OPEN cyan)..." -ForegroundColor Cyan
Send-Access "MOE_GIRLS_SCHOOL" "101" "Girls Door 01" 196893 "Girls Cardreader 01"
Start-Sleep -Seconds $DelaySeconds

Write-Host "`n[Step 4] Boys School -> FIRE ALARM + Girls School -> FORCE ACCESSING (198657) -> CRITICAL RED!" -ForegroundColor Red
Send-Power "Boys_School" @{ "Main_SCECO_Input_L1" = "Phase Failure"; "Fire_Alarm_Status" = "Alarm" }
Send-Access "MOE_GIRLS_SCHOOL" "101" "Girls Door 01" 198657 "Girls Cardreader 01"

if ($KeepFaults) {
    Write-Host "`n[!] -KeepFaults set: leaving CRITICAL states active on the Digital Twin." -ForegroundColor Yellow
    Write-Host "    Run with -ResetOnly whenever you want to clear back to green." -ForegroundColor Yellow
    exit 0
}

Start-Sleep -Seconds ($DelaySeconds + 1)

Write-Host "`n[Step 5] Restoring BOTH schools back to GREEN / NORMAL / CLOSED..." -ForegroundColor Green
Send-Power "Boys_School"
Send-Power "Girls_School"
Send-Access "MOE_BOYS_SCHOOL"  "7"   "Door 01"       199169 "Cardreader 01"
Send-Access "MOE_GIRLS_SCHOOL" "101" "Girls Door 01" 199169 "Girls Cardreader 01"

Write-Host "`n[+] Demo sequence complete! Check the Live Telemetry Stream in power_digital_twin_simulator.html." -ForegroundColor Green
