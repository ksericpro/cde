#!/usr/bin/env bash
# =============================================================================
#  verify_portal.sh — Verify CDE Master Portal UI, Config API, and Health Probes
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORTAL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PORTAL_DIR"

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

PORTAL_PORT="${PORTAL_PORT:-8888}"
LOGTO_PORT="${LOGTO_PORT:-3001}"
LOGTO_ADMIN_PORT="${LOGTO_ADMIN_PORT:-3002}"
BASE="http://127.0.0.1:${PORTAL_PORT}"

echo "================================================================="
echo "  Verifying CDE Master Portal & Logto SSO (${BASE})              "
echo "================================================================="

echo "[1/6] Checking container status..."
docker compose ps

echo "[2/6] Verifying Portal /health & /login endpoints..."
HEALTH_JSON="$(curl -fsS "${BASE}/health")"
echo "[+] PASS: ${HEALTH_JSON}"
LOGIN_CODE="$(curl -s -o /dev/null -w "%{http_code}" "${BASE}/login")"
if [ "$LOGIN_CODE" = "200" ]; then
  echo "[+] PASS: Portal /login page returned HTTP 200."
else
  echo "[-] FAIL: Portal /login returned HTTP ${LOGIN_CODE}."
  exit 1
fi

echo "[3/6] Verifying Logto OIDC Discovery on :${LOGTO_PORT}..."
OIDC_ISSUER="$(curl -fsS "http://127.0.0.1:${LOGTO_PORT}/oidc/.well-known/openid-configuration" | python3 -c "import sys,json; print(json.load(sys.stdin)['issuer'])")"
echo "[+] PASS: Logto OIDC issuer ready -> ${OIDC_ISSUER}"

echo "[4/6] Verifying Logto Admin Console on :${LOGTO_ADMIN_PORT}..."
LOGTO_UI_CODE="$(curl -s -L -o /dev/null -w "%{http_code}" "http://127.0.0.1:${LOGTO_ADMIN_PORT}/")"
if [ "$LOGTO_UI_CODE" = "200" ]; then
  echo "[+] PASS: Logto Admin Console returned HTTP 200."
else
  echo "[-] FAIL: Logto Admin Console returned HTTP ${LOGTO_UI_CODE}."
  exit 1
fi

echo "[5/6] Verifying Portal UI HTML..."
UI_CODE="$(curl -s -o /dev/null -w "%{http_code}" "${BASE}/")"
if [ "$UI_CODE" = "200" ] || [ "$UI_CODE" = "302" ]; then
  echo "[+] PASS: Portal UI returned HTTP ${UI_CODE} (200 = setup mode, 302 = Logto SSO enforced)."
else
  echo "[-] FAIL: Portal UI returned HTTP ${UI_CODE}."
  exit 1
fi

echo "[6/6] Verifying /api/health live probe matrix..."
HEALTH_CODE="$(curl -s -o /tmp/cde_portal_health.json -w "%{http_code}" "${BASE}/api/health?refresh=1")"
if [ "$HEALTH_CODE" = "401" ]; then
  echo "[+] PASS: /api/health is protected by Logto SSO (HTTP 401 when unauthenticated)."
elif [ "$HEALTH_CODE" = "200" ]; then
  python3 -c "
import json
d = json.load(open('/tmp/cde_portal_health.json'))
s = d['summary']
print(f\"[+] PASS: Probed {s['total']} services ({s['up']} up, {s['degraded']} degraded, {s['down']} offline) & {s['tunnelsUp']}/{s['tunnelsTotal']} Cloudflare tunnels in {d['durationMs']}ms\")
for sid, r in d['services'].items():
    if r['status'] == 'up':
        print(f\"    • ONLINE: {sid:20s} ({r['latencyMs']}ms) — {r['detail']}\")
"
else
  echo "[-] FAIL: /api/health returned HTTP ${HEALTH_CODE}."
  exit 1
fi
rm -f /tmp/cde_portal_health.json

echo "================================================================="
echo "[+] All CDE Master Portal verification checks passed!"
echo "================================================================="
