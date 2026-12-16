To build a connector for HikCentral Professional (HCP) OpenAPI V3.1.1 that subscribes to Access Control events and integrates with the Section 5.9 Access Control endpoints, implement the following architecture and workflow.

---

### 1. Platform Prerequisites & Partner Setup

Before writing code, ensure the HikCentral server is configured to accept API requests:

- **License Verification:** Confirm the **Third-Party Integration** license is enabled in HikCentral.

- **Enable OpenAPI Gateway:** In the HikCentral Web Client, navigate to `System Configuration → Third-Party Integration → OpenAPI Gateway` and toggle **Open API** on.

- **Create an Integration Partner:** Click **Add** under Integration Partner to generate your credentials:

- **Linked User:** Select an HCP user (e.g., `admin`)—all API calls inherit this user's permissions.

- **Credentials:** Record the generated `Integration Partner Key` (**AppKey**) and `Integration Partner Secret` (**AppSecret**).

- **Authorized APIs:** Select the **Alarm and Event API**, **Access Control API**, **Logical Resources API**, and **Physical Resources API** modules.

---

### 2. Authentication & Request Signing (AK/SK)

All requests to HikCentral OpenAPI use **HTTPS POST** (`https://[serverAddress]:[serverPort]/artemis/api/...`) with UTF-8 JSON payloads and require HMAC-SHA256 signature authentication in the HTTP headers.

1. **Construct Required Headers:**

- `Accept`: `application/json`

- `Content-Type`: `application/json;charset=UTF-8`

- `X-Ca-Key`: Your `AppKey`

- `X-Ca-Timestamp`: Current UTC timestamp in milliseconds

- `X-Ca-Nonce`: A unique UUID per request (for anti-replay)

- `X-Ca-Signature-Headers`: Comma-separated, alphabetically sorted list of custom headers included in the signature (e.g., `x-ca-key,x-ca-nonce,x-ca-timestamp`)

- `userId`: Included in the request header for most endpoints (1–32 characters, e.g., `admin`)

2. **Build the Signature String:**
   Concatenate the following components separated by `\n` (do not include spaces around header colons):

```text
POST
application/json
application/json;charset=UTF-8
x-ca-key:<Your_AppKey>
x-ca-nonce:<Generated_UUID>
x-ca-timestamp:<Epoch_Milliseconds>
/artemis/api/<endpoint_uri>

```

(Note: If you include `Content-MD5` or `Date` headers, they must be placed on separate lines between `Accept` and `Content-Type` or after `Content-Type` respectively; if omitted, omit their `\n` lines.)

3. **Compute `X-Ca-Signature`:**
   Hash the signature string using **HmacSHA256** with your `AppSecret` as the key, then **Base64-encode** the resulting digest and pass it in the `X-Ca-Signature` header.

---

### 3. Event Subscription & Webhook Listener Setup

HikCentral pushes real-time events via RESTful callbacks (`OnEventNotify`) to an HTTP/HTTPS webhook listener hosted by your connector.

1. **Expose a Webhook Receiver Endpoint:** HTTP/HTTPS POST.
   Stand up a lightweight web endpoint on your connector (e.g., `https://<connector-ip>:<port>/eventRcv`) capable of receiving JSON payloads.
   _Verification:_ Your endpoint must immediately return HTTP status `200` upon receipt and process the payload asynchronously in a background thread/queue; otherwise, HikCentral marks the push as failed and retries (caching up to 500 events for 24 hours).

2. **Select Section A.3 Event Type Codes:** Appendix A.3.1 & A.3.2.
   Compile the decimal `eventTypes` array (up to 256 codes per subscription) from Section A.3:

- **Card Swiping Events (A.3.1):** e.g., `196893` (Access Granted by Face), `198914` (Access Granted by Card), `110025` (Access Granted via QR Code), `110026` (Access Granted by Palm Print/Vein), `197151` (Access Denied by Face), `197635` (No Access Level Assigned).

