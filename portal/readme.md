# CDE / `dat-shift AI` Master Portal + Logto SSO (`portal/`)

Unified "Single Pane of Glass" command portal (**Go 1.23** zero-dependency static binary + self-hosted **Logto** OIDC SSO) implementing **all 4 items of Section 7.1**:

1. **Centralized Service Launchpad & Embedded Workspace** — Covers Identity & SSO (Logto), Message Queue (Mosquitto + Cedalo), Medallion Data Lakehouse (Bronze → Silver → Gold), Kong Gateway & WAF, n8n, Edge/iMOPS, and Observability (Grafana / ELK), with optional multi-tab iframe embedding.
2. **Live Sub-Service Health & Heartbeat Matrix** — Goroutine-concurrent HTTP/HTTPS, TCP, and MQTT WebSocket (`HTTP 101`) probes from inside `cde-network` (with `host.docker.internal` fallback) + live Cloudflare Tunnel checks.
3. **Environment-Aware URL Switching (`Local` | `LAN` | `Cloudflare`)** — Auto-detects host and toggles all links between `localhost:<port>`, `<LAN_IP>:<port>`, and `https://isems-office-cde*.somesolutions.xyz`.
4. **Unified SSO & RBAC via Self-Hosted Logto (OIDC / OAuth 2.0)** — Includes `cde-logto` + `cde-logto-db` (`postgres:16-alpine`) with built-in OIDC Authorization Code + PKCE (`S256`) sign-in and role-based service filtering (`ADMIN`, `SENIOR_ENGINEER`, `OPERATOR`, `FIELD_RESPONDER`, `EXTERNAL_PARTNER`).

---

## Architecture & Source Layout

```text
portal/
├── Dockerfile              # Multi-stage golang:1.23-alpine -> alpine:3.20 (~21 MB image)
├── docker-compose.yml      # cde-portal (:8888) + cde-logto (:3001/:3002) + cde-logto-db
├── go.mod                  # Go 1.23 stdlib only (zero external dependencies)
├── main.go                 # HTTP server, /health, /api/config, /api/health, /auth/*, graceful shutdown
├── services.go             # 18 CDE services + 3 Cloudflare tunnels catalog & RBAC AllowedRoles
├── prober.go               # Goroutine-concurrent HTTP, TCP, WS/WSS 101 health prober
├── auth.go                 # Logto OIDC Auth Code + PKCE (S256), HMAC-SHA256 HttpOnly cookie sessions
├── public/                 # Launchpad, Workspace (Embed), Health Matrix & /login UI
├── .env.example            # Template config (credentials live in gitignored .env)
└── scripts/                # deploy_portal.{sh,ps1} & verify_portal.{sh,ps1}
```

---

## Port & Endpoints

| Service | Container | Host Port | Local URL | Purpose |
| :--- | :--- | :---: | :--- | :--- |
| **CDE Master Portal** | `cde-portal` | `8888` | `http://localhost:8888` | Launchpad, Workspace (Embed), Health Matrix, `/login` |
| **Logto OIDC Core** | `cde-logto` | `3001` | `http://localhost:3001/oidc/.well-known/openid-configuration` | OIDC Issuer, Sign-In Experience, Token & UserInfo (`/oidc/me`) |
| **Logto Admin Console** | `cde-logto` | `3002` | `http://localhost:3002` | Manage users, CDE roles, and OIDC applications |
| **Logto PostgreSQL DB** | `cde-logto-db` | *(internal `5432`)* | Internal `cde-network` | Persistent Logto identity & role store (`logto_pgdata` volume) |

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
   - **Linux / macOS:** `./scripts/verify_portal.sh`
   - **Windows (PowerShell):** `.\scripts\verify_portal.ps1`

---

## Provisioned Logto SSO Configuration

The **`CDE Master Portal`** OIDC application, RBAC roles, and default portal user are pre-configured in Logto's `default` tenant:

| Setting | Value |
| :--- | :--- |
| **Application Name** | `CDE Master Portal` (`Traditional` Web App) |
| **App ID / App Secret** | Stored in gitignored `/opt/cde/portal/.env` (`LOGTO_APP_ID` / `LOGTO_APP_SECRET`) |
| **Redirect URI** | `http://localhost:8888/auth/callback` |
| **Post Sign-Out Redirect URI** | `http://localhost:8888/login` |
| **OIDC Flow & Scopes** | Authorization Code + PKCE (`S256`), scopes: `openid profile email roles` |
| **Internal Token Exchange** | `cde-portal` calls `http://cde-logto:3001/oidc/token` & `/oidc/me` forwarding `Host` from `LOGTO_ENDPOINT` |

