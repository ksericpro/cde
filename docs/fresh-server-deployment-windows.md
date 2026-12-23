# CDE Fresh Windows Server Deployment Guide (Niagara Power, Hikvision Access & Navori Signage)

Step-by-step PowerShell runbook to install the **Common Data Environment (CDE)** from scratch on a brand-new blank **Windows Server / Windows 10/11** machine with **Niagara Power & Fire (`D15.1`–`D15.5`)**, **HikCentral Pro (Hikvision) Access Control**, **Navori QL SaaS Digital Signage (`D16.1`–`D16.2`)**, **Mosquitto MQ**, **Kong API Gateway**, **Postgres + MinIO Data Mart**, and optional **ELK + CR2 SIEM**.

---

## 1. Blank Windows Server Prerequisites

1. **Install Git for Windows** (`https://git-scm.com/download/win`) and **Docker Desktop for Windows** (`https://www.docker.com/products/docker-desktop/` with **WSL 2** backend enabled — run `wsl --install` in Administrator PowerShell and reboot if WSL 2 is not installed yet).
2. **Start Docker Desktop** and wait until the engine is running (`docker info` succeeds).
3. Open **PowerShell as Administrator**, allow local `.ps1` scripts, clone the repo to `C:\cde`, and create the shared Docker network:

```powershell
# Allow running local signed/repo PowerShell scripts
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force

# Verify Docker & Git are ready
docker version
git --version

# Clone CDE repository to C:\cde
git clone <YOUR_CDE_GIT_REPO_URL> C:\cde
cd C:\cde

# Create shared external Docker network used by all CDE containers
docker network create cde-network
```

---

## 2. Start Core Infrastructure (Data Mart, Kong API Gateway, Mosquitto MQ)

### 2.1 PostgreSQL Data Mart (`cde-datamart-db`) & MinIO (`cde-minio`)
```powershell
cd C:\cde
docker compose -f datamart\docker-compose.yml up -d datamart-db minio

# Wait until PostgreSQL reports ready
docker exec cde-datamart-db pg_isready -U cdeadmin -d cde_datamart
```

### 2.2 Kong API Gateway (`:8088` Proxy, `:8001` Admin, `:8002` UI) & Redis (`kong-redis`)
```powershell
cd C:\cde
docker compose -f apigw\docker-compose.yml up -d

# Wait until Kong Admin API responds
Invoke-RestMethod -Uri "http://localhost:8001/status" | ConvertTo-Json -Depth 3
```

### 2.3 Mosquitto MQ (`:1883` TCP, `:9002` WebSockets) & Dynamic Security ACLs
```powershell
cd C:\cde

# 1. Initialize Mosquitto Dynamic Security & start cde-mosquitto + Cedalo UI (:8089)
.\MQ\scripts\deploy_mq.ps1

# 2. Provision Building Power, Hikvision Access & Navori Signage ACLs
#    (schools/+/power/#, schools/+/access/#, signage/#)
.\MQ\scripts\setup_building_power_acl.ps1
```

> **Verify MQ ACLs:** Confirm the output of `setup_building_power_acl.ps1` shows **`schools/+/power/#`**, **`schools/+/access/#`**, and **`signage/#`** under both `role-building-power-pub` and `role-dt-power-sub`.

---

## 3. Configure Niagara, Hikvision & Navori (`C:\cde\building\.env`)

Write `C:\cde\building\.env` in **UTF-8 without BOM** (important on Windows PowerShell 5.1 so Docker Compose reads the first line cleanly):