- **Door Alarms (A.3.2):** e.g., `80001` (Access Granted by Valid Card), `80005` (Exit Button Pressed), `80121` (Tailgating), `198657` (Force Accessing), `198913` (Door Open), `199169` (Door Closed).

3. **Subscribe via Event Service API:** POST /artemis/api/eventService/v1/eventSubscriptionByEventTypes.
   Send a signed POST request registering your webhook URL (`eventDest`) and the selected `eventTypes`. You can optionally pass a `token` string, which HikCentral will include in the HTTP header of subsequent event pushes for verification.
   _Verification:_ Confirm the API returns `"code": "0"`, then call `POST /artemis/api/eventService/v1/eventSubscriptionView` to verify your active subscription list.

---

### 4. Parsing Incoming Event Payloads

When an event triggers, HikCentral sends a JSON payload matching your provided text file (`OpenAPI Access Control event.txt`) and Appendix A.1.1:

```json
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2023-05-10T14:08:45+04:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "C6E8DDF8B1184373989E5367F9BCD13B",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 196893,
        "status": 0,
        "happenTime": "2023-05-10T14:08:11+04:00",
        "data": {
          "cardNo": "18446744073609551872",
          "personId": "4",
          "personCode": "1234567",
          "personType": "0",
          "checkInAndOutType": 0,
          "picUri": "Vsm://PHQG#20230502#20230502_155524233.d:2686437:51142",
          "temperatureData": "",
          "temperatureStatus": 0,
          "wearMaskStatus": 2,
          "readerIndexCode": "1",
          "readerName": "Cardreader 01"
        }
      }
    ]
  },
  "isHistory": 0
}
```

**Key Fields to Map in Your Connector:**

- **Event Routing & Deduplication:** `params.ability` (`event_acs`), `events[].eventId` (UUID; deduplicate retries using this ID), `events[].eventType` (matches A.3 code), and `isHistory` (`0` = real-time, `1` = cached replay).

- **Resource Identification:** `events[].srcIndex` (corresponds to `doorIndexCode`) and `events[].srcName`.

- **Person & Credential Details (`events[].data`):** `personId` (internal system ID), `personCode` (custom employee ID), `personType` (`"0"` = employee, `"1"` = visitor, added in V3.1.1), `cardNo`, and `checkInAndOutType` (`0`–`6` for attendance states).

- **Capture Image:** If `picUri` is populated (e.g., `Vsm://...`), pass it to the event picture endpoint (`POST /artemis/api/acs/v1/event/pictures`) to retrieve the Base64 snapshot.

---

### 5. Section 5.9 Access Control Endpoints & Supporting APIs

To operate doors, query historical records, and manage access privileges, integrate the following endpoints:

#### Prerequisite Resource Discovery (Section 5.3.5)

Before calling Section 5.9 endpoints, fetch your `doorIndexCode` values using:

- `POST /artemis/api/resource/v1/acsDoor/acsDoorList` (paginated list of all doors/access points).

#### Door Control & Historical Events (Section 5.9.1 – 5.9.3)

| Operation               | Endpoint                                  | Key Request Parameters                                                                                                                                    |
| ----------------------- | ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Remote Door Control** | `POST /artemis/api/acs/v1/door/doControl` | `doorIndexCodes` (array, max 10), `controlType` (`0`: remain open, `1`: close, `2`: open, `3`: remain closed), `controlDirection` (`0`: entry, `1`: exit) |

|
| **Query Access Logs** | `POST /artemis/api/acs/v1/door/events` | `startTime`, `endTime` (ISO 8601, max 31-day span), `pageNo`, `pageSize` (max 500), plus at least one of `eventType`/`eventTypes`, `personName`, `personId`, or `personCode`

|
| **Download Event Photo** | `POST /artemis/api/acs/v1/event/pictures` | Header: `domainId` (`0`: LAN, `1`: WAN); Body: `picUri` (from event webhook or `/door/events`)

