#!/usr/bin/env bash
# ==============================================================================
# Deploy CDE Building Vertical API (`cde-building-api`) connected to live
# PostgreSQL (`cde-datamart-db`), MinIO (`cde-minio`), Redis & Mosquitto.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
POSTGRES_USER="${POSTGRES_USER:-cdeadmin}"
DATABASE_NAME="${DATABASE_NAME:-cde_datamart}"

for arg in "$@"; do
    case "$arg" in
        --enable-mqtt)
            export MQTT_ENABLED=true
            export MQTT_PUBLISH_ENABLED=true
            ;;
    esac
done

echo "=================================================================="
echo "  CDE Building Vertical - Phase 2 Live Datamart Deployment        "
echo "=================================================================="

echo -e "\n[1/5] Ensuring cde-network and Datamart stack (cde-datamart-db, cde-minio) are up..."
docker network create cde-network >/dev/null 2>&1 || true
docker compose -f "$PROJECT_ROOT/datamart/docker-compose.yml" up -d datamart-db minio

for _ in {1..20}; do
    if docker exec cde-datamart-db pg_isready -U "$POSTGRES_USER" -d "$DATABASE_NAME" >/dev/null 2>&1; then
        break
    fi
    sleep 1
done

echo -e "\n[2/5] Applying PostgreSQL DDL (ontology, kg, raw, silver, smart_building)..."
docker exec -i cde-datamart-db psql -U "$POSTGRES_USER" -d "$DATABASE_NAME" < "$PROJECT_ROOT/building/db/schema.sql"

echo -e "\n[3/5] Building and starting cde-building-api (:8095)..."
docker compose -f "$PROJECT_ROOT/building/docker-compose.yml" up -d --build

echo -e "\n[4/5] Waiting for http://localhost:8095/health..."
for _ in {1..30}; do
    if curl -sf http://localhost:8095/health; then
        echo ""
        break
    fi
    sleep 1
done

echo -e "\n[5/5] Verifying Ontology & Knowledge Graph tables in cde-datamart-db..."
docker exec -i cde-datamart-db psql -U "$POSTGRES_USER" -d "$DATABASE_NAME" <<'SQL'
SELECT 'ontology.brick_entity_mapping' AS table_name, COUNT(*) AS row_count FROM ontology.brick_entity_mapping
UNION ALL SELECT 'kg.nodes', COUNT(*) FROM kg.nodes
UNION ALL SELECT 'kg.edges', COUNT(*) FROM kg.edges
UNION ALL SELECT 'raw.power_events', COUNT(*) FROM raw.power_events
UNION ALL SELECT 'silver.fact_power_events', COUNT(*) FROM silver.fact_power_events
UNION ALL SELECT 'smart_building.gold_building_telemetry_rollups', COUNT(*) FROM smart_building.gold_building_telemetry_rollups;
SQL

echo -e "\n[+] Deployment complete! Swagger UI: http://localhost:8095/docs"
