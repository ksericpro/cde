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
BASE="http://127.0.0.1:${PORTAL_PORT}"

echo "================================================================="
echo "  Verifying CDE Master Portal (${BASE})                          "
echo "================================================================="

echo "[1/4] Checking container status..."
docker compose ps

echo "[2/4] Verifying /health endpoint..."
HEALTH_JSON="$(curl -fsS "${BASE}/health")"
echo "[+] PASS: ${HEALTH_JSON}"

echo "[3/4] Verifying Portal UI HTML..."
UI_CODE="$(curl -s -o /dev/null -w "%{http_code}" "${BASE}/")"
if [ "$UI_CODE" = "200" ]; then
  echo "[+] PASS: Portal UI returned HTTP 200."
else
  echo "[-] FAIL: Portal UI returned HTTP ${UI_CODE}."
  exit 1
fi

echo "[4/4] Verifying /api/health live probe matrix..."
curl -fsS "${BASE}/api/health?refresh=1" | python3 -c "
import sys, json
d = json.load(sys.stdin)
s = d['summary']
print(f\"[+] PASS: Probed {s['total']} services ({s['up']} up, {s['degraded']} degraded, {s['down']} offline) & {s['tunnelsUp']}/{s['tunnelsTotal']} Cloudflare tunnels in {d['durationMs']}ms\")
for sid, r in d['services'].items():
    if r['status'] == 'up':
        print(f\"    • ONLINE: {sid:20s} ({r['latencyMs']}ms) — {r['detail']}\")
"

echo "================================================================="
echo "[+] All CDE Master Portal verification checks passed!"
echo "================================================================="