|

#### Access Level & Privilege Management (Section 5.9.4 – 5.9.12)

If your connector also provisions user permissions to doors:

1. **Get Access Schedules:** `POST /artemis/api/acs/v1/schedule/accessSchedule/get` (retrieves schedule `indexCode`, e.g., `1` for all-day).

2. **Manage Access Levels (Privilege Groups):**

- List: `POST /artemis/api/acs/v1/privilege/group` (`type`: `1` for access control, `2` for visitor)

- Create / Update / Delete: `POST /artemis/api/acs/v1/privilege/group/add`, `/update`, or `/delete` (links `doorIndexCode`s in `ElementList` with a `timeSchedule`)

3. **Assign / Unassign Persons:**

- Add: `POST /artemis/api/acs/v1/privilege/group/single/addPersons` (pass `privilegeGroupId`, `type: 1`, and `list` of `id` or `personCode`)

- Remove: `POST /artemis/api/acs/v1/privilege/group/single/deletePersons`

- List Assigned Persons: `POST /artemis/api/acs/v1/privilege/group/single/personList`

4. **Verify & Reapply Sync to Hardware:**

- Check sync status: `POST /artemis/api/acs/v1/auth/applicationResult` (`applicationResultType`: `1` for counts, `2` for device error details; `type`: `1`)

- Force re-sync if failed: `POST /artemis/api/visitor/v1/auth/reapplication` (`ImmediateDownload`: `0` to include failed items, `personIds`, `doorIndexCodes`)

---

### 6. Connector Best Practices & Constraints

- **Unsubscribe on Shutdown:** Call `POST /artemis/api/eventService/v1/eventUnSubscriptionByEventTypes` with your subscribed `eventTypes` array if decommissioning the connector or changing callback URLs.

- **Rate Limiting:** Avoid rapid sequential control commands (`/door/doControl`) to the same controller, as hardware interaction introduces latency.

- **Time Format:** Always format timestamps in ISO 8601 with timezone offset (e.g., `2026-12-16T09:30:00+08:00`).

---

## 7. CDE Architecture & Integration Summary

Unlike Niagara Power Monitoring's 10-second polling/snapshot push, **HikCentral Professional (HCP)** is **event-driven and bidirectional**:

* **Inbound (HCP → CDE Webhook Push):** HCP pushes real-time access swipes and door alarms (`OnEventNotify`) to a CDE webhook endpoint. CDE must return HTTP `200 OK` immediately and process asynchronously; otherwise HCP retries (caching up to 500 events for 24h).
* **Outbound (CDE → HCP Signed REST):** CDE calls HCP's `/artemis/api/...` endpoints using **AK/SK HMAC-SHA256 signing** to register/remove webhook subscriptions, discover doors (`acsDoorList`), fetch event photos (`picUri`), backfill missed history (`/door/events`), and (if in scope) trigger remote door control (`/door/doControl`) or manage privileges.

![HikCentral Access Control — CDE Brick & Digital Twin Pipeline](HikCentral%20Access%20Control%20Digital%20Twin%20Pipeline.png)
*Figure 1: End-to-end HikCentral Pro Access Control pipeline — `OnEventNotify` webhook & AK/SK OpenAPI through Kong (`:8088`) into `cde-building-api` (`:8095`), `eventId` deduplication, PII masking, `isHistory` guard, Medallion Data Mart persistence, and dual-mode Digital Twin delivery via `cde-mosquitto` WSS and REST.*

---

## 8. Data Mart, Brick Ontology & Digital Twin Design

### 8.1 Data Mart Medallion Tables (`cde_datamart` PostgreSQL + MinIO)

