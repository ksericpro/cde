# CDE / `dat-shift AI` Master Portal + Logto SSO (`portal/`)

Unified "Single Pane of Glass" command portal (**Go 1.23** zero-dependency backend + Logto OIDC SSO) implementing **all 4 items of Section 7.1**:

1. **Centralized Service Launchpad & Embedded Workspace** — Covers Identity & SSO (Logto), Message Queue (Mosquitto + Cedalo), Medallion Data Lakehouse (Bronze → Silver → Gold), Kong Gateway & WAF, n8n, Edge/iMOPS, and Observability (Grafana / ELK), with optional multi-tab iframe embedding.
2. **Live Sub-Service Health & Heartbeat Matrix** — Concurrent server-side HTTP, TCP, and MQTT WebSocket (`HTTP 101`) probes from inside `cde-network` + live Cloudflare Tunnel checks.
3. **Environment-Aware URL Switching (`Local` | `LAN` | `Cloudflare`)** — Auto-detects host and toggles all links between `localhost:<port>`, `<LAN_IP>:<port>`, and `https://isems-office-cde*.somesolutions.xyz`.
4. **Unified SSO & RBAC via Self-Hosted Logto (OIDC / OAuth 2.0)** — Includes `cde-logto` + `cde-logto-db` (`postgres:16-alpine`) and built-in OIDC Authorization Code + PKCE (`S256`) sign-in and role-based service filtering (`ADMIN`, `SENIOR_ENGINEER`, `OPERATOR`, `FIELD_RESPONDER`, `EXTERNAL_PARTNER`).

---

## Port & Endpoints

| Service | Container | Host Port | Local URL | Purpose |
| :--- | :--- | :---: | :--- | :--- |
| **CDE Master Portal** | `cde-portal` | `8888` | `http://localhost:8888` | Launchpad, Workspace (Embed), Health Matrix, `/login` |
| **Logto OIDC Core** | `cde-logto` | `3001` | `http://localhost:3001/oidc/.well-known/openid-configuration` | OIDC Issuer, Sign-In Experience, Token & UserInfo (`/oidc/me`) |
| **Logto Admin Console** | `cde-logto` | `3002` | `http://localhost:3002` | Create users, CDE roles, and OIDC applications |
| **Logto PostgreSQL DB** | `cde-logto-db` | *(internal `5432`)* | Internal `cde-network` | Persistent Logto identity & role store |

---

## Quick Start

1. **Deploy Logto + Master Portal:**
   - **Linux / macOS:**
     ```bash
     cd /opt/cde/portal
     ./scripts/deploy_portal.sh
     ```
   - **Windows (PowerShell):**
     ```powershell
     cd portal
     .\scripts\deploy_portal.ps1
     ```

2. **Verify all services & Logto OIDC:**
   ```bash
   ./scripts/verify_portal.sh
   ```

---

## Enabling Logto SSO Login (1-Minute Setup)

On first launch, `cde-logto` seeds its database automatically and `cde-portal` displays a **Logto SSO Ready** banner at the top of `http://localhost:8888`. To activate mandatory SSO login:

1. Open **Logto Admin Console** at **`http://localhost:3002`** and create your initial Logto admin account.
2. Go to **Applications → Create application → Traditional Web** (e.g., **Express / Node.js**) and name it **`CDE Master Portal`**.
3. Configure the application URLs:
   - **Redirect URI:** `http://localhost:8888/auth/callback` *(add your Cloudflare URL too if tunneling, e.g., `https://isems-office-cde-portal.somesolutions.xyz/auth/callback`)*
   - **Post sign-out redirect URI:** `http://localhost:8888/login`
4. Copy **App ID** and **App Secret** into `/opt/cde/portal/.env`:
   ```env
   LOGTO_APP_ID=<your-app-id>
   LOGTO_APP_SECRET=<your-app-secret>
   ```
5. Restart `cde-portal`:
   ```bash
   cd /opt/cde/portal && docker compose up -d cde-portal
   ```
6. Open **`http://localhost:8888`** — you will now be redirected to `/login` → **Sign in with Logto SSO**!

### Configuring CDE Roles (RBAC) in Logto
In Logto Console (`:3002`) → **Roles**, create any of the CDE roles and assign them to users:
- **`ADMIN`** — Full access to all 18 services (including Logto Admin, Kong Manager, Cedalo Admin, MinIO, ELK).
- **`SENIOR_ENGINEER`** — Full engineering & observability access (all except Logto Admin).
- **`OPERATOR`** — Operations view (Mosquitto, Gold Data Mart, Data Catalogue, Kong Proxy, n8n, BACnet, iMOPS, Grafana, Kibana).
- **`FIELD_RESPONDER`** — Field view (iMOPS Operational Platform).
- **`EXTERNAL_PARTNER`** — Published data view (Gold Data Mart Explorer, Data Catalogue, Mosquitto WSS).

---

## Connecting Other CDE Apps to Logto SSO
Once Logto is running on `cde-logto:3001`, you can reuse the exact same Identity Provider for:
- **Grafana (`:3000`):** Generic OAuth (`GF_AUTH_GENERIC_OAUTH_*`) pointing to Logto's `/oidc/auth`, `/oidc/token`, `/oidc/me`.
- **MinIO Console (`:9001`):** OpenID Connect pointing to `http://cde-logto:3001/oidc/.well-known/openid-configuration`.
- **Kong Gateway (`:8088`):** Validate Logto JWTs at the perimeter via Logto's JWKS endpoint (`/oidc/jwks`).
