<#
.SYNOPSIS
    Provision Mosquitto Dynamic Security Roles & Clients for CDE Building Vertical.
    Topic Pattern: schools/+/power/+/events (QoS 1)
.EXAMPLE
    .\MQ\scripts\setup_building_power_acl.ps1
#>

param(
    [string]$PubUser = "school-power-pub",
    [string]$PubPass = "PowerPub!2026",
    [string]$SubUser = "cde-building-sub",
    [string]$SubPass = "BuildingSub!2026",
    [string]$DtSubUser = "dt-power-sub",
    [string]$DtSubPass = "DtPowerSub!2026",
    [string]$TopicPattern = "schools/+/power/#",
    [string]$AccessTopicPattern = "schools/+/access/#",
    [string]$SignageTopicPattern = "signage/#",
    [string]$EventsTopicPattern = "schools/+/power/+/events",
    [string]$MqttAdminUser = "",
    [string]$MqttAdminPassword = ""
)

$ErrorActionPreference = "Continue"

# Auto-load MQ\.env when admin credentials are not explicitly passed
$mqDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$envFile = Join-Path $mqDir ".env"
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $idx = $line.IndexOf("=")
            $k = $line.Substring(0, $idx).Trim()
            $v = $line.Substring($idx + 1).Trim().Trim('"').Trim("'")
            if ($k -eq "MQTT_ADMIN_USER" -and -not $MqttAdminUser) { $MqttAdminUser = $v }
            if ($k -eq "MQTT_ADMIN_PASSWORD" -and -not $MqttAdminPassword) { $MqttAdminPassword = $v }
        }
    }
}
if (-not $MqttAdminUser) { $MqttAdminUser = "cedalo" }
if (-not $MqttAdminPassword) { $MqttAdminPassword = "cdepassword123" }

function Invoke-Dynsec {
    param([string[]]$DynArgs)
    docker exec cde-mosquitto mosquitto_ctrl -h localhost -p 1883 -u $MqttAdminUser -P $MqttAdminPassword dynsec @DynArgs
}

$authCheck = (Invoke-Dynsec @("listRoles") 2>&1) | Out-String
if ($authCheck -match "Not authorized") {
    Write-Host "[ERROR] Mosquitto rejected admin user '$MqttAdminUser' (Not authorized)." -ForegroundColor Red
    Write-Host "Fix: Run .\MQ\scripts\deploy_mq.ps1 -ResetSecurity first to sync dynamic-security.json with MQ\.env." -ForegroundColor Yellow
    exit 1
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Mosquitto Dynamic Security - CDE Building Power Vertical       " -ForegroundColor Cyan
Write-Host "    Topic Pattern : $TopicPattern"
Write-Host "    Publisher     : $PubUser (schools/+/power/#)"
Write-Host "    CDE Sub       : $SubUser ($EventsTopicPattern)"
Write-Host "    Digital Twin  : $DtSubUser ($TopicPattern, read-only)"
Write-Host "=================================================================" -ForegroundColor Cyan

Write-Host "`n[1/5] Creating Publisher role & client ($PubUser)..."
Invoke-Dynsec @("createRole", "role-building-power-pub") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-building-power-pub", "publishClientSend", $TopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-building-power-pub", "publishClientSend", $AccessTopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-building-power-pub", "publishClientSend", $SignageTopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-building-power-pub", "publishClientSend", $EventsTopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("createClient", $PubUser, "-p", $PubPass) 2>$null | Out-Null
Invoke-Dynsec @("setClientPassword", $PubUser, $PubPass) 2>$null | Out-Null
Invoke-Dynsec @("addClientRole", $PubUser, "role-building-power-pub") 2>$null | Out-Null

Write-Host "[2/5] Creating CDE Subscriber role & client ($SubUser)..."
Invoke-Dynsec @("createRole", "role-building-power-sub") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-building-power-sub", "subscribePattern", $EventsTopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("createClient", $SubUser, "-p", $SubPass) 2>$null | Out-Null
Invoke-Dynsec @("setClientPassword", $SubUser, $SubPass) 2>$null | Out-Null
Invoke-Dynsec @("addClientRole", $SubUser, "role-building-power-sub") 2>$null | Out-Null

Write-Host "[3/5] Creating Digital Twin read-only Subscriber role & client ($DtSubUser)..."
Invoke-Dynsec @("createRole", "role-dt-power-sub") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-dt-power-sub", "subscribePattern", $TopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-dt-power-sub", "subscribePattern", $AccessTopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-dt-power-sub", "subscribePattern", $SignageTopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("createClient", $DtSubUser, "-p", $DtSubPass) 2>$null | Out-Null
Invoke-Dynsec @("setClientPassword", $DtSubUser, $DtSubPass) 2>$null | Out-Null
Invoke-Dynsec @("addClientRole", $DtSubUser, "role-dt-power-sub") 2>$null | Out-Null

Write-Host "`n[4/5] Verifying Roles:"
Invoke-Dynsec @("getRole", "role-building-power-pub")
Invoke-Dynsec @("getRole", "role-building-power-sub")
Invoke-Dynsec @("getRole", "role-dt-power-sub")

Write-Host "`n[5/5] Verifying Clients:"
Invoke-Dynsec @("getClient", $PubUser)
Invoke-Dynsec @("getClient", $SubUser)
Invoke-Dynsec @("getClient", $DtSubUser)

Write-Host "`n[+] Done! Re-run .\building\scripts\deploy_building.ps1 -EnableMqtt to activate live MQTT ingestion & DT publishing." -ForegroundColor Green