| Layer | Storage / Table | Purpose |
| :--- | :--- | :--- |
| **Ontology & KG** | `ontology.brick_entity_mapping`, `kg.nodes`, `kg.edges` (`hikvision_moe_access.ttl`) | Maps `doorIndexCode` / `srcIndex` & `readerIndexCode` to `brick:Access_Control_Equipment` & `brick:Access_Reader`, with `brick:feeds` edges from school power panels (`Main_UPS` → Access Controller) for cross-vertical outage correlation. |
| **Bronze (Raw)** | `raw.hikvision_events` + MinIO `s3://lake-raw/building/hikvision/dt=YYYY-MM-DD/*.json.gz` | Immutable raw `OnEventNotify` payloads with `UNIQUE (event_id)` deduplication and quarantine flag for unmapped doors. |
| **Silver (Curated)** | `silver.fact_hikvision_events` + `silver.door_latest_status` | Normalized access swipes & door alarms (with Brick URIs, `event_category`, `severity`, `is_history`) plus O(1) current state per door (`open`/`closed`/`forced`/`offline`). |
| **Gold (Published)** | `smart_building.gold_hikvision_access_rollups` | Hourly/daily KPIs per school & door: `granted_count`, `denied_count`, `forced_open_count`, `tailgating_count`, `unique_persons`, and latest door status for Grafana BI. |

### 8.2 Dual-Mode Digital Twin Delivery (Same Pattern as Niagara Power)

* **Tier 1 — Real-Time Push via Mosquitto WSS (`wss://isems-office-cde-mq.somesolutions.xyz:443`):**
  * `schools/{school_id}/access/status` (`QoS 1`, **`retain=True`**) — aggregated latest state of all doors per school (`OPEN`, `CLOSED`, `FORCED_OPEN`, `TAILGATING`, `ACCESS_DENIED`).
  * `schools/{school_id}/access/{door_id}/events` (`QoS 1`, `retain=False`) — live event feed for real-time 3D door highlights & alarm toasts (only published when `isHistory == 0`).
  * Provision a scoped read-only Mosquitto ACL (`schools/+/access/#`) for the Digital Twin subscriber (`keepalive = 45s` for Cloudflare Tunnel).
* **Tier 2 — CDE REST API via Kong (`https://isems-office-cde.somesolutions.xyz`):**
  * `GET /v1/hikvision/doors/status?school_id=...` — initial 3D scene hydration & 30–60s reconciliation.
  * `GET /v1/hikvision/events?school_id=...&door_id=...&from=...&to=...&limit=50` — paginated historical access/alarm timeline.
  * `GET /v1/hikvision/events/{event_id}/picture` — on-demand authenticated proxy to fetch the Base64 snapshot from HCP via `picUri` (avoid pushing photos over MQTT).
  * `GET /v1/datamart/hikvision/{school_id}/summary?granularity=HOURLY|DAILY` — Gold KPI rollups.
  * *(Optional, if active control is approved)* `POST /v1/hikvision/doors/{door_id}/control` — authenticated remote open/close proxy with per-door rate limiting and CR2 SIEM audit logging.

---

## 9. Security, Privacy & Production Safeguards

* **PII Minimization on Broadcast MQ:** Do **not** publish raw `cardNo` or Base64 face capture images onto MQTT topics. Publish door status, `eventId`, `eventType`, `severity`, and masked/non-sensitive metadata on MQ; serve snapshots and full person details only via authenticated REST (`X-API-Key` + CR2 SIEM audit log).
* **Historical Replay Guard (`isHistory: 1`):** When HCP replays cached events after a network drop (`"isHistory": 1`), persist them into Bronze/Silver/Gold for complete audit history, but **suppress** live iMOPS alert tickets and live DT alarm popups.
* **Webhook Verification:** Configure an optional shared `token` when calling `eventSubscriptionByEventTypes` so `cde-building-api` verifies every incoming webhook header alongside Kong `key-auth` / IP allowlisting.
* **Cloudflare Edge Rules:** Add a **WAF Skip rule** for `POST /v1/hikvision/events` (scoped to HCP egress IP) and **Cache Bypass** for `/v1/hikvision/*`.

---

## 10. CDE Implementation Plan (Files to Add / Update)

