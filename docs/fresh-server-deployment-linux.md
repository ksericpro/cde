# CDE Fresh Linux Server Deployment Guide (Niagara Power, Hikvision Access & Navori Signage)

Step-by-step bash runbook to install the **Common Data Environment (CDE)** from scratch on a brand-new blank **Linux server (Ubuntu 22.04 / 24.04)** with **Niagara Power & Fire (`D15.1`–`D15.5`)**, **HikCentral Pro (Hikvision) Access Control**, **Navori QL SaaS Digital Signage (`D16.1`–`D16.2`)**, **Mosquitto MQ**, **Kong API Gateway**, **Postgres + MinIO Data Mart**, and optional **ELK + CR2 SIEM**.

---

## 1. Blank Linux Server Prerequisites (Ubuntu / Debian)

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates gnupg

# Install Docker Engine + Docker Compose plugin
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
# Log out & back in (or run: newgrp docker)

# Clone CDE repository to /opt/cde
sudo mkdir -p /opt/cde
sudo chown -R "$USER:$USER" /opt/cde
git clone <YOUR_CDE_GIT_REPO_URL> /opt/cde
cd /opt/cde

# Create shared Docker network used by all CDE containers
docker network create cde-network
```

---

## 2. Start Core Infrastructure (Data Mart, Kong API Gateway, Mosquitto MQ)

### 2.1 PostgreSQL Data Mart (`cde-datamart-db`) & MinIO (`cde-minio`)
```bash
cd /opt/cde
docker compose -f datamart/docker-compose.yml up -d datamart-db minio

# Wait until Postgres reports healthy
docker exec cde-datamart-db pg_isready -U cdeadmin -d cde_datamart
```

### 2.2 Kong API Gateway (`:8088` Proxy, `:8001` Admin, `:8002` UI) & Redis (`kong-redis`)
```bash
cd /opt/cde
docker compose -f apigw/docker-compose.yml up -d

# Wait until Kong Admin API responds
curl -sf http://localhost:8001/status | head -c 120; echo ""
```

### 2.3 Mosquitto MQ (`:1883` TCP, `:9002` WebSockets) & Dynamic Security ACLs
```bash
cd /opt/cde