### Logins (Two Separate Logto Tenants)
> **Important:** In self-hosted Logto, **Admin Console users** (`admin` tenant at `:3002`) are separate from **Portal application users** (`default` tenant signing into `:8888`).

- **Portal Login (`http://localhost:8888` → Sign in with Logto SSO):**
  - Default provisioned admin user: **`admin`** / **`CdeAdmin!2026`** *(assigned `ADMIN` role — change password before production!)*
- **Logto Admin Console (`http://localhost:3002`):**
  - Sign in with the console admin account created during initial Logto onboarding to manage users, reset passwords, or add new OIDC apps.

### CDE Roles (RBAC)
All 5 roles are created in Logto Console (`:3002` → **Roles**) and enforced by `cde-portal`:

| Role | Services Visible in Launchpad |
| :--- | :--- |
| **`ADMIN`** | All 18 services (full access, including Logto Admin Console, Kong Manager, Cedalo Admin, MinIO, ELK) |
| **`SENIOR_ENGINEER`** | Engineering & observability stack (all services except Logto Admin Console) |
| **`OPERATOR`** | Operations view (Mosquitto, Gold Data Mart, Data Catalogue, Kong Proxy, n8n, BACnet, iMOPS, Grafana, Kibana) |
| **`FIELD_RESPONDER`** | Field view (iMOPS Operational Platform) |
| **`EXTERNAL_PARTNER`** | Published data view (Gold Data Mart Explorer, Data Catalogue, Mosquitto WSS) |

To add another user (e.g., an operator or external partner):
1. Open **`http://localhost:3002`** → **User management → Create user** (username + password).
2. Open the user → **Roles → Assign roles** → pick one of the 5 CDE roles above.
3. Have the user sign in at **`http://localhost:8888`** — the Launchpad automatically filters visible cards to their role.

### Manual Re-Provisioning (Fresh Environment / New Machine)
If deploying on a brand-new machine with an empty `logto_pgdata` volume:
1. Open **`http://localhost:3002`** and create your initial Admin Console account.
2. Go to **Applications → Create application → Traditional Web** (e.g., **Go** or **Express**) and name it **`CDE Master Portal`**.
3. Add Redirect URI `http://localhost:8888/auth/callback` and Post sign-out URI `http://localhost:8888/login`.
4. Copy **App ID** and **App Secret** into `/opt/cde/portal/.env` (`LOGTO_APP_ID`, `LOGTO_APP_SECRET`).
5. Create the 5 roles under **Roles** and a portal user under **User management**, then restart:
   ```bash
   cd /opt/cde/portal && docker compose up -d cde-portal
   ```

---

## Exposing Portal & Logto via Cloudflare Tunnel

If you expose `cde-portal` publicly over Cloudflare Tunnel (e.g., `https://isems-office-cde-portal.somesolutions.xyz`), Logto's OIDC Core (`:3001`) must also be reachable by the user's browser over HTTPS:

1. Add Cloudflare Tunnel public hostnames:
   - `isems-office-cde-portal.somesolutions.xyz` → `http://localhost:8888`
   - `isems-office-cde-auth.somesolutions.xyz` → `http://localhost:3001` *(Logto OIDC Core)*
   - *(Optional, protect with Cloudflare Access)* `isems-office-cde-auth-admin.somesolutions.xyz` → `http://localhost:3002`
2. In Logto Admin Console → **Applications → CDE Master Portal**, add:
   - Redirect URI: `https://isems-office-cde-portal.somesolutions.xyz/auth/callback`
   - Post sign-out URI: `https://isems-office-cde-portal.somesolutions.xyz/login`
3. Update `/opt/cde/portal/.env`:
   ```env
   LOGTO_ENDPOINT=https://isems-office-cde-auth.somesolutions.xyz
   PORTAL_PUBLIC_URL=https://isems-office-cde-portal.somesolutions.xyz
   CF_PORTAL_URL=https://isems-office-cde-portal.somesolutions.xyz
   CF_LOGTO_URL=https://isems-office-cde-auth.somesolutions.xyz
   ```
4. Recreate containers (`docker compose up -d`).

---

## Connecting Other CDE Apps to Logto SSO
Once Logto is running on `cde-logto:3001`, you can reuse the exact same Identity Provider for:
- **Grafana (`:3000`):** Generic OAuth (`GF_AUTH_GENERIC_OAUTH_*`) pointing to Logto's `/oidc/auth`, `/oidc/token`, `/oidc/me`.
- **MinIO Console (`:9001`):** OpenID Connect pointing to `http://cde-logto:3001/oidc/.well-known/openid-configuration`.
- **Kong Gateway (`:8088`):** Validate Logto JWTs at the perimeter via Logto's JWKS endpoint (`/oidc/jwks`).