| Step | Component / File | Action |
| :--- | :--- | :--- |
| **1. Brick Ontology** | `building/ontology/hikvision_moe_access.ttl` | Model Boys & Girls School doors/readers (`brick:Access_Control_Equipment`, `brick:Access_Reader`, `brick:Alarm`, `brick:Status`) + `brick:feeds` links from `Main_UPS`. |
| **2. DB Schema & Models** | `building/db/schema.sql`, `building/src/models.py` | Add `raw.hikvision_events`, `silver.fact_hikvision_events`, `silver.door_latest_status`, `smart_building.gold_hikvision_access_rollups`, and Pydantic models. |
| **3. HCP Client + Webhook Adapter** | `building/src/hikvision_client.py`, `building/src/hikvision_adapter.py` | Implement AK/SK HMAC-SHA256 signing, startup subscribe / shutdown unsubscribe, door discovery, event code classification, `eventId` dedup, `isHistory` guard, and MQ publishing. |
| **4. FastAPI, Kong & MQ** | `building/src/api.py`, `apigw/scripts/setup_building_power.*`, `MQ/scripts/setup_building_power_acl.*` | Expose `/v1/hikvision/*` routes through Kong (with CORS + key-auth) and add `schools/+/access/#` Mosquitto ACLs. |
| **5. Automated Tests** | `building/tests/test_hikvision.py` | Verify AK/SK HMAC-SHA256 signing vector, `OnEventNotify` webhook parsing, `eventId` dedup, `isHistory=1` alert suppression, Brick SHACL, MQ payloads, and DT REST endpoints. |

---

## 11. Pre-Implementation Confirmation Checklist (HikCentral Admin / MoE)

Confirm these items before starting live integration:

| # | Question | Owner | Impact |
| :--- | :--- | :--- | :--- |
| 1 | **License & OpenAPI Gateway:** Confirm `Third-Party Integration` license is active and OpenAPI Gateway is enabled in HCP Web Client. | HikCentral Admin | Hard prerequisite for all OpenAPI calls and event push. |
| 2 | **HCP Credentials & Endpoint:** Provide HCP server `https://<host>:<port>`, `AppKey`, `AppSecret`, linked `userId`, and confirm authorized modules (Alarm & Event, Access Control, Logical/Physical Resources). | HikCentral Admin | Required for AK/SK signing and event subscription. |
| 3 | **Two-Way Network Reachability:** Confirm HCP can reach `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events` (or LAN Kong `:8088`), AND CDE can reach HCP's `/artemis/api/*` endpoint. | Network / Infra | Required for webhook delivery, subscription registration, door discovery, and photo downloads. |
| 4 | **Functional Scope (Monitor-Only vs. Active Control):** Does MoE need **monitoring only** (live door swipes/alarms, logs, photos for Data Mart & Digital Twin) or also **remote door unlock** (`/door/doControl`) and **user privilege provisioning**? | MoE Ops / Security | Determines whether write/control endpoints and RBAC safeguards are enabled. |
| 5 | **Event Codes & Door Inventory:** Confirm the exact Section A.3 `eventTypes` list to subscribe to and which doors belong to Boys School vs. Girls School (`doorIndexCode` mapping). | HikCentral Admin / DT Team | Populates subscription list and `hikvision_moe_access.ttl` Brick mapping. |
| 6 | **PII & Photo Policy:** Confirm whether `personCode`, `cardNo`, and face capture snapshots (`picUri`) are allowed to be displayed in the Digital Twin / dashboard or must be masked/restricted. | MoE Security / Compliance | Governs payload redaction and photo proxy access control. |

---

## 12. Deployment, MQ Provisioning & End-to-End Test Scripts

### 12.1 Apply Changes to CDE, Data Mart, Kong & MQ

#### Windows PowerShell (Local Docker)

