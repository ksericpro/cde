# Monitoring CDE Kong API Gateway, Power & Access Alarms in ELK & CR2 SIEM

This runbook covers how API traffic through **Kong API Gateway** (Power Monitoring & HikCentral Access Control) and structured audit events from **`cde-building-api`** flow into **ELK (Elasticsearch / Logstash / Kibana)** and **CR2 SIEM**, how to deploy and verify ELK on Linux, how to search logs in Kibana (`http://127.0.0.1:5601`), and how to inspect alarms directly without ELK.

---

## 1. End-to-End Log & Audit Flow (Kong + Building API -> ELK -> CR2 SIEM)

Every call to the Power Monitoring or HikCentral Access APIs through Kong is logged through **two primary paths** (plus Docker container stdout):

| Path                             | Source -> Logstash Port                                             | Elasticsearch Index (Kibana) | CR2 SIEM Pipeline (`cr2-siem`)                                                                                                                                                                                                                                                                                           |
| :------------------------------- | :------------------------------------------------------------------ | :--------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **A. Kong Gateway**              | Global `tcp-log` plugin -> `cde-logstash:5000`                      | `cde-kong-logs-YYYY.MM.DD`   | Normalized by `elk/logstash/pipeline/cr2_siem_filter.rb`: `component: "api-gateway"`, `user: "cde-building-power-client"`, `source_ip`, clean `target` URI (query stripped), `log_type: "api_call"` (or `"error"` on `401/403/429/5xx`). `X-API-Key` & tokens are redacted.                                              |
| **B. Building API Direct Audit** | `CR2AuditEmitter` -> `cde-logstash:5001` (`CR2_AUDIT_ENABLED=true`) | `cde-cr2-audit-YYYY.MM.DD`   | Emitted directly by `building/src/api.py`:<br>• `GET /v1/schools/.../power-status` & `/v1/hikvision/doors/status` -> `log_type: "data_access"`<br>• `POST /v1/niagara/power-status` & `/v1/hikvision/events` -> `log_type: "api_call"`, `"alert_sent"` (on `WARNING`/`CRITICAL` live alerts), or `"error"` (`401`/`422`) |
| **C. Container Logs**            | Filebeat -> `cde-logstash:5044`                                     | `cde-system-logs-YYYY.MM.DD` | Error, auth, alert, and admin lines from `cde-building-api` stdout/stderr are forwarded to CR2.                                                                                                                                                                                                                          |

In `elk/logstash/pipeline/logstash.conf`, every event is indexed into local Elasticsearch **and** forked asynchronously to the disk-backed `cr2-siem` pipeline (`elk/logstash/config/pipelines.yml`), so CR2 outages never block local ELK logging.

---

## 2. Deploying & Wiring ELK on the Server (Linux)

> **Resource Note:** ELK requires roughly **2–2.5 GB of free RAM** (`cde-elasticsearch` 1 GB heap, `cde-logstash` 512 MB heap, `cde-kibana` ~500 MB). Check available memory with `free -h` before starting.

### Step 1: Prepare Linux Kernel & `elk/.env`

```bash
cd /path/to/cde

# Elasticsearch on Linux requires vm.max_map_count >= 262144
sudo sysctl -w vm.max_map_count=262144

# Ensure Logstash (UID 1000) can write to the CR2 staging folder
mkdir -p elk/logstash/cr2-staging
chmod 777 elk/logstash/cr2-staging

# Create elk/.env if not present (defaults to local CR2 staging mode first)
cp -n elk/.env.example elk/.env
```

_(To make `vm.max_map_count` persist across reboots, add `vm.max_map_count=262144` to `/etc/sysctl.conf`.)_

### Step 2: Start the ELK Stack

```bash
docker compose -f elk/docker-compose.yml up -d
```

Wait ~30–60 seconds, then verify Elasticsearch and containers are healthy:

```bash
docker ps --filter name=cde-
curl -s http://127.0.0.1:9200/_cluster/health
```