```powershell
$envContent = @"
# --- Core Storage & Message Queue ---
STORAGE_BACKEND=postgres
DATABASE_URL=postgresql://cdeadmin:cdepassword123@cde-datamart-db:5432/cde_datamart
MINIO_ENABLED=true
MINIO_ENDPOINT=http://cde-minio:9000
MINIO_ACCESS_KEY=cdeadmin
MINIO_SECRET_KEY=cdepassword123
REDIS_ENABLED=true
REDIS_URL=redis://kong-redis:6379/2
MQTT_ENABLED=true
MQTT_PUBLISH_ENABLED=true
MQTT_HOST=cde-mosquitto
MQTT_PORT=1883

# --- 1. Niagara Power & Fire Monitoring (Inbound Push -> CDE) ---
# Set NIAGARA_WATCHDOG_ENABLED=true when live 10s heartbeats are active;
# set false (with 86400s) if Niagara sends change-of-state only or during manual UAT.
NIAGARA_WATCHDOG_ENABLED=true
NIAGARA_STALE_THRESHOLD_SECONDS=60
NIAGARA_WATCHDOG_INTERVAL_SECONDS=15

# --- 2. HikCentral Pro / Hikvision Access Control ---
# Inbound webhook works immediately. Set HIKVISION_ENABLED=true + HCP URL/AK/SK
# only when CDE needs outbound calls (remote door control / auto-subscription).
HIKVISION_ENABLED=false
HIKVISION_BASE_URL=https://<HIKCENTRAL_SERVER_IP>:443
HIKVISION_APP_KEY=<YOUR_HCP_APP_KEY>
HIKVISION_APP_SECRET=<YOUR_HCP_APP_SECRET>
HIKVISION_USER_ID=admin
HIKVISION_WEBHOOK_TOKEN=
HIKVISION_VERIFY_SSL=false
HIKVISION_DEFAULT_SCHOOL_ID=MOE_BOYS_SCHOOL

# --- 3. Navori QL SaaS Digital Signage (Outbound 60s Pull <- saas.navori.com) ---
NAVORI_ENABLED=true
NAVORI_BASE_URL=https://saas.navori.com/navoriservice/api
NAVORI_LOGIN=poc.moe
NAVORI_PASSWORD=Pass1234
NAVORI_POLL_INTERVAL_SECONDS=60
NAVORI_STALE_CONTACT_MINUTES=15
NAVORI_ALLOWED_GROUP_IDS=150333
NAVORI_TIMEZONE=Asia/Riyadh
NAVORI_VERIFY_SSL=true

# --- 4. Optional CR2 Direct Audit Emission (requires ELK stack below) ---
CR2_AUDIT_ENABLED=true
CR2_AUDIT_HOST=cde-logstash
CR2_AUDIT_PORT=5001
"@ -replace "`r`n", "`n"

[System.IO.File]::WriteAllText("C:\cde\building\.env", $envContent, (New-Object System.Text.UTF8Encoding($false)))
```

> **Applying Future `.env` Changes:** Whenever you edit `C:\cde\building\.env` later (e.g., changing Navori credentials, Hikvision URL, or watchdog settings), recreate the container with `docker compose` — do **not** use `docker restart` (which ignores `.env` edits):
> ```powershell
> cd C:\cde
> docker compose -f building\docker-compose.yml up -d
> Invoke-RestMethod -Uri "http://127.0.0.1:8095/health"
> ```

---

## 4. Deploy `cde-building-api`, Kong Routes & Windows Firewall

```powershell
cd C:\cde

# 1. Apply Postgres DDL (ontology, kg, raw, silver, smart_building) & start cde-building-api (:8095)
.\building\scripts\deploy_building.ps1 -EnableMqtt

