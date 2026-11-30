# CDE / `dat-shift AI` Master Portal & Service Launchpad (`portal/`)

Unified "Single Pane of Glass" command portal implementing **Section 7.1 (Items 1–3)** of the CDE Roadmap:

1. **Centralized Service Launchpad & Embedded Workspace** — Launch cards for every CDE subsystem (Kong Gateway & WAF, n8n, Mosquitto & Cedalo MQTT UI, Gold Data Mart Explorer, Data Catalogue, MinIO, PostgreSQL, BACnet Adapter, iMOPS, Grafana, Prometheus, Kibana, Elasticsearch), plus an optional **Workspace View** with multi-tab embedded iframes.
2. **Live Sub-Service Health & Heartbeat Matrix** — Concurrent server-side HTTP, TCP, and MQTT WebSocket (`HTTP 101`) probes from inside `cde-network` (with `host.docker.internal` fallback) plus public Cloudflare Tunnel reachability checks.
3. **Environment-Aware URL Switching (`Local` | `LAN` | `Cloudflare`)** — Auto-detects the browser's current host and lets operators switch all links between `localhost:<port>`, `<LAN_IP>:<port>`, and `https://isems-office-cde*.somesolutions.xyz` in one click.
4. **Logto SSO / RBAC Ready (Phase 2)** — Includes auth/role hooks (`LOGTO_ENDPOINT`) ready for upcoming Logto OIDC integration.

---

## Port & Endpoints

| Endpoint | Default URL | Description |
| :--- | :--- | :--- |
| **Portal Web UI** | `http://localhost:8888` | Launchpad, Workspace (Embed), and Health Matrix |
| **Health API** | `http://localhost:8888/api/health` | JSON heartbeat matrix for all 16 services + 3 Cloudflare tunnels |
| **Config API** | `http://localhost:8888/api/config` | Service catalog and active environment configuration |
| **Liveness Probe** | `http://localhost:8888/health` | Container healthcheck endpoint |

---

## Quick Start

1. **(Optional) Customize LAN IP or Cloudflare URLs:**
   ```bash
   cd /opt/cde/portal
   cp .env.example .env
   ```

2. **Build & launch:**
   - **Linux / macOS:**
     ```bash
     chmod +x scripts/deploy_portal.sh scripts/verify_portal.sh
     ./scripts/deploy_portal.sh
     ```
   - **Windows (PowerShell):**
     ```powershell
     .\scripts\deploy_portal.ps1
     ```

3. **Verify:**
   - **Linux / macOS:** `./scripts/verify_portal.sh`
   - **Windows (PowerShell):** `.\scripts\verify_portal.ps1`

---

## Optional Cloudflare Tunnel Setup

To expose the Master Portal remotely, add a Public Hostname in Cloudflare Zero Trust pointing to `http://localhost:8888` (or `http://cde-portal:8888` if `cloudflared` runs inside `cde-network`):

- **Recommended:** Protect the Portal hostname with **Cloudflare Access** until Phase 2 (**Logto OIDC SSO**) is enabled.
- When accessed via a public domain, the Portal automatically defaults the URL switcher to **Cloudflare** mode and flags LAN-only tools (`Kong Manager`, `MinIO`, `Grafana`, `Kibana`) with an `Internal / LAN Only` badge.

---

## Notes on Embedded Workspace (`iframe`)
- **n8n (`:5678`):** Already configured with `SameSite=None; Secure`; accept the local self-signed SSL cert once in a browser tab if embedding locally.
- **Grafana (`:3000`):** To embed Grafana inside the Workspace tab, set `GF_SECURITY_ALLOW_EMBEDDING=true` in `grafana/docker-compose.yml` / `.env`.
- Any service can always be popped out via **Open in New Tab ↗**.
