#!/usr/bin/env bash
# =============================================================================
#  deploy_portal.sh — Build and launch CDE / dat-shift AI Master Portal
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORTAL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PORTAL_DIR"

echo "================================================================="
echo "  Deploying CDE / dat-shift AI Master Portal & Launchpad         "
echo "  Directory: $PORTAL_DIR                                         "
echo "================================================================="

if [ ! -f ".env" ]; then
  echo "[*] .env file not found. Copying from .env.example..."
  cp .env.example .env
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

PORTAL_PORT="${PORTAL_PORT:-8888}"
LOGTO_PORT="${LOGTO_PORT:-3001}"
LOGTO_ADMIN_PORT="${LOGTO_ADMIN_PORT:-3002}"

if ! docker network inspect cde-network >/dev/null 2>&1; then
  echo "[+] Creating external Docker network 'cde-network'..."
  docker network create cde-network >/dev/null
else
  echo "[+] Docker network 'cde-network' already exists."
fi

echo "[+] Building and starting Logto + cde-portal via docker compose..."
docker compose up -d --build

echo ""
echo "[+] CDE Master Portal & Logto SSO stack deployed successfully!"
echo "    - Portal Web UI:       http://localhost:${PORTAL_PORT}"
echo "    - Portal Login Page:   http://localhost:${PORTAL_PORT}/login"
echo "    - Logto Admin Console: http://localhost:${LOGTO_ADMIN_PORT}"
echo "    - Logto OIDC Core:     http://localhost:${LOGTO_PORT}/oidc/.well-known/openid-configuration"
echo "    - Health Matrix API:   http://localhost:${PORTAL_PORT}/api/health"