### Step 3: Enable Kong Global `tcp-log` Plugin -> Logstash

```bash
chmod +x elk/scripts/enable_kong_logstash.sh
./elk/scripts/enable_kong_logstash.sh http://127.0.0.1:8001 cde-logstash 5000
```

_(No restart is required for `cde-building-api` — it already has `CR2_AUDIT_ENABLED=true` pointing to `cde-logstash:5001` and begins shipping as soon as `cde-logstash` comes online.)_

### Step 4: Trigger a Test Power API Call & Verify Indices

```bash
# Trigger a Power Status read through Kong
curl -s http://127.0.0.1:8088/v1/schools/power-status \
  -H "X-API-Key: cde-building-power-key-2026" | head -c 200; echo ""

# Confirm indices exist (cde-kong-logs-* and cde-cr2-audit-*)
curl -s "http://127.0.0.1:9200/_cat/indices/cde-*?v"
```

### Step 5: Create the `CDE Unified Logs` (`cde-*`) Data View in Kibana (One-Time)

```bash
curl -s -X POST "http://127.0.0.1:5601/api/data_views/data_view" \
  -H "kbn-xsrf: true" \
  -H "Content-Type: application/json" \
  -d '{"data_view":{"title":"cde-*","name":"CDE Unified Logs","timeFieldName":"@timestamp"}}'
```

---

## 3. Monitoring API Traffic & Alarms in Kibana (`http://127.0.0.1:5601`)

### Direct Kibana URLs

| View                                | URL                                                                |
| :---------------------------------- | :----------------------------------------------------------------- |
| **Kibana Home**                     | `http://127.0.0.1:5601`                                            |
| **Discover (Live Log Search)**      | `http://127.0.0.1:5601/app/discover`                               |
| **CDE Platform Overview Dashboard** | `http://127.0.0.1:5601/app/dashboards#/view/cde-platform-overview` |

### Verified Kibana Discover Capture

![Monitoring Kong API Gateway Power API Calls in Kibana Discover](monitor%20api%20gw%20in%20elk.png)

_Example above: Kibana Discover at `http://127.0.0.1:5601/app/discover` using the **`CDE Unified Logs`** (`cde-_`) Data View and KQL filter `service.name: "cde-building-power-service" or target: (_niagara_ or _power-status_)`, showing a live `kong-gateway`request from consumer`cde-building-power-client` with Kong (`1 ms`) and upstream proxy (`285 ms`) latency.\*

### Ready-to-Use KQL Queries (Discover Search Bar)

1. Open **☰ Menu -> Analytics -> Discover** (`http://127.0.0.1:5601/app/discover`).
2. Select **`CDE Unified Logs`** (`cde-*`) in the top-left Data View dropdown and pick your time range (e.g., **Last 15 minutes** or **Today**).
3. Paste any of the queries below:

- **All Power Monitoring traffic (Kong + CR2 Direct Audit):**
  ```kql
  service.name: "cde-building-power-service" or target: (*niagara* or *power-status*)
  ```
- **Kong Gateway Power calls only (`cde-kong-logs-*`):**
  ```kql
  log_source: "kong-gateway" and (request.uri: *niagara* or request.uri: *power-status*)
  ```
- **Direct CR2 Audit events from Building API (`cde-cr2-audit-*`):**
  ```kql
  log_source: "cde-cr2-direct" and (target: *niagara* or target: *power-status*)
  ```
- **All HikCentral (Hikvision) Access Control calls:**
  ```kql
  request.uri: *hikvision* or target: *hikvision*
  ```
- **Failed calls & Auth/WAF rejections (`401`, `403`, `422`, `429`, `5xx`):**
  ```kql
  (service.name: "cde-building-power-service" and response.status >= 400) or (log_source: "cde-cr2-direct" and result: "failure")
  ```
- **Live Power / Fire / Door Alarms (`alert_sent`):**
  ```kql
  log_source: "cde-cr2-direct" and log_type: "alert_sent"
  ```