# 2. Provision Kong routes (/v1/niagara, /v1/schools, /v1/hikvision, /v1/signage, /v1/datamart, /v1/kg)
#    Default X-API-Key: cde-building-power-key-2026
.\apigw\scripts\setup_building_power.ps1
```

### Open Windows Defender Firewall Ports (Run in Admin PowerShell)
Allow Niagara, HikCentral Pro, and the Digital Twin to reach Kong (`:8088`) and Mosquitto WebSockets (`:9002`):

```powershell
New-NetFirewallRule -DisplayName "CDE Kong API Gateway (8088)" -Direction Inbound -Protocol TCP -LocalPort 8088 -Action Allow
New-NetFirewallRule -DisplayName "CDE Mosquitto MQ WebSockets (9002)" -Direction Inbound -Protocol TCP -LocalPort 9002 -Action Allow
```

*(Optional: if you want port `8088` restricted to specific LAN/vendor IPs, add `-RemoteAddress "<NEW_NIAGARA_IP>,<HIKCENTRAL_IP>,<DT_IP>"` to the `8088` rule.)*

---

## 5. Optional: ELK Stack & CR2 SIEM Forwarding

*(Skip if this server does not need Kibana / CR2 SIEM Kafka forwarding.)*

```powershell
cd C:\cde

# 1. Verify cr2-ca.pem is a real certificate FILE (not an empty folder!)
Get-Item C:\cde\connectors\cr2-ca.pem

# 2. Copy CR2 Kafka env config (preserving LF line endings) & start ELK
Copy-Item elk\.env.isems-cde elk\.env -Force
docker compose -f elk\docker-compose.yml up -d
```

See **[monitor-api-gw-elk-cr2.md](monitor-api-gw-elk-cr2.md)** for attaching the Kong `http-log` plugin and verifying CR2 Kafka delivery.

---

## 6. How to Handle a Different Niagara IP (or New Windows Server IP)

> **At-a-Glance — Who Changes What on a New Server:**
> - **Niagara (Inbound Webhook):** Changed on the **Niagara side** (point their HTTP POST webhook to the new Windows server IP/domain). No Niagara IP needs to be set inside CDE.
> - **Hikvision / HikCentral Pro (Inbound Webhook):** Changed on the **HikCentral side** (point `OnEventNotify` to the new Windows server IP/domain). Only set `HIKVISION_BASE_URL` / AK / SK in `C:\cde\building\.env` if enabling outbound remote door control.
> - **Navori Signage (Outbound Pull):** Configured **inside CDE** (`C:\cde\building\.env`: `NAVORI_ENABLED`, `NAVORI_BASE_URL`, `NAVORI_LOGIN`, `NAVORI_PASSWORD`, `NAVORI_ALLOWED_GROUP_IDS`). If switching Navori server or login, update those env vars and re-run `.\building\scripts\deploy_building.ps1 -EnableMqtt`.
> - **Digital Twin:** Update its CDE REST Base URL and MQ WebSocket URL to the new Windows server.

### Scenario A — Niagara Station (iot2) Has a Different Source IP
**No change is needed inside CDE.** Niagara authenticates with `X-API-Key`, not by IP. Only update Windows Defender Firewall (or your network firewall) if port `8088` / `443` is restricted by source IP.

### Scenario B — Your New Windows Server Has a Different IP / Public Domain
All CDE containers talk internally via Docker DNS (`cde-datamart-db`, `cde-minio`, `cde-mosquitto`, `cde-building-api`), so **zero internal code changes are needed**. Update these external targets:

| External System | Where to Update | New Target Value |
| :--- | :--- | :--- |
| **Niagara (iot2)** | HTTP POST push target on Niagara station | `http://<NEW_WIN_IP>:8088/v1/niagara/power-status` *(or `https://<NEW_DOMAIN>/v1/niagara/power-status`)* + `X-API-Key: cde-building-power-key-2026` |
| **HikCentral Pro** | 1. HCP `OnEventNotify` webhook URL<br>2. *(If outbound door control enabled)* `C:\cde\building\.env` → `HIKVISION_BASE_URL` | 1. `http://<NEW_WIN_IP>:8088/v1/hikvision/events/MOE_BOYS_SCHOOL` (and `/MOE_GIRLS_SCHOOL`)<br>2. `HIKVISION_BASE_URL=https://<HCP_IP>:443` then re-run `deploy_building.ps1 -EnableMqtt` |
| **Navori QL SaaS** | **No change needed** | CDE pulls outbound from `https://saas.navori.com/navoriservice/api` automatically (ensure outbound HTTPS port 443 is allowed) |
| **Digital Twin** | REST Base URL & MQ WebSocket URL | REST: `http://<NEW_WIN_IP>:8088` *(or `https://<NEW_DOMAIN>`)*<br>MQ WS: `ws://<NEW_WIN_IP>:9002` *(or `wss://<NEW_MQ_DOMAIN>:443`)* |
| **Cloudflare Tunnel *(if used)*** | `cloudflared` on Windows Server | Point HTTPS hostname → `http://localhost:8088` and MQ WSS hostname → `http://localhost:9002` |