```powershell
# 1. Update Mosquitto ACLs (adds schools/+/access/# to school-power-pub and read-only dt-power-sub)
.\MQ\scripts\setup_building_power_acl.ps1

# 2. Apply Data Mart DDL (raw.hikvision_events, silver.fact_hikvision_events, silver.door_latest_status,
#    smart_building.gold_hikvision_access_rollups), sync hikvision_moe_access.ttl & rebuild cde-building-api
.\building\scripts\deploy_building.ps1 -EnableMqtt

# 3. Register /v1/hikvision route (+ CORS + key-auth) in Kong Gateway
.\apigw\scripts\setup_building_power.ps1
```

#### Production Linux Server (`/opt/cde` — Fronted by Cloudflare)

```bash
cd /opt/cde
git pull
chmod +x MQ/scripts/*.sh building/scripts/*.sh apigw/scripts/*.sh

# 1. Append schools/+/access/# ACLs (preserves existing prod MQ users)
./MQ/scripts/setup_building_power_acl.sh \
  school-power-pub 'PowerPub!2026' \
  cde-building-sub 'BuildingSub!2026' \
  'schools/+/power/#' \
  dt-power-sub 'DtPowerSub!2026'

# 2. Apply schema.sql + sync hikvision_moe_access.ttl + rebuild cde-building-api
./building/scripts/deploy_building.sh --enable-mqtt

# 3. Register /v1/hikvision route in Kong Gateway
./apigw/scripts/setup_building_power.sh 'cde-building-power-key-2026'
```

*(Optional — enable outbound AK/SK calls to HikCentral in `building/.env` once HCP credentials are issued:)*
```bash
cat <<'EOF' >> building/.env
HIKVISION_ENABLED=true
HIKVISION_BASE_URL=https://<HCP_HOST>:<HCP_PORT>
HIKVISION_APP_KEY=<YOUR_APP_KEY>
HIKVISION_APP_SECRET=<YOUR_APP_SECRET>
HIKVISION_USER_ID=admin
HIKVISION_WEBHOOK_TOKEN=<OPTIONAL_SHARED_TOKEN>
EOF
```

---

### 12.2 Step 1 — Listen to Access Control Topics on MQ (Terminal 1)

*(Visual option: Open [power_digital_twin_simulator.html](power_digital_twin_simulator.html) in Chrome/Edge — it boots via `GET /v1/hikvision/doors/status`, subscribes live to `schools/+/access/#`, and includes 1-click **Face Granted / Door Closed / Access Denied / Force Open** buttons.)*

```powershell
# Local Docker WS (:9002)
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host 127.0.0.1 --port 9002 --transport websockets -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/access/#"

# Production Cloudflare WSS (:443)
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/access/#"
```

---

### 12.3 Step 2 — End-to-End Webhook, Data Mart & REST Verification (PowerShell — Terminal 2)

*(Replace `http://localhost:8088` with `https://isems-office-cde.somesolutions.xyz` for Production Cloudflare.)*

#### 1. Send Sample `OnEventNotify` — Face Access Granted (`196893`, Door 01)

```powershell
@'
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2026-12-16T14:08:45+08:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "C6E8DDF8B1184373989E5367F9BCD13B",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 196893,
        "status": 0,
        "happenTime": "2026-12-16T14:08:11+08:00",
        "data": {
          "cardNo": "18446744073609551872",
          "personId": "4",
          "personCode": "1234567",
          "personType": "0",
          "checkInAndOutType": 0,
          "picUri": "Vsm://PHQG#20230502#20230502_155524233.d:2686437:51142",
          "readerIndexCode": "1",
          "readerName": "Cardreader 01"
        }
      }
    ]
  },
  "isHistory": 0
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/hikvision/events -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Expected:** `"processed": 1`, `"door_id": "HIK-DOOR-7"`, `"card_no_masked": "****1872"`. Terminal 1 receives `schools/MOE_BOYS_SCHOOL/access/HIK-DOOR-7/events` (masked card, no raw photo) and retained `schools/MOE_BOYS_SCHOOL/access/status`.

#### 2. Re-Send Exact Same Payload (Verify `eventId` Deduplication)

Run Step 1 again. **Expected:** `"processed": 0, "deduplicated": 1` and **zero** duplicate MQ messages.

#### 3. Trigger Critical Door Alarm — Force Accessing (`198657`)

```powershell
@'
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2026-12-16T14:10:05+08:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "HIK-FORCE-ALARM-0001",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 198657,
        "status": 0,
        "happenTime": "2026-12-16T14:10:00+08:00",
        "data": {
          "readerIndexCode": "1",
          "readerName": "Cardreader 01"
        }
      }
    ]
  },
  "isHistory": 0
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/hikvision/events -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Expected:** `"event_category": "DOOR_ALARM"`, `"door_state": "FORCED_OPEN"`, `"severity": "CRITICAL"`, instant retained MQ push.