### Recommended Columns to Pin in Discover

Click **`+`** next to these fields in the left sidebar of Discover for a clean table view:

- **Kong Gateway logs:** `log_source`, `request.method`, `request.uri`, `response.status`, `request.headers.host`, `consumer.username`, `client_ip`, `latencies.request`
- **CR2 Direct Audit logs:** `component`, `log_type`, `action`, `target`, `user`, `source_ip`, `result`, `http_status`, `message`

_(Click the `>` / `⇄` expand arrow on the left of any row -> **JSON** tab to inspect the full log document.)_

### Live Monitoring of Any Incoming Request (External Client Onboarding)

When onboarding a 3rd-party client (Niagara / HikCentral), a wrong URL path (`404 no Route matched`) will **not** have `service.name: "cde-building-power-service"`, so narrow filters will hide it. Use the options below to watch **every** incoming request live:

1. **Live Auto-Refresh in Kibana Discover (`http://127.0.0.1:5601/app/discover`):**
   - Use the broad filter for all Kong traffic (or external-only traffic excluding localhost tests):
     ```kql
     log_source: "kong-gateway"
     ```
     ```kql
     log_source: "kong-gateway" and not request.headers.host: ("127.0.0.1:8088" or "localhost:8088")
     ```
   - Click the **calendar icon** next to **Last 15 minutes** (top-right) -> set **Refresh every `5` seconds** -> click **Start**.
   - Requests arriving over Cloudflare show `request.headers.host: isems-office-cde.somesolutions.xyz` (local server tests show `127.0.0.1:8088`).

2. **Instant Live Stream in Server Terminal:**

   ```bash
   # Watch every HTTP hit reaching Kong in real time (Ctrl+C to stop)
   docker logs -f --tail 20 kong-gateway

   # Optional (2nd terminal): watch Building API payload / 422 validation errors live
   docker logs -f --tail 20 cde-building-api

   # Optional: check Cloudflare Tunnel logs if nothing reaches Kong
   docker logs --tail 50 cloudflared
   ```

3. **Quick Status Code Diagnosis:**
   - **`404` in `kong-gateway`:** Wrong URL path (must be `POST /v1/niagara/power-status` or `POST /v1/hikvision/events`).
   - **`401` in `kong-gateway`:** Missing or incorrect `X-API-Key: cde-building-power-key-2026` header.
   - **`422` in `kong-gateway` / `cde-building-api`:** JSON payload format or `Content-Type: application/json` header issue.
   - **Nothing in `kong-gateway`:** Request is not reaching the server (check client outbound firewall/DNS or Cloudflare Security -> Events).

---

## 4. Verifying & Enabling Live CR2 SIEM Shipping

### Mode A: Local Staging / Dry-Run (Default)

When `elk/.env` has `CR2_SIEM_PIPELINE=cr2_siem_staging.conf`, Logstash writes strict 9-field CR2 JSON lines locally without requiring firewall port `9093`:

```bash
tail -n 20 elk/logstash/cr2-staging/cr2_events.jsonl
```

### Mode B: Live CR2 SIEM Kafka Shipping (`demo-siem.solution-ai.xyz:9093`)

> **Important Notes:**
>
> - The CR2 UI displays its AWS internal VPC IP (`172.31.40.5:9093`), but from the CDE server always use the public hostname **`demo-siem.solution-ai.xyz:9093`** (`54.255.55.41:9093`) so traffic routes externally and matches the TLS CA cert.
> - Because `*.pem` is ignored in `.gitignore`, `connectors/cr2-ca.pem` is **not** pulled automatically by `git pull`. If it is missing when Docker Compose starts, Docker auto-creates an empty **directory** at `connectors/cr2-ca.pem`, which causes Logstash Kafka `SASL_SSL` startup to fail.

