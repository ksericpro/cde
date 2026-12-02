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
    [string]$TopicPattern = "schools/+/power/+/events",
    [string]$MqttAdminUser = "cedalo",
    [string]$MqttAdminPassword = "cdepassword123"
)

$ErrorActionPreference = "Continue"

function Invoke-Dynsec {
    param([string[]]$DynArgs)
    docker exec cde-mosquitto mosquitto_ctrl -h localhost -p 1883 -u $MqttAdminUser -P $MqttAdminPassword dynsec @DynArgs
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Mosquitto Dynamic Security - CDE Building Power Vertical       " -ForegroundColor Cyan
Write-Host "    Topic Pattern : $TopicPattern"
Write-Host "    Publisher     : $PubUser"
Write-Host "    Subscriber    : $SubUser"
Write-Host "=================================================================" -ForegroundColor Cyan

Write-Host "`n[1/4] Creating Publisher role & client ($PubUser)..."
Invoke-Dynsec @("createRole", "role-building-power-pub") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-building-power-pub", "publishClientSend", $TopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("createClient", $PubUser, "-p", $PubPass) 2>$null | Out-Null
Invoke-Dynsec @("setClientPassword", $PubUser, $PubPass) 2>$null | Out-Null
Invoke-Dynsec @("addClientRole", $PubUser, "role-building-power-pub") 2>$null | Out-Null

Write-Host "[2/4] Creating Subscriber role & client ($SubUser)..."
Invoke-Dynsec @("createRole", "role-building-power-sub") 2>$null | Out-Null
Invoke-Dynsec @("addRoleACL", "role-building-power-sub", "subscribePattern", $TopicPattern, "allow") 2>$null | Out-Null
Invoke-Dynsec @("createClient", $SubUser, "-p", $SubPass) 2>$null | Out-Null
Invoke-Dynsec @("setClientPassword", $SubUser, $SubPass) 2>$null | Out-Null
Invoke-Dynsec @("addClientRole", $SubUser, "role-building-power-sub") 2>$null | Out-Null

Write-Host "`n[3/4] Verifying Roles:"
Invoke-Dynsec @("getRole", "role-building-power-pub")
Invoke-Dynsec @("getRole", "role-building-power-sub")

Write-Host "`n[4/4] Verifying Clients:"
Invoke-Dynsec @("getClient", $PubUser)
Invoke-Dynsec @("getClient", $SubUser)

Write-Host "`n[+] Done! Re-run .\building\scripts\deploy_building.ps1 -EnableMqtt to activate live MQTT ingestion." -ForegroundColor Green
