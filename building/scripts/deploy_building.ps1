<#
.SYNOPSIS
    Deploy CDE Building Vertical API (`cde-building-api`) connected to live PostgreSQL, MinIO, Redis & MQTT.
.EXAMPLE
    .\building\scripts\deploy_building.ps1
    .\building\scripts\deploy_building.ps1 -EnableMqtt
#>

param(
    [switch]$EnableMqtt,
    [string]$DatabaseName = "cde_datamart",
    [string]$PostgresUser = "cdeadmin"
)

$ErrorActionPreference = "Continue"
$ProjectRoot = (Resolve-Path "$PSScriptRoot\..\..").Path

Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host "  CDE Building Vertical - Phase 2 Live Datamart Deployment        " -ForegroundColor Cyan
Write-Host "==================================================================" -ForegroundColor Cyan

# 1. Ensure shared cde-network exists and Datamart stack (Postgres + MinIO) is running
Write-Host "`n[1/5] Ensuring cde-network and Datamart stack (cde-datamart-db, cde-minio) are up..."
$existingNet = docker network ls --filter "name=^cde-network$" --format "{{.Name}}"
if (-not $existingNet) {
    docker network create cde-network | Out-Null
}
docker compose -f "$ProjectRoot\datamart\docker-compose.yml" up -d datamart-db minio
if ($LASTEXITCODE -ne 0) { throw "Failed to start datamart-db / minio." }

Write-Host "Waiting for cde-datamart-db to become ready..."
$dbReady = $false
for ($i = 1; $i -le 20; $i++) {
    docker exec cde-datamart-db pg_isready -U $PostgresUser -d $DatabaseName 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) {
        $dbReady = $true
        break
    }
    Start-Sleep -Seconds 1
}
if (-not $dbReady) { throw "cde-datamart-db did not become ready in time." }

# 2. Apply 5-schema Building Vertical DDL (ontology, kg, raw, silver, smart_building)
Write-Host "`n[2/5] Applying PostgreSQL DDL (ontology, kg, raw, silver, smart_building)..."
Get-Content "$ProjectRoot\building\db\schema.sql" -Raw | docker exec -i cde-datamart-db psql -v ON_ERROR_STOP=1 -U $PostgresUser -d $DatabaseName
if ($LASTEXITCODE -ne 0) { throw "Failed to apply building/db/schema.sql." }

# 3. Build & start cde-building-api container on cde-network
Write-Host "`n[3/5] Building and starting cde-building-api (:8095)..."
if ($EnableMqtt) {
    $env:MQTT_ENABLED = "true"
    $env:MQTT_PUBLISH_ENABLED = "true"
}
docker compose -f "$ProjectRoot\building\docker-compose.yml" up -d --build
if ($LASTEXITCODE -ne 0) { throw "Failed to build/start cde-building-api." }

# 4. Wait for health endpoint
Write-Host "`n[4/5] Waiting for http://localhost:8095/health..."
$healthy = $false
for ($i = 1; $i -le 30; $i++) {
    try {
        $resp = Invoke-RestMethod -Uri "http://localhost:8095/health" -TimeoutSec 2
        if ($resp.status -eq "ok") {
            Write-Host "  [OK] Health: $($resp | ConvertTo-Json -Compress)" -ForegroundColor Green
            $healthy = $true
            break
        }
    } catch {
        Start-Sleep -Seconds 1
    }
}
if (-not $healthy) {
    Write-Host "  [WARN] Health check timed out; inspect logs with: docker logs cde-building-api" -ForegroundColor Yellow
}

# 5. Verify synced Ontology & Knowledge Graph row counts in PostgreSQL
Write-Host "`n[5/5] Verifying Ontology & Knowledge Graph tables in cde-datamart-db..."
$verifySql = @"
SELECT 'ontology.brick_entity_mapping' AS table_name, COUNT(*) AS row_count FROM ontology.brick_entity_mapping
UNION ALL SELECT 'kg.nodes', COUNT(*) FROM kg.nodes
UNION ALL SELECT 'kg.edges', COUNT(*) FROM kg.edges
UNION ALL SELECT 'raw.power_events', COUNT(*) FROM raw.power_events
UNION ALL SELECT 'silver.fact_power_events', COUNT(*) FROM silver.fact_power_events
UNION ALL SELECT 'smart_building.gold_building_telemetry_rollups', COUNT(*) FROM smart_building.gold_building_telemetry_rollups;
"@
$verifySql | docker exec -i cde-datamart-db psql -U $PostgresUser -d $DatabaseName

Write-Host "`n[+] Deployment complete! Swagger UI: http://localhost:8095/docs" -ForegroundColor Green