1. **Copy the production env file into `elk/.env`:**

   ```bash
   cp elk/.env.isems-cde elk/.env
   ```

   _(Or edit `elk/.env` manually with `CR2_SIEM_PIPELINE=cr2_siem_kafka.conf`, `CR2_KAFKA_BOOTSTRAP=demo-siem.solution-ai.xyz:9093`, `CR2_KAFKA_TOPIC=cr2.in.cde-kafka`, `CR2_KAFKA_USERNAME=pub.cde-kafka`, and `CR2_KAFKA_PASSWORD`.)_

2. **Ensure `connectors/cr2-ca.pem` exists as a file (not an empty directory):**

   ```bash
   ls -la connectors/cr2-ca.pem
   ```

   If missing or shown as a directory (`drwxr-xr-x`), replace it with the public CR2 CA certificate:

   ```bash
   rmdir connectors/cr2-ca.pem 2>/dev/null || true
   cat <<'EOF' > connectors/cr2-ca.pem
   -----BEGIN CERTIFICATE-----
   MIIBzzCCAXSgAwIBAgIUG5FWbrZOijCXdMz/nIRLtuSNzOkwCgYIKoZIzj0EAwIw
   MzEWMBQGA1UECgwNQ1IyIFNJRU0gZGVtbzEZMBcGA1UEAwwQQ1IyIFNJRU0gZGVt
   byBDQTAeFw0yNjEyMDcxMDE0MzBaFw0zNjEyMDQxMDE0MzBaMDMxFjAUBgNVBAoM
   DUNSMiBTSUVNIGRlbW8xGTAXBgNVBAMMEENSMiBTSUVNIGRlbW8gQ0EwWTATBgcq
   hkjOPQIBBggqhkjOPQMBBwNCAAR7U0IUQkWWcMERFtVAbNsppoYIPhKQL0qwzrGo
   zy7vFYidjk4pHQdcjZHnJA+AgbUO3zJyhTh2wTshBO7VIeoeo2YwZDAdBgNVHQ4E
   FgQUVL2dwvvBFRN2MCkiSYufGsI9gGwwHwYDVR0jBBgwFoAUVL2dwvvBFRN2MCki
   SYufGsI9gGwwEgYDVR0TAQH/BAgwBgEB/wIBADAOBgNVHQ8BAf8EBAMCAQYwCgYI
   KoZIzj0EAwIDSQAwRgIhAMHKViBMxFIwskw4KWNGUVRuydMFzo/JnH6pDvOJs1Kb
   AiEAi4/7W/C72Lshbls9SvxvxmP7JBjk13piNocfeEcq0aE=
   -----END CERTIFICATE-----
   EOF
   chmod 644 connectors/cr2-ca.pem
   ```

3. **Recreate `cde-logstash` from inside `elk/` (or with `--env-file elk/.env`)** so Compose loads `elk/.env` and mounts `cr2_siem_kafka.conf`:

   ```bash
   cd elk && docker compose up -d --force-recreate logstash
   ```

4. **Verify `"name":"kafka"` is active (not `"name":"file"`) after ~25 seconds:**

   ```bash
   # Check Logstash startup & Kafka connection logs
   docker logs --tail 40 cde-logstash | grep -iE "successfully started|kafka|error|warn"

   # Trigger a test Power API call through Kong
   curl -s http://127.0.0.1:8088/v1/schools/power-status -H "X-API-Key: cde-building-power-key-2026" > /dev/null

   # Confirm output plugin is "kafka" and events.out increments
   curl -s http://127.0.0.1:9600/_node/stats/pipelines/cr2-siem | grep -o '"outputs":\[.*'
   ```

### CR2 SIEM Web Portal (Verify Received Events)

> **Internal Reference:** Keep CR2 portal credentials restricted to the CDE Ops team.

| Item                       | Value                                                                               |
| :------------------------- | :---------------------------------------------------------------------------------- |
| **CR2 SIEM Dashboard URL** | `https://demo-siem.solution-ai.xyz/`                                                |
| **Username**               | `eric`                                                                              |
| **Password**               | `Kspro123CR288`                                                                     |
| **Kafka Ingest Endpoint**  | `demo-siem.solution-ai.xyz:9093` (topic: `cr2.in.cde-kafka`, user: `pub.cde-kafka`) |

