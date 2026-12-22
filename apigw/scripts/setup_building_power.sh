#!/usr/bin/env bash
# ==============================================================================
# Provision Kong Gateway Service, Routes, Rate Limiting & Key-Auth for
# CDE Building Vertical (`cde-building-api :8095`)
#
# NOTE: No body-mutating plugins are attached so Standard Webhooks HMAC-SHA256
# raw-byte signature verification passes transparently through Kong!
#
# Usage:
#   ./apigw/scripts/setup_building_power.sh [API_KEY] [KONG_ADMIN_URL] [UPSTREAM_URL]
# ==============================================================================
set -euo pipefail

API_KEY="${1:-cde-building-power-key-2026}"
ADMIN_URL="${2:-http://localhost:8001}"
UPSTREAM_URL="${3:-http://cde-building-api:8095}"

SERVICE_NAME="cde-building-power-service"
CONSUMER_NAME="cde-building-power-client"

echo "=================================================================="
echo "  Kong Gateway Setup — CDE Building Vertical"
echo "    Kong Admin API : $ADMIN_URL"
echo "    Upstream Target: $UPSTREAM_URL"
echo "    Consumer       : $CONSUMER_NAME"
echo "    X-API-Key      : $API_KEY"
echo "=================================================================="

docker network create cde-network >/dev/null 2>&1 || true
docker network connect cde-network kong-gateway >/dev/null 2>&1 || true

# 1. Create or update Kong Service
echo -e "\n[1/4] Configuring Kong Service ($SERVICE_NAME)..."
STATUS=$(curl -s -o /dev/null -w "%{http_code}" "$ADMIN_URL/services/$SERVICE_NAME" || true)
if [ "$STATUS" -eq 200 ]; then
    curl -sf -X PATCH "$ADMIN_URL/services/$SERVICE_NAME" \
        -H "Content-Type: application/json" \
        -d "{\"url\":\"$UPSTREAM_URL\",\"connect_timeout\":10000,\"read_timeout\":30000,\"write_timeout\":30000}" >/dev/null
    echo "  [OK] Updated service '$SERVICE_NAME' -> $UPSTREAM_URL"
else
    curl -sf -X POST "$ADMIN_URL/services" \
        -H "Content-Type: application/json" \
        -d "{\"name\":\"$SERVICE_NAME\",\"url\":\"$UPSTREAM_URL\",\"connect_timeout\":10000,\"read_timeout\":30000,\"write_timeout\":30000}" >/dev/null
    echo "  [OK] Created service '$SERVICE_NAME' -> $UPSTREAM_URL"
fi

# 2. Configure Routes (strip_path=false, raw body passthrough)
echo -e "\n[2/4] Configuring Building Vertical Routes..."
configure_route() {
    local ROUTE_NAME="$1"
    local PATH_STR="$2"
    local METHODS_JSON="$3"

    STATUS=$(curl -s -o /dev/null -w "%{http_code}" "$ADMIN_URL/routes/$ROUTE_NAME" || true)
    if [ "$STATUS" -eq 200 ]; then
        curl -sf -X PATCH "$ADMIN_URL/routes/$ROUTE_NAME" \
            -H "Content-Type: application/json" \
            -d "{\"paths\":[\"$PATH_STR\"],\"methods\":$METHODS_JSON,\"strip_path\":false,\"protocols\":[\"http\",\"https\"]}" >/dev/null
        echo "  [OK] Updated route '$ROUTE_NAME' ($PATH_STR)"
    else
        curl -sf -X POST "$ADMIN_URL/services/$SERVICE_NAME/routes" \
            -H "Content-Type: application/json" \
            -d "{\"name\":\"$ROUTE_NAME\",\"paths\":[\"$PATH_STR\"],\"methods\":$METHODS_JSON,\"strip_path\":false,\"protocols\":[\"http\",\"https\"]}" >/dev/null
        echo "  [OK] Created route '$ROUTE_NAME' ($PATH_STR)"
    fi
}

configure_route "building-power-events-route" "/v1/power-events" '["POST","GET","OPTIONS"]'
configure_route "building-sensors-route"      "/v1/sensors"      '["GET","OPTIONS"]'
configure_route "building-datamart-route"     "/v1/datamart"     '["GET","OPTIONS"]'
configure_route "building-kg-route"           "/v1/kg"           '["GET","OPTIONS"]'
configure_route "building-etl-route"          "/v1/etl"          '["POST","OPTIONS"]'
configure_route "building-proscalar-route"    "/v1/proscalar"    '["POST","GET","OPTIONS"]'
configure_route "building-sicc-route"         "/v1/sicc"         '["POST","GET","OPTIONS"]'
configure_route "building-niagara-route"      "/v1/niagara"      '["POST","GET","OPTIONS"]'
configure_route "building-schools-route"      "/v1/schools"      '["GET","OPTIONS"]'
configure_route "building-hikvision-route"    "/v1/hikvision"    '["POST","GET","OPTIONS"]'
configure_route "building-signage-route"      "/v1/signage"      '["POST","GET","PUT","OPTIONS"]'

# 3. Attach Perimeter Security & Rate-Limiting Plugins (no body transformation)
echo -e "\n[3/4] Attaching key-auth & rate-limiting plugins..."
curl -s -X POST "$ADMIN_URL/services/$SERVICE_NAME/plugins" \
    -H "Content-Type: application/json" \
    -d '{"name":"key-auth","config":{"key_names":["X-API-Key","x-api-key","apikey"],"hide_credentials":true,"key_in_header":true,"key_in_query":false}}' >/dev/null || true

curl -s -X POST "$ADMIN_URL/services/$SERVICE_NAME/plugins" \
    -H "Content-Type: application/json" \
    -d '{"name":"rate-limiting","config":{"minute":600,"policy":"local"}}' >/dev/null || true

curl -s -X POST "$ADMIN_URL/services/$SERVICE_NAME/plugins" \
    -H "Content-Type: application/json" \
    -d '{"name":"cors","config":{"origins":["*"],"methods":["GET","POST","PUT","OPTIONS"],"headers":["Accept","Authorization","Content-Type","X-API-Key","x-api-key","apikey","X-Simulated"],"exposed_headers":["X-RateLimit-Remaining-Minute"],"credentials":false,"max_age":3600,"preflight_continue":false}}' >/dev/null || true

# 4. Provision Consumer & API Key
echo -e "\n[4/4] Provisioning Consumer ($CONSUMER_NAME) and X-API-Key..."
curl -s -X POST "$ADMIN_URL/consumers" \
    -H "Content-Type: application/json" \
    -d "{\"username\":\"$CONSUMER_NAME\"}" >/dev/null || true

curl -s -X POST "$ADMIN_URL/consumers/$CONSUMER_NAME/key-auth" \
    -H "Content-Type: application/json" \
    -d "{\"key\":\"$API_KEY\"}" >/dev/null || true

echo -e "\n[+] Kong Gateway ready! Proxy URL: http://localhost:8088 (Header: X-API-Key: $API_KEY)"
