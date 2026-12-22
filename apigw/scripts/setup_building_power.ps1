<#
.SYNOPSIS
    Provision Kong Gateway Service, Routes, Rate Limiting & Key-Auth for CDE Building Vertical.
    Preserves exact raw HTTP request bodies so Standard Webhooks HMAC-SHA256 verification succeeds.
.EXAMPLE
    .\apigw\scripts\setup_building_power.ps1
#>

param(
    [string]$ApiKey = "cde-building-power-key-2026",
    [string]$KongAdminUrl = "http://localhost:8001",
    [string]$UpstreamUrl = "http://cde-building-api:8095"
)

$ErrorActionPreference = "Continue"
$ServiceName = "cde-building-power-service"
$ConsumerName = "cde-building-power-client"

Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host "  Kong Gateway Setup - CDE Building Vertical                      " -ForegroundColor Cyan
Write-Host "    Kong Admin API : $KongAdminUrl"
Write-Host "    Upstream Target: $UpstreamUrl"
Write-Host "    Consumer       : $ConsumerName"
Write-Host "    X-API-Key      : $ApiKey"
Write-Host "==================================================================" -ForegroundColor Cyan

$existingNet = docker network ls --filter "name=^cde-network$" --format "{{.Name}}"
if (-not $existingNet) {
    docker network create cde-network | Out-Null
}
$kongConnected = docker network inspect cde-network --format "{{range .Containers}}{{.Name}} {{end}}" 2>&1
if ($kongConnected -notmatch "kong-gateway") {
    docker network connect cde-network kong-gateway 2>&1 | Out-Null
}
$ErrorActionPreference = "Stop"

# 1. Service
Write-Host "`n[1/4] Configuring Kong Service ($ServiceName)..."
$serviceBody = @{
    name            = $ServiceName
    url             = $UpstreamUrl
    connect_timeout = 10000
    read_timeout    = 30000
    write_timeout   = 30000
} | ConvertTo-Json

try {
    Invoke-RestMethod -Method Patch -Uri "$KongAdminUrl/services/$ServiceName" -ContentType "application/json" -Body $serviceBody | Out-Null
    Write-Host "  [OK] Updated service '$ServiceName' -> $UpstreamUrl" -ForegroundColor Green
} catch {
    Invoke-RestMethod -Method Post -Uri "$KongAdminUrl/services" -ContentType "application/json" -Body $serviceBody | Out-Null
    Write-Host "  [OK] Created service '$ServiceName' -> $UpstreamUrl" -ForegroundColor Green
}

# 2. Routes (strip_path=false, raw body passthrough)
Write-Host "`n[2/4] Configuring Building Vertical Routes..."
$routes = @(
    @{ name = "building-power-events-route"; paths = @("/v1/power-events"); methods = @("POST", "GET", "OPTIONS") },
    @{ name = "building-sensors-route";      paths = @("/v1/sensors");      methods = @("GET", "OPTIONS") },
    @{ name = "building-datamart-route";     paths = @("/v1/datamart");     methods = @("GET", "OPTIONS") },
    @{ name = "building-kg-route";           paths = @("/v1/kg");           methods = @("GET", "OPTIONS") },
    @{ name = "building-etl-route";          paths = @("/v1/etl");          methods = @("POST", "OPTIONS") },
    @{ name = "building-proscalar-route";    paths = @("/v1/proscalar");    methods = @("POST", "GET", "OPTIONS") },
    @{ name = "building-sicc-route";         paths = @("/v1/sicc");         methods = @("POST", "GET", "OPTIONS") },
    @{ name = "building-niagara-route";      paths = @("/v1/niagara");      methods = @("POST", "GET", "OPTIONS") },
    @{ name = "building-schools-route";      paths = @("/v1/schools");      methods = @("GET", "OPTIONS") },
    @{ name = "building-hikvision-route";    paths = @("/v1/hikvision");    methods = @("POST", "GET", "OPTIONS") },
    @{ name = "building-signage-route";      paths = @("/v1/signage");      methods = @("POST", "GET", "PUT", "OPTIONS") }
)

foreach ($r in $routes) {
    $routeBody = @{
        name       = $r.name
        paths      = $r.paths
        methods    = $r.methods
        strip_path = $false
        protocols  = @("http", "https")
    } | ConvertTo-Json

    try {
        Invoke-RestMethod -Method Patch -Uri "$KongAdminUrl/routes/$($r.name)" -ContentType "application/json" -Body $routeBody | Out-Null
        Write-Host "  [OK] Updated route '$($r.name)' ($($r.paths -join ','))" -ForegroundColor Green
    } catch {
        Invoke-RestMethod -Method Post -Uri "$KongAdminUrl/services/$ServiceName/routes" -ContentType "application/json" -Body $routeBody | Out-Null
        Write-Host "  [OK] Created route '$($r.name)' ($($r.paths -join ','))" -ForegroundColor Green
    }
}

# 3. Plugins (key-auth + rate-limiting; no body mutation)
Write-Host "`n[3/4] Attaching key-auth & rate-limiting plugins..."
$keyAuthBody = @{
    name   = "key-auth"
    config = @{
        key_names        = @("X-API-Key", "x-api-key", "apikey")
        hide_credentials = $true
        key_in_header    = $true
        key_in_query     = $false
    }
} | ConvertTo-Json -Depth 4
try { Invoke-RestMethod -Method Post -Uri "$KongAdminUrl/services/$ServiceName/plugins" -ContentType "application/json" -Body $keyAuthBody | Out-Null } catch {}

$rateLimitBody = @{
    name   = "rate-limiting"
    config = @{
        minute = 600
        policy = "local"
    }
} | ConvertTo-Json -Depth 4
try { Invoke-RestMethod -Method Post -Uri "$KongAdminUrl/services/$ServiceName/plugins" -ContentType "application/json" -Body $rateLimitBody | Out-Null } catch {}

$corsBody = @{
    name   = "cors"
    config = @{
        origins            = @("*")
        methods            = @("GET", "POST", "PUT", "OPTIONS")
        headers            = @("Accept", "Authorization", "Content-Type", "X-API-Key", "x-api-key", "apikey", "X-Simulated")
        exposed_headers    = @("X-RateLimit-Remaining-Minute")
        credentials        = $false
        max_age            = 3600
        preflight_continue = $false
    }
} | ConvertTo-Json -Depth 4
try { Invoke-RestMethod -Method Post -Uri "$KongAdminUrl/services/$ServiceName/plugins" -ContentType "application/json" -Body $corsBody | Out-Null } catch {}

# 4. Consumer & Key
Write-Host "`n[4/4] Provisioning Consumer ($ConsumerName) and X-API-Key..."
try {
    Invoke-RestMethod -Method Post -Uri "$KongAdminUrl/consumers" -ContentType "application/json" -Body (@{ username = $ConsumerName } | ConvertTo-Json) | Out-Null
} catch {}
try {
    Invoke-RestMethod -Method Post -Uri "$KongAdminUrl/consumers/$ConsumerName/key-auth" -ContentType "application/json" -Body (@{ key = $ApiKey } | ConvertTo-Json) | Out-Null
} catch {}

Write-Host "`n[+] Kong Gateway ready! Proxy URL: http://localhost:8088 (Header: X-API-Key: $ApiKey)" -ForegroundColor Green