#### 3b. Clear Alarm — Door Closed (`199169` → `CLOSED` / `NORMAL`)

```powershell
@'
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2026-12-16T14:11:00+08:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "HIK-DOOR-CLOSED-0001",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 199169,
        "status": 0,
        "happenTime": "2026-12-16T14:11:00+08:00",
        "data": { "readerIndexCode": "1", "readerName": "Cardreader 01" }
      }
    ]
  },
  "isHistory": 0
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/hikvision/events -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

*(Note: Change `eventId` whenever re-running any webhook command above, otherwise CDE deduplicates the repeat.)*

#### 4. Send Historical Replay (`"isHistory": 1` — Verify Live Alert Suppression)

```powershell
@'
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2026-12-16T14:12:00+08:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "HIK-HIST-REPLAY-0001",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 80121,
        "status": 0,
        "happenTime": "2026-12-16T14:05:00+08:00",
        "data": { "readerName": "Cardreader 01" }
      }
    ]
  },
  "isHistory": 1
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/hikvision/events -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Expected:** `"processed": 1, "is_history": true`, `"mqtt_published_topics": []` (persisted to Data Mart without triggering live MQ popups).

#### 5. Query Digital Twin REST APIs, Gold Data Mart & Cross-Vertical KG

```powershell
# Digital Twin latest door status snapshot
curl.exe -s "http://localhost:8088/v1/hikvision/doors/status?school_id=MOE_BOYS_SCHOOL" -H "X-API-Key: cde-building-power-key-2026"

# Historical access & door alarm events (Silver)
curl.exe -s "http://localhost:8088/v1/hikvision/events?school_id=MOE_BOYS_SCHOOL&limit=20" -H "X-API-Key: cde-building-power-key-2026"

# Gold Data Mart hourly access KPIs
curl.exe -s "http://localhost:8088/v1/datamart/hikvision/MOE_BOYS_SCHOOL/summary?granularity=HOURLY" -H "X-API-Key: cde-building-power-key-2026"

# Cross-vertical KG impact: Main UPS -> Door 01 -> Cardreader 01
curl.exe -s "http://localhost:8088/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS/impact" -H "X-API-Key: cde-building-power-key-2026"
```

#### 6. Verify PostgreSQL Data Mart Tables Directly

```powershell
docker exec -i cde-datamart-db psql -U cdeadmin -d cde_datamart -c "
SELECT school_id, door_id, door_name, door_state, last_event_name, severity, last_event_time
FROM silver.door_latest_status
ORDER BY school_id, door_id;

SELECT school_id, door_id, total_events, granted_count, denied_count, forced_open_count, tailgating_count, latest_door_state
FROM smart_building.gold_hikvision_access_rollups
WHERE granularity = 'HOURLY'
ORDER BY time_bucket DESC;
"
```

#### 7. Automated Brick SHACL & Pytest Verification

```powershell
uv run --project building python building/scripts/validate_brick.py building/ontology/hikvision_moe_access.ttl
uv run --project building pytest building/tests/test_hikvision.py -v
```