# 1. Initialize Mosquitto Dynamic Security & start cde-mosquitto + Cedalo UI (:8089)
chmod +x MQ/scripts/*.sh apigw/scripts/*.sh building/scripts/*.sh
./MQ/scripts/deploy_mq.sh

# 2. Provision Building Power, Hikvision Access & Navori Signage ACLs
#    (schools/+/power/#, schools/+/access/#, signage/#)
./MQ/scripts/setup_building_power_acl.sh
```

> **Verify MQ ACLs:** Check that the output of `setup_building_power_acl.sh` shows **`schools/+/power/#`**, **`schools/+/access/#`**, and **`signage/#`** under both `role-building-power-pub` and `role-dt-power-sub`.

---

## 3. Configure Niagara, Hikvision & Navori (`/opt/cde/building/.env`)

Create `/opt/cde/building/.env` with your production credentials (keep this file gitignored):

```bash
cat <<'EOF' > /opt/cde/building/.env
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
EOF
```

> **Applying Future `.env` Changes:** Whenever you edit `/opt/cde/building/.env` later (e.g., changing Navori credentials, Hikvision URL, or watchdog settings), recreate the container with `docker compose` — do **not** use `docker restart` (which ignores `.env` edits):
> ```bash
> cd /opt/cde
> docker compose -f building/docker-compose.yml up -d
> curl -s http://127.0.0.1:8095/health; echo ""
> ```

---

## 4. Deploy `cde-building-api` & Provision Kong Routes

```bash
cd /opt/cde

# 1. Apply Postgres DDL (ontology, kg, raw, silver, smart_building) & start cde-building-api (:8095)
./building/scripts/deploy_building.sh --enable-mqtt

# 2. Provision Kong routes (/v1/niagara, /v1/schools, /v1/hikvision, /v1/signage, /v1/datamart, /v1/kg)
#    Default X-API-Key: cde-building-power-key-2026 (pass a new key as arg 1 if rotating)
./apigw/scripts/setup_building_power.sh
```

### Optional: Open Linux UFW Firewall Ports (LAN / Direct IP Access)
```bash
sudo ./apigw/scripts/configure_ufw_kong.sh
sudo ufw allow 9002/tcp comment "Mosquitto MQTT WebSockets"
sudo ufw reload
```

---

## 5. Optional: ELK Stack & CR2 SIEM Forwarding

*(Skip if this server does not need Kibana / CR2 SIEM Kafka forwarding.)*

```bash
cd /opt/cde

# 1. Verify cr2-ca.pem is a real certificate FILE (not an empty directory!)
ls -la /opt/cde/connectors/cr2-ca.pem

# 2. Copy CR2 Kafka environment config & start Elasticsearch, Logstash, Kibana
cp elk/.env.isems-cde elk/.env
docker compose -f elk/docker-compose.yml up -d
```

See **[monitor-api-gw-elk-cr2.md](monitor-api-gw-elk-cr2.md)** for attaching the Kong `http-log` plugin and verifying CR2 Kafka delivery.

---

## 6. How to Handle a Different Niagara IP (or New Linux Server IP)

> **At-a-Glance — Who Changes What on a New Server:**
> - **Niagara (Inbound Webhook):** Changed on the **Niagara side** (point their HTTP POST webhook to the new CDE server IP/domain). No Niagara IP needs to be set inside CDE.
> - **Hikvision / HikCentral Pro (Inbound Webhook):** Changed on the **HikCentral side** (point `OnEventNotify` to the new CDE server IP/domain). Only set `HIKVISION_BASE_URL` / AK / SK in `/opt/cde/building/.env` if enabling outbound remote door control.
> - **Navori Signage (Outbound Pull):** Configured **inside CDE** (`/opt/cde/building/.env`: `NAVORI_ENABLED`, `NAVORI_BASE_URL`, `NAVORI_LOGIN`, `NAVORI_PASSWORD`, `NAVORI_ALLOWED_GROUP_IDS`). If switching Navori server or login, update those env vars and re-run `./building/scripts/deploy_building.sh --enable-mqtt`.
> - **Digital Twin:** Update its CDE REST Base URL and MQ WebSocket URL to the new CDE server.

### Scenario A — Niagara Station (iot2) Has a Different Source IP
**No change is needed inside CDE.** Niagara authenticates with `X-API-Key`, not by IP. Only update UFW / firewall if port `8088` / `443` is restricted by source IP:
```bash
sudo ufw allow from <NEW_NIAGARA_IP> to any port 8088 proto tcp comment "Niagara iot2"
```

### Scenario B — Your New Linux Server Has a Different IP / Public Domain
All CDE containers talk internally via Docker DNS (`cde-datamart-db`, `cde-minio`, `cde-mosquitto`, `cde-building-api`), so **zero internal code changes are needed**. Update these external targets:

| External System | Where to Update | New Target Value |
| :--- | :--- | :--- |
| **Niagara (iot2)** | HTTP POST push target on Niagara station | `http://<NEW_CDE_IP>:8088/v1/niagara/power-status` *(or `https://<NEW_DOMAIN>/v1/niagara/power-status`)* + `X-API-Key: cde-building-power-key-2026` |
| **HikCentral Pro** | 1. HCP `OnEventNotify` webhook URL<br>2. *(If outbound door control enabled)* `/opt/cde/building/.env` → `HIKVISION_BASE_URL` | 1. `http://<NEW_CDE_IP>:8088/v1/hikvision/events/MOE_BOYS_SCHOOL` (and `/MOE_GIRLS_SCHOOL`)<br>2. `HIKVISION_BASE_URL=https://<HCP_IP>:443` then restart `cde-building-api` |
| **Navori QL SaaS** | **No change needed** | CDE pulls outbound from `https://saas.navori.com/navoriservice/api` automatically (ensure outbound HTTPS port 443 is allowed) |
| **Digital Twin** | REST Base URL & MQ WebSocket URL | REST: `http://<NEW_CDE_IP>:8088` *(or `https://<NEW_DOMAIN>`)*<br>MQ WS: `ws://<NEW_CDE_IP>:9002` *(or `wss://<NEW_MQ_DOMAIN>:443`)* |
| **Cloudflare Tunnel *(if used)*** | `cloudflared` on Linux server | Point HTTPS hostname → `http://localhost:8088` and MQ WSS hostname → `http://localhost:9002` |

---

## 7. Quick Verification Checklist (Run on New Linux Server)

```bash
API_KEY="cde-building-power-key-2026"

# 1. Health check
curl -s http://127.0.0.1:8095/health; echo ""

# 2. Niagara Power test (POST + GET read-back)
curl -s -X POST http://127.0.0.1:8088/v1/niagara/power-status \
  -H "Content-Type: application/json" -H "X-API-Key: $API_KEY" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'; echo ""
curl -s http://127.0.0.1:8088/v1/schools/MOE_BOYS_SCHOOL/power-status -H "X-API-Key: $API_KEY" | head -c 250; echo ""

# 3. Hikvision Access test (POST + GET door status)
curl -s -X POST http://127.0.0.1:8088/v1/hikvision/events/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" -H "X-API-Key: $API_KEY" \
  -d '{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:00:00Z","ability":"event_acs","events":[{"eventId":"SMOKE-HIK-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":196893,"status":0,"happenTime":"2026-12-22T10:00:00Z","data":{"cardNo":"18446744073609551872","readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}'; echo ""
curl -s http://127.0.0.1:8088/v1/hikvision/doors/status -H "X-API-Key: $API_KEY"; echo ""

# 4. Navori Signage live sync & players check
curl -s -X POST "http://127.0.0.1:8088/v1/signage/sync?force_publish=true" -H "X-API-Key: $API_KEY"; echo ""
curl -s http://127.0.0.1:8088/v1/signage/players -H "X-API-Key: $API_KEY" | head -c 250; echo ""

# 5. Verify Mosquitto ACLs include power, access & signage
docker exec cde-mosquitto mosquitto_ctrl -h localhost -p 1883 -u cedalo -P "$(grep '^MQTT_ADMIN_PASSWORD=' MQ/.env | cut -d= -f2)" dynsec getRole role-dt-power-sub
```

---

## 8. Server Reboot, Auto-Start & Manual Container Recovery (Linux Server)

All CDE containers are configured with **`restart: unless-stopped`**. On Linux, Docker Engine runs as a background `systemd` service, so containers recover **automatically on boot without requiring any user login**.

### 8.1 Enable Automatic Startup on Boot (`systemd`)
Verify that Docker Engine (and `cloudflared`, if using Cloudflare Tunnel) are enabled to start on boot:

```bash
# 1. Enable Docker Engine & containerd on boot
sudo systemctl enable --now docker containerd
sudo systemctl is-enabled docker

# 2. If using Cloudflare Tunnel, ensure cloudflared is also enabled
sudo systemctl enable --now cloudflared
sudo systemctl status cloudflared --no-pager
```

### 8.2 Optional Post-Boot Order Verification (`systemd` Oneshot Service)
After a cold reboot, `cde-building-api` can occasionally boot a few seconds before PostgreSQL or Mosquitto finishes accepting connections. Adding a lightweight oneshot `systemd` unit guarantees all core stacks are up in dependency order 30 seconds after Docker starts:

```bash
sudo tee /etc/systemd/system/cde-boot-verify.service > /dev/null <<'EOF'
[Unit]
Description=Verify CDE Docker stacks after boot
After=docker.service network-online.target
Requires=docker.service

[Service]
Type=oneshot
WorkingDirectory=/opt/cde
ExecStartPre=/bin/sleep 20
ExecStart=/bin/bash -c '\
  docker compose -f datamart/docker-compose.yml up -d && \
  docker compose -f MQ/docker-compose.yml up -d && \
  docker compose -f apigw/docker-compose.yml up -d && \
  sleep 10 && \
  docker compose -f building/docker-compose.yml up -d'

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable cde-boot-verify.service
```

### 8.3 Manual Container Startup Commands (In Dependency Order)
If containers were manually stopped or need to be started after maintenance:

```bash
cd /opt/cde

# 1. Start core dependencies first (PostgreSQL + MinIO, Mosquitto MQ, Kong Gateway)
docker compose -f datamart/docker-compose.yml up -d
docker compose -f MQ/docker-compose.yml up -d
docker compose -f apigw/docker-compose.yml up -d

# 2. Wait ~10s, then start the Building Vertical API
sleep 10
docker compose -f building/docker-compose.yml up -d

# 3. Optional stacks (only if deployed on this server)
# docker compose -f n8n/docker-compose.yml up -d
# docker compose -f grafana/docker-compose.yml up -d
# docker compose -f elk/docker-compose.yml up -d
# docker compose -f portal/docker-compose.yml up -d

# 4. Verify status & health
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
curl -s http://127.0.0.1:8095/health; echo ""
```

> **Quick Recovery Notes:**
> - **Mosquitto only:** `docker compose -f MQ/docker-compose.yml up -d` (or `docker start cde-mosquitto cde-mq-ui`).
> - **Building API came up before Postgres/MQ:** Run `docker restart cde-building-api` and confirm `/health` returns `"storage_backend":"postgres"`, `"mqtt_enabled":true`, `"navori_signage_enabled":true`.
> - **Reloading `building/.env`:** Always use `docker compose -f building/docker-compose.yml up -d` (`docker restart` keeps old environment variables).
> - **Persistence:** All Kong routes, PostgreSQL tables, MinIO slide previews, and Mosquitto Dynamic Security ACLs persist in Docker volumes across reboots — **do not** re-run initialization/reset scripts on routine restarts.