---

## 7. Quick Verification Checklist (PowerShell on New Windows Server)

```powershell
$base = "http://127.0.0.1:8088"
$h = @{ "X-API-Key" = "cde-building-power-key-2026" }

# 1. Health check
Invoke-RestMethod -Uri "http://127.0.0.1:8095/health"

# 2. Niagara Power test (POST + GET read-back)
$niagaraBody = '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
Invoke-RestMethod -Uri "$base/v1/niagara/power-status" -Method Post -Headers $h -ContentType "application/json" -Body $niagaraBody | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "$base/v1/schools/MOE_BOYS_SCHOOL/power-status" -Headers $h | Select-Object school_id, overall_status, power_mode

# 3. Hikvision Access test (POST + GET door status)
$hikBody = '{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:00:00Z","ability":"event_acs","events":[{"eventId":"SMOKE-HIK-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":196893,"status":0,"happenTime":"2026-12-22T10:00:00Z","data":{"cardNo":"18446744073609551872","readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}'
Invoke-RestMethod -Uri "$base/v1/hikvision/events/MOE_BOYS_SCHOOL" -Method Post -Headers $h -ContentType "application/json" -Body $hikBody | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "$base/v1/hikvision/doors/status" -Headers $h | ConvertTo-Json -Depth 4

# 4. Navori Signage live sync & fleet check
Invoke-RestMethod -Uri "$base/v1/signage/sync?force_publish=true" -Method Post -Headers $h | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "$base/v1/signage/players" -Headers $h | Select-Object total_count, online_count, mapped_count

# 5. Verify Mosquitto ACLs include power, access & signage
$mqPass = (Select-String -Path C:\cde\MQ\.env -Pattern '^MQTT_ADMIN_PASSWORD=(.+)$').Matches.Groups[1].Value.Trim()
docker exec cde-mosquitto mosquitto_ctrl -h localhost -p 1883 -u cedalo -P $mqPass dynsec getRole role-dt-power-sub
```

---

## 8. Server Reboot, Auto-Start & Manual Container Recovery (Windows Server)

All CDE containers are configured with **`restart: unless-stopped`**. However, on Windows Server running **Docker Desktop**, containers only auto-start **once Docker Desktop launches inside a signed-in Windows session**.

### 8.1 Auto-Start on Sign-In (Interactive)
1. Open **Docker Desktop** → **Settings** (gear icon) → **General**.
2. Enable **Start Docker Desktop when you sign in to your computer**.
3. Click **Apply & restart**.

### 8.2 Unattended Auto-Start After Server Reboot (Recommended for Production)
If the server reboots overnight (e.g., Windows Update or power outage) and nobody signs in via RDP, use **Encrypted Auto-Logon + Auto-Lock Screen + Post-Boot Watchdog**:

1. **Enable Docker Desktop on Sign-In** (Step 8.1 above).
2. **Configure Encrypted Auto-Logon (Microsoft Sysinternals `Autologon`):**
   - Download `Autologon64.exe` from Microsoft Learn (`sysinternals/downloads/autologon`), run as Administrator, enter the Windows account that owns Docker Desktop, and click **Enable**. *(Password is stored encrypted in Windows LSA Secrets, not plaintext.)*
