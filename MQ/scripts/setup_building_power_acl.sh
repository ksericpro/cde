#!/usr/bin/env bash
# =============================================================================
# Provision Mosquitto Dynamic Security Roles & Clients for CDE Building Vertical
# Topic Pattern: schools/+/power/+/events (QoS 1)
#
# Creates:
#   1. Role 'role-building-power-pub' + Client 'school-power-pub'  (publish only)
#   2. Role 'role-building-power-sub' + Client 'cde-building-sub'  (subscribe only)
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MQ_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

PUB_USER="${1:-school-power-pub}"
PUB_PASS="${2:-PowerPub!2026}"
SUB_USER="${3:-cde-building-sub}"
SUB_PASS="${4:-BuildingSub!2026}"
TOPIC_PATTERN="${5:-schools/+/power/#}"
ACCESS_TOPIC_PATTERN="schools/+/access/#"
SIGNAGE_TOPIC_PATTERN="signage/#"
EVENTS_TOPIC_PATTERN="schools/+/power/+/events"
DT_SUB_USER="${6:-dt-power-sub}"
DT_SUB_PASS="${7:-DtPowerSub!2026}"

if [ -f "$MQ_DIR/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    source "$MQ_DIR/.env"
    set +a
elif [ -f "$MQ_DIR/.env.example" ]; then
    set -a
    # shellcheck disable=SC1091
    source "$MQ_DIR/.env.example"
    set +a
fi

MQTT_ADMIN_USER="${MQTT_ADMIN_USER:-cedalo}"
MQTT_ADMIN_PASSWORD="${MQTT_ADMIN_PASSWORD:-cdepassword123}"

dynsec() {
    docker exec cde-mosquitto mosquitto_ctrl -h localhost -p 1883 \
        -u "$MQTT_ADMIN_USER" -P "$MQTT_ADMIN_PASSWORD" dynsec "$@"
}

echo "================================================================="
echo "  Mosquitto Dynamic Security — CDE Building Power Vertical"
echo "    Topic Pattern : $TOPIC_PATTERN"
echo "    Publisher     : $PUB_USER ($TOPIC_PATTERN)"
echo "    CDE Sub       : $SUB_USER ($EVENTS_TOPIC_PATTERN)"
echo "    Digital Twin  : $DT_SUB_USER ($TOPIC_PATTERN, read-only)"
echo "================================================================="

echo -e "\n[1/5] Creating Publisher role & client ($PUB_USER)..."
dynsec createRole role-building-power-pub 2>/dev/null || true
dynsec addRoleACL role-building-power-pub publishClientSend "$TOPIC_PATTERN" allow 2>/dev/null || true
dynsec addRoleACL role-building-power-pub publishClientSend "$ACCESS_TOPIC_PATTERN" allow 2>/dev/null || true
dynsec addRoleACL role-building-power-pub publishClientSend "$SIGNAGE_TOPIC_PATTERN" allow 2>/dev/null || true
dynsec addRoleACL role-building-power-pub publishClientSend "$EVENTS_TOPIC_PATTERN" allow 2>/dev/null || true
dynsec createClient "$PUB_USER" -p "$PUB_PASS" 2>/dev/null || true
dynsec setClientPassword "$PUB_USER" "$PUB_PASS" 2>/dev/null || true
dynsec addClientRole "$PUB_USER" role-building-power-pub 2>/dev/null || true

echo "[2/5] Creating CDE Subscriber role & client ($SUB_USER)..."
dynsec createRole role-building-power-sub 2>/dev/null || true
dynsec addRoleACL role-building-power-sub subscribePattern "$EVENTS_TOPIC_PATTERN" allow 2>/dev/null || true
dynsec createClient "$SUB_USER" -p "$SUB_PASS" 2>/dev/null || true
dynsec setClientPassword "$SUB_USER" "$SUB_PASS" 2>/dev/null || true
dynsec addClientRole "$SUB_USER" role-building-power-sub 2>/dev/null || true

echo "[3/5] Creating Digital Twin read-only Subscriber role & client ($DT_SUB_USER)..."
dynsec createRole role-dt-power-sub 2>/dev/null || true
dynsec addRoleACL role-dt-power-sub subscribePattern "$TOPIC_PATTERN" allow 2>/dev/null || true
dynsec addRoleACL role-dt-power-sub subscribePattern "$ACCESS_TOPIC_PATTERN" allow 2>/dev/null || true
dynsec addRoleACL role-dt-power-sub subscribePattern "$SIGNAGE_TOPIC_PATTERN" allow 2>/dev/null || true
dynsec createClient "$DT_SUB_USER" -p "$DT_SUB_PASS" 2>/dev/null || true
dynsec setClientPassword "$DT_SUB_USER" "$DT_SUB_PASS" 2>/dev/null || true
dynsec addClientRole "$DT_SUB_USER" role-dt-power-sub 2>/dev/null || true

echo "[4/5] Verifying Roles:"
dynsec getRole role-building-power-pub
dynsec getRole role-building-power-sub
dynsec getRole role-dt-power-sub

echo "[5/5] Verifying Clients:"
dynsec getClient "$PUB_USER"
dynsec getClient "$SUB_USER"
dynsec getClient "$DT_SUB_USER"

echo -e "\n[+] Ready! Test live MQTT publish into CDE Building Vertical:"
echo "    docker exec cde-mosquitto mosquitto_pub -h localhost -p 1883 -u $PUB_USER -P '$PUB_PASS' -q 1 \\"
echo "      -t 'schools/SCH042/power/SENSOR-DB1-017/events' \\"
echo "      -m '{\"specversion\":\"1.0\",\"id\":\"evt-mqtt-0001\",\"source\":\"//iot-platform/schools/SCH042\",\"type\":\"sg.cde.power.alert.raised.v1\",\"subject\":\"SENSOR-DB1-017\",\"time\":\"2026-12-02T07:00:00Z\",\"datacontenttype\":\"application/json\",\"data\":{\"sensor_id\":\"SENSOR-DB1-017\",\"school_id\":\"SCH042\",\"power_status\":\"OFF\",\"alert_type\":\"POWER_LOSS\",\"severity\":\"HIGH\",\"measurements\":{\"voltage_v\":0.0},\"simulated\":true}}'"