_(If `https://demo-siem.solution-ai.xyz/` is not showing events, see [Section 7.2](#72-if-cr2-siem-portal-does-not-show-events) below for Kafka diagnostic commands and the `node 1` `advertised.listeners` check.)_

---

## 5. Checking Kong Logs & Alarms Directly (Without ELK)

If ELK is stopped or you want to inspect raw logs/alarms directly on the host:

### 5.1 Kong Gateway Container Access Logs

```bash
# Last 500 lines filtered for Power & Hikvision endpoints
docker logs --tail 500 kong-gateway 2>&1 | grep -E "niagara|power-status|power-events|hikvision"

# Stream live in real time
docker logs -f kong-gateway 2>&1 | grep --line-buffered -E "niagara|power-status|power-events|hikvision"

# Failed requests only (4xx / 5xx)
docker logs --tail 500 kong-gateway 2>&1 | grep -E "niagara|power-status|hikvision" | grep -E " (4[0-9]{2}|5[0-9]{2}) "
```

_(Kong stdout shows client IP, timestamp, HTTP method, URI, and status code — not the JSON alarm payload body.)_

### 5.2 Building API Container Logs

```bash
docker logs --tail 200 cde-building-api 2>&1
```

### 5.3 Actual Recorded Alarms (REST API or PostgreSQL Data Mart)

**Via CDE REST API:**

```bash
# Latest 20 Power / Fire COV events
curl -s "http://127.0.0.1:8088/v1/power-events?limit=20" \
  -H "X-API-Key: cde-building-power-key-2026"

# Latest 20 Hikvision access / door alarm events
curl -s "http://127.0.0.1:8088/v1/hikvision/events?limit=20" \
  -H "X-API-Key: cde-building-power-key-2026"
```

**Directly in PostgreSQL (`cde-datamart-db`):**

```bash
# Last 20 Power / Fire alarms & COV state changes
docker exec -i cde-datamart-db psql -U cdeadmin -d cde_datamart -c "
SELECT event_time, school_id, sensor_id, power_status, alert_type, severity, vendor_raw_value, is_simulated
FROM silver.fact_power_events
ORDER BY event_time DESC
LIMIT 20;
"

# Last 20 Hikvision Door alarms & access events
docker exec -i cde-datamart-db psql -U cdeadmin -d cde_datamart -c "
SELECT happen_time, school_id, door_id, door_name, event_name, door_state, severity, is_history, is_simulated
FROM silver.fact_hikvision_events
ORDER BY happen_time DESC
LIMIT 20;
"
```

---

## 6. Verifying Live Delivery on Production MQ from Your Laptop (Cloudflare WSS)

To verify end-to-end from your laptop that Kong + `cde-building-api` are publishing live events and retained snapshots to **Production Mosquitto MQ** (`wss://isems-office-cde-mq.somesolutions.xyz:443`), subscribe using the read-only Digital Twin account (`dt-power-sub`):

### 6.1 Listen to Power Monitoring Topics (`schools/+/power/#`)

```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/#"
```

### 6.2 Listen to HikCentral Access Control Topics (`schools/+/access/#`)

_(Run in a second terminal if you want to monitor both verticals simultaneously.)_

```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/access/#"
```

### 6.3 Send Test Events Through Production Kong from Your Laptop

In a separate PowerShell terminal, trigger a test Power or Access event through **Production Kong** (`https://isems-office-cde.somesolutions.xyz`) and watch it appear live in both your MQ listener above and Kibana Discover:

**Power Monitoring — Fault (`CRITICAL`: SCECO L1 Fail + Fire Alarm, Boys School):**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Alarm","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Power Monitoring — Recovery (`NORMAL` / `MAINS`, Boys School):**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**HikCentral Access Control — Force Open Alarm (`198657` `CRITICAL`, Boys School Door 01):**

```powershell
$ts=(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"); $id=Get-Date -Format "yyyyMMddHHmmssfff"
@"
{"method":"OnEventNotify","params":{"sendTime":"$ts","ability":"event_acs","events":[{"eventId":"BOYS-FORCE-$id","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":198657,"status":0,"happenTime":"$ts","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}
"@ | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

_(For the full automated reset/fault/restore script, run `.\building\scripts\demo_power_and_access.ps1`, or see [`docs/3rd Party Integrations/testing-and-reset-scripts.md`](3rd%20Party%20Integrations/testing-and-reset-scripts.md) for Girls School & reset payloads.)_

### 6.4 What to Expect

- **Immediately upon connecting:** the broker replays the latest **retained** snapshot(s) on `schools/{school_id}/power/status` (or `schools/{school_id}/access/status`), confirming MQ connectivity and current state.
- **When a new alarm / state change hits Kong:**
  - **Power Monitoring:** prints granular CloudEvent(s) on `schools/{school_id}/power/{sensor_id}/events` plus an updated snapshot on `schools/{school_id}/power/status`. _(Routine 10-second Niagara heartbeats with no state change are filtered by COV deduplication and do not spam `.../events`.)_
  - **HikCentral Access (`isHistory: 0`):** prints live PII-masked events on `schools/{school_id}/access/{door_id}/events` plus the updated retained `schools/{school_id}/access/status`. _(Cached replays with `isHistory: 1` are stored in the Data Mart only and suppressed from MQ.)_
- **Visual Browser Alternative:** Open [`docs/3rd Party Integrations/power_digital_twin_simulator.html`](3rd%20Party%20Integrations/power_digital_twin_simulator.html) with the **Production Cloudflare** preset to watch both Power and Access MQ streams live in the UI.

---

## 7. End-to-End Debugging & Verification Checklist (Kibana, Logstash & CR2 Kafka)

### 7.1 If Kibana Does Not Show Your Test Trigger (`Section 6.3`)

1. **Check the Kibana UI Time Picker First:**
   - Ensure the top-right time range is set to **Last 15 minutes** (or **Today**) — not a frozen absolute date range from an earlier session — and click **Refresh** (or enable **Refresh every `5` seconds**).
   - Use the broad KQL query `log_source: "kong-gateway"` or `log_source: "kong-gateway" and request.uri: *niagara*`.
   - **Reading results at a glance:**
     - `latencies.proxy > 0` + `consumer.username: cde-building-power-client` = authenticated & processed by `cde-building-api`.
     - `latencies.proxy: -1` + no `consumer.username` = rejected at Kong (`404` wrong path / browser `GET`, or `401` missing/wrong `X-API-Key`).
     - `request.headers.cdn-loop: cloudflare` / `request.headers.host: isems-office-cde.somesolutions.xyz` = arrived from outside over Cloudflare (local tests show `127.0.0.1:8088`).

2. **Run the Server Hop-by-Hop Diagnostic Block (`/opt/cde`):**

   ```bash
   echo "=== 1. ELK & Kong Container Status ==="
   docker ps -a --format "table {{.Names}}\t{{.Status}}" | grep -E "NAMES|cde-|kong-"

   echo "=== 2. Elasticsearch Health & Latest Indices (check today's date) ==="
   curl -s http://127.0.0.1:9200/_cluster/health; echo ""
   curl -s "http://127.0.0.1:9200/_cat/indices/cde-*?v&s=index:desc" | head -n 15

   echo "=== 3. Kong tcp-log Plugin & Recent Kong Logs ==="
   curl -s http://127.0.0.1:8001/plugins | grep -o '"name":"tcp-log"[^}]*}'
   docker logs --tail 20 kong-gateway 2>&1 | grep -iE "niagara|power-status|tcp-log|logstash|error"

   echo "=== 4. Logstash Pipeline Stats & Recent Errors/Warnings ==="
   curl -s http://127.0.0.1:9600/_node/stats/pipelines/main | grep -o '"events":{[^}]*}'
   curl -s http://127.0.0.1:9600/_node/stats/pipelines/cr2-siem | grep -o '"queue":{[^}]*}'
   docker logs --tail 40 cde-logstash 2>&1 | grep -iE "error|warn|queue|full|unavailable|kafka|elasticsearch" | tail -n 20
   ```

### 7.2 If CR2 SIEM Portal Does Not Show Events

Run these 3 checks on the production server (`/opt/cde`):

```bash
echo "=== 1. cr2-siem Pipeline Output & Queue Stats ==="
curl -s http://127.0.0.1:9600/_node/stats/pipelines/cr2-siem | grep -o '"events":{[^}]*}\|\"outputs\":\[[^]]*\]\|\"queue\":{[^}]*}'

echo "=== 2. Recent Logstash Kafka / CR2 Logs ==="
docker logs --tail 40 cde-logstash 2>&1 | grep -iE "kafka|cr2|node 1|timeout|error|warn|cluster"

echo "=== 3. Confirm what IP CR2 Kafka node 1 is advertising ==="
cd /opt/cde/connectors && uv run python send_cr2_log.py --test --debug 2>&1 | grep -iE "172\.31|demo-siem|broker|fail|delivered|timeout" | tail -n 15
```

#### Common Findings & Fixes

- **Output plugin shows `"name":"file"` instead of `"name":"kafka"`:**
  Logstash is still mounted in staging mode (`cr2_siem_staging.conf`). Ensure `elk/.env` has `CR2_SIEM_PIPELINE=cr2_siem_kafka.conf` and recreate Logstash with `--env-file`:
  ```bash
  docker compose --env-file /opt/cde/elk/.env -f /opt/cde/elk/docker-compose.yml up -d --force-recreate logstash
  ```
- **Logstash fails to start on `/etc/logstash/cr2-ca.pem`:**
  Docker auto-created an empty directory because `*.pem` is gitignored. See Section 4 Mode B Step 2 (`rmdir connectors/cr2-ca.pem` and write the public CA cert file).
- **Logstash authenticates (`Successfully logged in.` / `Cluster ID: TVyxu19Gu9cJdHnXU6NB0Q`) but logs:**
  ```text
  [WARN][org.apache.kafka.clients.NetworkClient][cr2-siem] Connection to node 1 (172.31.40.5/172.31.40.5:9093) could not be established. Broker may not be available.
  [INFO][logstash.outputs.kafka][cr2-siem] producer send failed, will retry sending {:exception=>Java::OrgApacheKafkaCommonErrors::TimeoutException, :message=>"Topic cr2.in.cde-kafka not present in metadata after 60000 ms."}
  ```

  - **Root cause (CR2 broker side):** CDE TLS + SCRAM-SHA-512 auth succeeded, **but CR2's Kafka broker advertised its AWS private VPC IP (`172.31.40.5:9093`) for `node 1`**, which is unreachable over the public internet.
  - **Fix (CR2 team):** Update the CR2 Kafka broker's external `advertised.listeners` from `172.31.40.5:9093` to `SASL_SSL://demo-siem.solution-ai.xyz:9093` (or `54.255.55.41:9093`) and restart the broker.
- **`send_cr2_log.py --test --debug` succeeds on a laptop (`[SENT] ... offset=...`), but `cde-logstash` still retries `172.31.40.5:9093`:**
  - **Root cause:** Java's `KafkaProducer` inside a long-running `cde-logstash` container caches the stale `node 1` broker address (`172.31.40.5:9093`) from before CR2 updated `advertised.listeners`.
  - **Fix (CDE server):** Restart `cde-logstash` to flush cached broker metadata and fetch the updated `demo-siem.solution-ai.xyz:9093` listener:
    ```bash
    docker restart cde-logstash
    ```
- **Direct Laptop Probe to Confirm What IP CR2 Is Advertising Right Now (PowerShell):**
  ```powershell
  uv run --project c:\Projects\cde\connectors python c:\Projects\cde\connectors\send_cr2_log.py --test --debug
  ```
  Look for `sasl_ssl://demo-siem.solution-ai.xyz:9093/1: Added new broker with NodeId 1` -> `Connecting to ipv4#54.255.55.41:9093` -> `[SENT] CR2 test message -> topic=cr2.in.cde-kafka partition=... offset=...`.
- **Healthy `cde-logstash` Kafka Delivery Signature (What Good Looks Like):**
  ```text
  [INFO][org.apache.kafka.clients.Metadata][cr2-siem] Cluster ID: TVyxu19Gu9cJdHnXU6NB0Q
  [INFO][org.apache.kafka.clients.producer.internals.TransactionManager][cr2-siem] ProducerId set to <id> with epoch 0
  [INFO][org.apache.kafka.clients.Metadata][cr2-siem] Resetting the last seen epoch of partition cr2.in.cde-kafka-0 ...
  ```
  On **`https://demo-siem.solution-ai.xyz/`**, each Kong Power API call produces **2 green `App reported success` lines** under `cde-building-power-client` (Path A Kong `api-gateway` + Path B Building API `building-api` direct CR2 audit) with `0` under `Refused by CR2`.

### 7.3 End-to-End Public Cloudflare Verification (Tests Kong + MQ + Kibana + CR2 Together)

Run against the **public Cloudflare URL** (`https://isems-office-cde.somesolutions.xyz`) instead of `127.0.0.1:8088` to verify the entire external path at once:

**Public `GET` Power Status Read:**

```powershell
# Windows PowerShell (laptop)
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/schools/power-status -H "X-API-Key: cde-building-power-key-2026"
```

```bash
# Linux / Bash (server)
curl -s https://isems-office-cde.somesolutions.xyz/v1/schools/power-status -H "X-API-Key: cde-building-power-key-2026"
```

**Public `POST` Power Fault Trigger (verifies MQ live push + Kibana + CR2 `alert_sent`):**

```powershell
# Windows PowerShell (laptop)
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Alarm","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

```bash
# Linux / Bash (server)
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Alarm","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

**Expected simultaneous results:**

1. **Production MQ listener (`Section 6.1`):** Immediately prints `schools/MOE_BOYS_SCHOOL/power/.../events` + updated retained `schools/MOE_BOYS_SCHOOL/power/status`.
2. **Kibana Discover (`http://127.0.0.1:5601/app/discover`):** Shows `request.headers.host: isems-office-cde.somesolutions.xyz`, `consumer.username: cde-building-power-client`, and `latencies.proxy > 0`.
3. **CR2 SIEM Portal (`https://demo-siem.solution-ai.xyz/`):** Shows green `App reported success` entries for `cde-building-power-client` (both Kong `api_call` and Building API `alert_sent` / `data_access`).

### 7.4 Recognizing Common 3rd-Party Client Onboarding Mistakes in Logs

- **Client opens the `POST` update URL in a web browser instead of sending `POST`:**
  Kong logs show `GET /v1/niagara/power-status/...` -> `404` followed by `GET /favicon.ico` -> `404` with a `Chrome`/`Mozilla` User-Agent and `latencies.proxy: -1`. Remind the client that `/v1/niagara/...` is **`POST`-only** with `Content-Type: application/json` and `X-API-Key: cde-building-power-key-2026`.
- **Checking external client country/IP in Kibana:**
  Pin `request.headers.cf-ipcountry`, `client_ip`, `request.method`, `request.uri`, and `response.status` in Discover with filter `log_source: "kong-gateway" and request.headers.host: "isems-office-cde.somesolutions.xyz"`.

---

## Related Documentation

- [ELK Stack Runbook](../elk/readme.md)
- [CR2 SIEM Kafka Connector & Cutover Guide](../connectors/readme.md)
- [Production CDE & MQ URLs Quick Reference](3rd%20Party%20Integrations/urls.md)
- [Power & Access Testing & Reset Scripts](3rd%20Party%20Integrations/testing-and-reset-scripts.md)