3. **Auto-Lock the Screen 15s After Sign-In (Run in PowerShell as Administrator):**
   ```powershell
   $action   = New-ScheduledTaskAction -Execute "rundll32.exe" -Argument "user32.dll,LockWorkStation"
   $trigger  = New-ScheduledTaskTrigger -AtLogOn
   $trigger.Delay = "PT15S"
   $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

   Register-ScheduledTask -TaskName "CDE-Lock-After-AutoLogon" -Action $action -Trigger $trigger -Settings $settings -User "$env:USERNAME" -RunLevel Highest -Force
   ```
4. **Register a Post-Boot CDE Startup Watchdog (90s after logon):**
   Ensures all core stacks start in dependency order even if Docker Desktop or PostgreSQL takes extra time after boot:
   ```powershell
   @'
   Start-Sleep -Seconds 90
   cd C:\cde
   docker compose -f datamart\docker-compose.yml up -d
   docker compose -f MQ\docker-compose.yml up -d
   docker compose -f apigw\docker-compose.yml up -d
   Start-Sleep -Seconds 10
   docker compose -f building\docker-compose.yml up -d
   '@ | Set-Content -Path C:\cde\boot_verify.ps1 -Encoding UTF8

   $action   = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\cde\boot_verify.ps1"
   $trigger  = New-ScheduledTaskTrigger -AtLogOn
   $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

   Register-ScheduledTask -TaskName "CDE-AutoStart-Containers" -Action $action -Trigger $trigger -Settings $settings -User "$env:USERNAME" -RunLevel Highest -Force
   ```
5. **Verify Reboot Recovery:** Run `Restart-Computer`, wait ~2 minutes without signing in, and query `http://<WIN_SERVER_IP>:8088/v1/signage/players` from another LAN machine.

> **Headless Alternative (If IT Policy Prohibits Auto-Logon):** Run native Docker Engine inside Ubuntu WSL2 (without Docker Desktop) started via a Task Scheduler `At startup` task (`wsl.exe -d Ubuntu -u root -- service docker start`), or deploy on Linux ([fresh-server-deployment-linux.md](fresh-server-deployment-linux.md)).

### 8.3 Manual Container Startup Commands (In Dependency Order)
If containers were manually stopped or did not come up after a reboot:

```powershell
cd C:\cde

# 1. Start core dependencies first (PostgreSQL + MinIO, Mosquitto MQ, Kong Gateway)
docker compose -f datamart\docker-compose.yml up -d
docker compose -f MQ\docker-compose.yml up -d
docker compose -f apigw\docker-compose.yml up -d

# 2. Wait ~10s, then start the Building Vertical API
Start-Sleep -Seconds 10
docker compose -f building\docker-compose.yml up -d

# 3. Optional stacks (only if deployed on this server)
# docker compose -f n8n\docker-compose.yml up -d
# docker compose -f grafana\docker-compose.yml up -d
# docker compose -f elk\docker-compose.yml up -d
# docker compose -f portal\docker-compose.yml up -d

# 4. Verify status & health
docker ps --format "table {{.Names}}`t{{.Status}}`t{{.Ports}}"
Invoke-RestMethod -Uri "http://127.0.0.1:8095/health"
```

> **Quick Recovery Notes:**
> - **Mosquitto only:** `docker compose -f MQ\docker-compose.yml up -d` (or `docker start cde-mosquitto cde-mq-ui`).
> - **Building API came up before Postgres/MQ:** Run `docker restart cde-building-api` and confirm `/health` returns `storage_backend: postgres`, `mqtt_enabled: True`, `navori_signage_enabled: True`.
> - **Persistence:** All Kong routes, PostgreSQL tables, MinIO slide previews, and Mosquitto Dynamic Security ACLs persist in Docker volumes across reboots — **do not** re-run initialization/reset scripts on routine restarts.
