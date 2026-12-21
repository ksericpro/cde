# Power Monitoring Integration Guide — Niagara (MoE Boys & Girls Schools) to CDE & Digital Twin

This document defines the recommended architecture, ingestion contract, data modeling, and Digital Twin delivery design for integrating **Niagara Power Monitoring** (Boys School & Girls School) into the **Common Data Environment (CDE)**.

It builds directly on the existing **CDE Smart Building Vertical** (`cde-building-api :8095`), **Kong API Gateway** (`:8088`), **PostgreSQL Medallion Lakehouse & Knowledge Graph** (`:5433`), **MinIO** (`:9000`), **Redis Streams** (`:6380`), and **Eclipse Mosquitto MQTT/WSS** (`:1883` / `:9002`), aligning with `docs/Integration Bus/Power_Monitoring_Integration_API_Spec_v0.1.pdf` and `apigw/docs/Digital_Twin_Integration_Guide.md`.

---

## 1. Scope & Objectives

* **Source Systems:** Two MoE school sites reporting from Niagara every **10 seconds**:
  * `Boys_School` (canonical `school_id`: `MOE_BOYS_SCHOOL`)
  * `Girls_School` (canonical `school_id`: `MOE_GIRLS_SCHOOL`)
* **Monitored Points (8 per school):**
  * 3× Utility Mains input phases (`Main_SCECO_Input_L1`..`L3`)
  * 3× UPS output phases (`UPS_Output_L1`..`L3`)
  * 1× Fire Alarm status (`Fire_Alarm_Status`)
  * 1× Fire Alarm Control Panel power status (`Fire_Alarm_Panel_Power_Status`)
* **Target Consumers:**
  1. **CDE Medallion Lakehouse & Data Mart** (`raw`, `silver`, `smart_building` + MinIO Parquet/JSON archive + Grafana BI)
  2. **Digital Twin (DT)** — real-time 3D status visualization + resilient state reconciliation
  3. **iMOPS / Alerting** — immediate incident escalation for power loss, UPS failover, fire alarms, and telemetry loss

---

## 2. End-to-End Architecture

Rather than deploying a separate standalone microservice, extend `cde-building-api` (`:8095`) with a **Niagara Vendor Adapter** (mirroring the existing Proscalar and SICC VA adapters).

![Niagara Power Status — CDE Brick & Digital Twin Pipeline](Niagara%20power%20status%20digital%20twin%20pipeline.png)
*Figure 1: End-to-end Niagara power status pipeline — 10-second telemetry ingestion via Kong (`:8088`) into `cde-building-api` (`:8095`), Change-of-Value (COV) Medallion processing & heartbeat tracking, and dual-mode Digital Twin delivery via `cde-mosquitto` WSS and REST snapshot reconciliation.*

---

## 3. Inbound Interface: Niagara → CDE

### 3.1 Endpoint Registration

Expose a vendor-native endpoint through Kong Gateway so Niagara does **not** need to construct CloudEvents 1.0 envelopes or Standard Webhooks HMAC signatures:

* **Primary Endpoint:** `POST /v1/niagara/power-status` (accepts both `Boys_School` and `Girls_School` payloads by inspecting the top-level JSON key)
* **Optional Per-School Alias:** `POST /v1/niagara/power-status/{school_id}` (if the vendor prefers separate callback URLs per Niagara JACE/station)
* **Gateway Ingress:**
  * Local/LAN: `http://<KONG_HOST>:8088/v1/niagara/power-status`
  * Public TLS (Cloudflare Tunnel): `https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status`
* **Authentication:** Dedicated Kong Consumer (`niagara-power-client`) with `X-API-Key` header (fallback: Kong `basic-auth` if Niagara's HTTP client does not support custom headers).
* **Rate Limiting:** `60 req/min` per consumer (comfortably above 2 schools × 6 req/min = 12 req/min, with headroom for retries).

### 3.2 Expected Vendor Payloads

#### Boys School

```json
{
  "Boys_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Available",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Normal",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}
```

#### Girls School

```json
{
  "Girls_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Available",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Normal",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}
```

### 3.3 Ingestion Response Contract

Return HTTP `200 OK` (or `202 Accepted`) immediately (< 50 ms) so Niagara's 10-second loop never blocks:

```json
{
  "status": "accepted",
  "school_id": "MOE_BOYS_SCHOOL",
  "received_at": "2026-12-16T01:50:10Z",
  "points_received": 8,
  "state_changes_detected": 0,
  "overall_status": "NORMAL",
  "power_mode": "MAINS"
}
```

---

## 4. Handling the 10-Second Cadence (COV + Heartbeat Strategy)

Because Niagara pushes a full 8-point snapshot every 10 seconds per school (**17,280 snapshots/day = 138,240 point readings/day**), writing every tick as a new event would bloat PostgreSQL, MinIO, and downstream alert pipelines.

### 4.1 Separate Heartbeat Updates from Change-of-Value (COV) Events

1. **Every 10-Second Tick (Heartbeat Path):**
   * Compare each of the 8 normalized point states against the last-known state cached in memory / Redis (initialized from `silver.sensor_latest_status` on startup).
   * Update `silver.sensor_latest_status.last_heartbeat_at = NOW()` and `updated_at = NOW()` for the school's points.
   * **If no point changed:** Do **not** insert rows into `raw.power_events` or `silver.fact_power_events`, and do **not** trigger iMOPS alerts.
2. **On State Transition (COV Path):**
   * Whenever any point changes value (e.g., `"Phase Available"` → `"Phase Loss"`, or `"Normal"` → `"Alarm"`), or on the **first snapshot** after service startup:
     * Construct a standardized **CloudEvents 1.0** event (`source: "//niagara/schools/MOE_BOYS_SCHOOL"`, deterministic `id` based on `school_id + sensor_id + timestamp + state`).
     * Process through the existing `EnrichmentWorker.process_event()` pipeline:
       * Immutable Bronze archival (`raw.power_events` + MinIO `s3://lake-raw/building/power/dt=YYYY-MM-DD/*.json.gz`)
       * Brick semantic enrichment (`ontology.brick_entity_mapping`)
       * Curated Silver event history (`silver.fact_power_events`) & O(1) latest status (`silver.sensor_latest_status`)
       * Gold Data Mart rollup refresh (`smart_building.gold_building_telemetry_rollups`)
       * Hot-path Redis Stream (`cde:building:power:enriched`) → iMOPS incident bridge (`hotpath_bridge.py`)
     * Publish immediately to Mosquitto MQTT (`schools/{school_id}/power/status` with `retain=True`, plus `schools/{school_id}/power/{sensor_id}/events`).
3. **Optional Periodic Raw Audit Snapshot:**
   * If compliance/audit requires proof of continuous polling even during steady-state normal operation, flush one compressed raw snapshot per school to MinIO every **5–15 minutes** (288 files/day instead of 17,280).

### 4.2 Staleness & Offline Detection Watchdog

Run a lightweight async background task inside `cde-building-api` every **15–30 seconds**:

* Check `MAX(last_heartbeat_at)` per school in `silver.sensor_latest_status`.
* If `(NOW() - last_heartbeat_at) > 60s` (configurable `NIAGARA_STALE_THRESHOLD_SECONDS=60`) and the school is not already marked stale:
  * Set `power_status = 'UNKNOWN'`, `alert_type = 'SENSOR_OFFLINE'`, `severity = 'HIGH'`.
  * Emit a `SENSOR_OFFLINE` event to Bronze/Silver/Redis/iMOPS.
  * Publish an updated retained snapshot to `schools/{school_id}/power/status` with `"is_stale": true` so the Digital Twin visually indicates **Communication Lost** instead of showing misleading green indicators.
* When Niagara resumes pushing, automatically clear `is_stale`, restore point states, and publish a recovery snapshot.

---

## 5. Point Normalization, Derived States & Brick Ontology

### 5.1 Field-to-Sensor Mapping Table

Note that Niagara's `"System Status"` block combines **electrical power** (6 points) and **fire safety** (2 points). Preserve this distinction in Brick and subsystem metadata:

| Niagara JSON Key | Canonical `sensor_id` (`*` = `BOYS` / `GIRLS`) | Subsystem | Brick Equipment | Brick Point Class | Healthy Raw Value | Fault `alert_type` | Fault Severity |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `Main_SCECO_Input_L1` | `MOE-*-SCECO-L1` | `power` | `Main_SCECO_Incomer` (`brick:Electrical_Equipment`) | `brick:Status` / `brick:Power_Alarm` | `"Phase Available"` | `POWER_LOSS` | `HIGH` |
| `Main_SCECO_Input_L2` | `MOE-*-SCECO-L2` | `power` | `Main_SCECO_Incomer` (`brick:Electrical_Equipment`) | `brick:Status` / `brick:Power_Alarm` | `"Phase Available"` | `POWER_LOSS` | `HIGH` |
| `Main_SCECO_Input_L3` | `MOE-*-SCECO-L3` | `power` | `Main_SCECO_Incomer` (`brick:Electrical_Equipment`) | `brick:Status` / `brick:Power_Alarm` | `"Phase Available"` | `POWER_LOSS` | `HIGH` |
| `UPS_Output_L1` | `MOE-*-UPS-L1` | `power` | `Main_UPS` (`brick:UPS`) | `brick:Status` / `brick:Power_Alarm` | `"Phase Available"` | `POWER_LOSS` | `CRITICAL` |
| `UPS_Output_L2` | `MOE-*-UPS-L2` | `power` | `Main_UPS` (`brick:UPS`) | `brick:Status` / `brick:Power_Alarm` | `"Phase Available"` | `POWER_LOSS` | `CRITICAL` |
| `UPS_Output_L3` | `MOE-*-UPS-L3` | `power` | `Main_UPS` (`brick:UPS`) | `brick:Status` / `brick:Power_Alarm` | `"Phase Available"` | `POWER_LOSS` | `CRITICAL` |
| `Fire_Alarm_Status` | `MOE-*-FACP-ALARM` | `fire` | `Fire_Alarm_Panel` (`brick:Fire_Safety_System`) | `brick:Fire_Alarm` | `"Normal"` | `FIRE_ALARM`\* | `CRITICAL` |
| `Fire_Alarm_Panel_Power_Status` | `MOE-*-FACP-POWER` | `fire` | `Fire_Alarm_Panel` (`brick:Fire_Safety_System`) | `brick:Power_Alarm` | `"Power Available"` | `POWER_LOSS` | `HIGH` |
| *Any custom extra field* (e.g., `Generator_Status`, `MDB_Breaker_Status`, `Smoke_Detector_L2`) | `MOE-*-EXT-<SLUG>` | `niagara_fire` *(if name contains `fire`/`smoke`/`facp`)* else `niagara_power` | `equip:<Field_Name>` (`brick:Fire_Safety_System` / `brick:Electrical_Equipment`) | `brick:Status` / `brick:Alarm` | `"Normal"`, `"Available"`, `"ON"`, `"OK"`, `"Standby"`, `"Ready"`, `"Healthy"` | `FIRE_ALARM` / `POWER_LOSS` | `CRITICAL` / `HIGH` |

> **Dynamic Field Support:** Core 8 point names are matched case-insensitively (tolerating spaces/hyphens), and any additional vendor fields outside the 8 core points are dynamically ingested with a deterministic Brick fallback mapping — persisted to Bronze/Silver/Gold, returned in `/v1/schools/power-status`, pushed to Mosquitto MQ, and tracked by the 60s staleness watchdog.

> \*Note: `silver.fact_power_events` currently constrains `alert_type` to electrical values (`POWER_LOSS`, `POWER_RESTORED`, `OVERVOLTAGE`, `UNDERVOLTAGE`, `OVERLOAD`, `SENSOR_OFFLINE`). Either extend that `CHECK` constraint (and `AlertType` enum in `building/src/models.py`) to add `FIRE_ALARM` & `FIRE_NORMAL`, or route `Fire_Alarm_Status` to a fire-aware subsystem table/column while keeping all 8 points unified in the school status view.

### 5.2 Fail-Safe Value Normalization Rule

Until the vendor confirms every abnormal string enumeration, apply a **fail-safe whitelist** (case-insensitive, trimmed) while always preserving `vendor_raw_value`:

* **Healthy → `ON` / `NORMAL`:** `"Phase Available"`, `"Power Available"`, `"Normal"`
* **Missing / Null / Comm Error → `UNKNOWN`:** `null`, `""`, `"Unknown"`, `"Offline"`, `"Comm Fail"`, `"N/A"`
* **Any other value → `OFF` / `ALARM`:** Treats unexpected fault strings (e.g., `"Phase Failure"`, `"No Phase"`, `"Fault"`, `"Alarm"`, `"Trouble"`, `"Power Fail"`) as active faults rather than silently ignoring them.

### 5.3 Derived School-Level Operational States (for DT & Operators)

Compute these high-level summary flags on every snapshot so the Digital Twin can color buildings/panels cleanly without duplicating business logic on the frontend:

| Derived Field | Value | Condition |
| :--- | :--- | :--- |
| `power_mode` | `MAINS` | All `Main_SCECO_Input_L1..L3` = `ON` and all `UPS_Output_L1..L3` = `ON` |
| `power_mode` | `ON_UPS_BATTERY` | Any `Main_SCECO_Input_L1..L3` = `OFF`, while all `UPS_Output_L1..L3` = `ON` |
| `power_mode` | `UPS_DEGRADED` / `POWER_OUTAGE` | Any `UPS_Output_L1..L3` = `OFF` |
| `power_mode` | `UNKNOWN` | `is_stale == true` or all inputs `UNKNOWN` |
| `fire_alarm_active` | `true` / `false` | `Fire_Alarm_Status != "Normal"` |
| `overall_status` | `CRITICAL` / `WARNING` / `NORMAL` / `OFFLINE` | `OFFLINE` if stale; `CRITICAL` if fire alarm active or any UPS phase off; `WARNING` if SCECO mains fault or FACP power loss; otherwise `NORMAL` |

### 5.4 Brick Ontology & Knowledge Graph Topology (`building/ontology/niagara_moe_schools.ttl`)

Model both schools in a new Turtle file following `building/ontology/building_schema.ttl`:

```text
MOE_BOYS_SCHOOL (brick:Site)
 └─ Main_Building (brick:Building) -> Electrical_Room (brick:Room)
     ├─ Main_SCECO_Incomer ──[brick:feeds]──► Main_UPS ──[brick:feeds]──► Fire_Alarm_Panel
     │   (L1, L2, L3 points)                  (L1, L2, L3 points)         (Fire_Alarm, FACP_Power)
```

*(Same topology mirrored for `MOE_GIRLS_SCHOOL`.)*

Because `Main_SCECO_Incomer --FEEDS--> Main_UPS --FEEDS--> Fire_Alarm_Panel` is stored in `kg.edges`, CDE's existing `/v1/kg/assets/{uri}/impact` and `/root-cause` endpoints automatically correlate cascading power faults (e.g., UPS drop explaining a simultaneous FACP power loss).

---

## 6. Outbound Interface: Delivering Power Status to the Digital Twin (DT)

### 6.1 Delivery Pattern Comparison

| Approach | Latency | Initial Load / Reconnect | CDE Readiness | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| **Dual-Mode: MQTT over WSS (retained) + REST Snapshot** | Instant (< 100 ms) | Immediate via MQTT `retain=True` + REST 30–60s reconciliation | **Already deployed** (`cde-mosquitto :9002` + `cde-building-api :8095`) | **Recommended** |
| **Dual-Mode: FastAPI WebSocket / Socket.IO + REST** | Instant (< 100 ms) | Needs REST on connect + reconnect handling | Requires new WS route or iMOPS Socket.IO wiring | **Good fallback** if DT cannot run an MQTT.js/Paho client |
| **REST Polling Only** | 5–30s lag | Simple | Ready via Kong | **Not recommended** for live power/fire alarms |

### 6.2 Tier 1 — Real-Time Push via CDE Mosquitto (MQTT over WSS)

Connect the Digital Twin directly to the existing Mosquitto WebSocket endpoint (`wss://isems-office-cde-mq.somesolutions.xyz:443` or LAN `ws://<HOST>:9002`):

* **Retained School Status Topic (Primary for DT):**
  * Topic: `schools/{school_id}/power/status` (e.g., `schools/MOE_BOYS_SCHOOL/power/status`, `schools/MOE_GIRLS_SCHOOL/power/status`)
  * Settings: **`QoS 1`, `retain=True`**
  * Published whenever any point changes state, staleness changes, or on initial ingest.
  * Because `retain=True`, when the DT subscribes to `schools/+/power/status`, the broker immediately delivers the latest snapshot for both schools.
* **Granular Event Topic (For Toast Notifications / Alarm Feed):**
  * Topic: `schools/{school_id}/power/{sensor_id}/events`
  * Settings: **`QoS 1`, `retain=False`**
  * Published on COV only using the standardized CloudEvents 1.0 payload.
* **Zero-Trust ACLs (via Cedalo / `MQ/scripts/setup_building_power_acl.ps1`):**
  * Create a dedicated read-only role `role-dt-power-sub` with `subscribePattern` allow on `schools/+/power/#` (deny publish).
  * Create a dedicated client `dt-power-sub` bound to `role-dt-power-sub`.
  * Grant `cde-building-api` publish permission (`publishClientSend`) on `schools/+/power/#`.

### 6.3 Tier 2 — CDE REST Endpoints for DT (Initial Load, Reconciliation & History)

#### New Aggregated Snapshot Endpoint (Add to `cde-building-api`)

* `GET /v1/schools/{school_id}/power-status` (or `GET /v1/schools/power-status` to fetch both schools in one call)
* DT calls this on initial boot and every **30–60 seconds** for self-healing reconciliation.

Example response (`GET /v1/schools/MOE_BOYS_SCHOOL/power-status`):

```json
{
  "school_id": "MOE_BOYS_SCHOOL",
  "school_name": "Boys School",
  "overall_status": "NORMAL",
  "power_mode": "MAINS",
  "fire_alarm_active": false,
  "is_stale": false,
  "last_heartbeat_at": "2026-12-16T01:50:10Z",
  "last_state_change_at": "2026-12-15T14:12:03Z",
  "points": {
    "Main_SCECO_Input_L1": { "sensor_id": "MOE-BOYS-SCECO-L1", "status": "ON", "raw": "Phase Available", "severity": "INFO" },
    "Main_SCECO_Input_L2": { "sensor_id": "MOE-BOYS-SCECO-L2", "status": "ON", "raw": "Phase Available", "severity": "INFO" },
    "Main_SCECO_Input_L3": { "sensor_id": "MOE-BOYS-SCECO-L3", "status": "ON", "raw": "Phase Available", "severity": "INFO" },
    "UPS_Output_L1": { "sensor_id": "MOE-BOYS-UPS-L1", "status": "ON", "raw": "Phase Available", "severity": "INFO" },
    "UPS_Output_L2": { "sensor_id": "MOE-BOYS-UPS-L2", "status": "ON", "raw": "Phase Available", "severity": "INFO" },
    "UPS_Output_L3": { "sensor_id": "MOE-BOYS-UPS-L3", "status": "ON", "raw": "Phase Available", "severity": "INFO" },
    "Fire_Alarm_Status": { "sensor_id": "MOE-BOYS-FACP-ALARM", "status": "NORMAL", "raw": "Normal", "severity": "INFO" },
    "Fire_Alarm_Panel_Power_Status": { "sensor_id": "MOE-BOYS-FACP-POWER", "status": "ON", "raw": "Power Available", "severity": "INFO" }
  }
}
```

#### Existing Reusable CDE Endpoints (Already Live on `cde-building-api`)

| Method & Path | Use by Digital Twin / Dashboards |
| :--- | :--- |
| `GET /v1/sensors?school_id=MOE_BOYS_SCHOOL` | Discover all 8 sensors and their Brick URIs / spatial hierarchy |
| `GET /v1/sensors/{sensor_id}/status` | Inspect individual point status & Brick context |
| `GET /v1/power-events?school_id=MOE_BOYS_SCHOOL&from=...&to=...` | Paginated historical outage & alarm timeline |
| `GET /v1/datamart/schools/{school_id}/summary?granularity=HOURLY\|DAILY` | Gold Data Mart KPIs (outage counts, downtime seconds) |
| `GET /v1/kg/assets/{asset_uri}/impact` & `/root-cause` | Upstream/downstream dependency blast-radius visualization |

### 6.4 Alternative Tier 1 (If DT Cannot Use MQTT over WSS)

If the DT runtime (e.g., Unity/Unreal/custom web viewer) only supports plain WebSockets or Socket.IO:
1. Expose `WS /v1/ws/power-status` on `cde-building-api` (proxied through Kong with WebSocket upgrade) backed by Redis Pub/Sub (`cde:building:power:ws`), pushing the exact same JSON snapshot above on every COV/staleness change; **or**
2. If the DT is Vizzio already connected to iMOPS `/socket.io`, forward power/fire transitions through `building/src/hotpath_bridge.py` into iMOPS so they appear on the existing Socket.IO stream alongside VA/access alarms.

---

## 7. CDE Implementation Plan (Files to Add / Update)

| Step | Component / File | Action |
| :--- | :--- | :--- |
| **1. Brick Ontology** | `building/ontology/niagara_moe_schools.ttl` | Define `MOE_BOYS_SCHOOL` and `MOE_GIRLS_SCHOOL` sites, equipment (`Main_SCECO_Incomer`, `Main_UPS`, `Fire_Alarm_Panel`), `brick:feeds` edges, and 16 sensor point mappings; include in `sync_brick_mapping.py` and `validate_brick.py`. |
| **2. DB Schema & Models** | `building/db/schema.sql`, `building/src/models.py` | Add `FIRE_ALARM` / `FIRE_NORMAL` to `alert_type` (and optional `vendor_raw_value TEXT` column on `silver.sensor_latest_status` and `silver.fact_power_events`). |
| **3. Niagara Adapter + COV** | `building/src/niagara_adapter.py` | Parse `Boys_School`/`Girls_School` JSON, normalize 8 points with fail-safe mapping, compute derived school status (`power_mode`, `overall_status`, `fire_alarm_active`), perform COV diff, and emit CloudEvents on transition. |
| **4. MQTT Publisher + Watchdog** | `building/src/enrichment_worker.py` (or `mqtt_publisher.py`) | Publish retained school snapshots to `schools/{school_id}/power/status` and COV events to `schools/{school_id}/power/{sensor_id}/events`; add 15–30s staleness watchdog for `SENSOR_OFFLINE`. |
| **5. FastAPI Endpoints** | `building/src/api.py` | Add `POST /v1/niagara/power-status` (inbound), `GET /v1/schools/power-status`, and `GET /v1/schools/{school_id}/power-status` (outbound for DT). Emit CR2 SIEM audit events via `cr2_audit.py`. |
| **6. Kong Gateway** | `apigw/scripts/setup_building_power.ps1` (`.sh`) | Add `/v1/niagara` and `/v1/schools` routes to `cde-building-power-service`, plus separate `niagara-power-client` and `dt-power-client` API keys. |
| **7. Mosquitto ACLs** | `MQ/scripts/setup_building_power_acl.ps1` (`.sh`) | Add `role-dt-power-sub` (`dt-power-sub`) with read-only `schools/+/power/#` and grant `cde-building-api` publish ACL on `schools/+/power/#`. |
| **8. Tests & Verification** | `building/tests/test_niagara.py`, Postman collection | Test steady-state 10s heartbeat dedup, phase-loss → UPS failover COV, fire alarm COV, staleness timeout (`SENSOR_OFFLINE`), recovery, and DT snapshot endpoint. |

---

## 8. Security, Reliability & Observability

* **Perimeter Security:** Enforce TLS (Cloudflare Tunnel / Kong `:8443`) and separate API keys for **Niagara (write-only `/v1/niagara`)** vs. **Digital Twin (read-only `/v1/schools`, `/v1/sensors`, `/v1/datamart`)**.
* **MQTT Zero-Trust:** Deny-by-default Mosquitto Dynamic Security; DT client has subscribe-only ACL on `schools/+/power/#` and cannot publish or read unrelated topics (e.g., `cde/alarms/#`).
* **Audit & SIEM:** All rejected auth attempts, malformed payloads, power/fire alerts, and DT data queries emit structured audit events through `CR2AuditEmitter` → Logstash (`:5001`) → ELK / CR2 SIEM.
* **Demo / Simulation Safety:** Support an optional `X-Simulated: true` header (or `"simulated": true` flag) so pre-production drills route to the isolated simulated stream and never create real iMOPS tickets or pollute Gold KPIs.
* **Monitoring:** Add MoE Boys & Girls School live phase status, UPS battery mode, and heartbeat age panels to the existing Grafana dashboard (`http://localhost:3000/d/cde-smart-building-datamart`).

---

## 9. Pre-Implementation Confirmation Checklist

Confirm these items with the **Niagara vendor** and **Digital Twin team** before finalizing production deployment:

| # | Question | Owner | Impact |
| :--- | :--- | :--- | :--- |
| 1 | **Exact abnormal/fault string values** for all 8 points (e.g., `"Phase Failure"` vs `"Phase Loss"` vs `"Fault"`, `"Fire"` vs `"Alarm"`, `"Power Fail"` vs `"No Power"`). | Niagara Vendor | Finalizes exact enum mapping (fail-safe rule covers unknowns in the interim). |
| 2 | **Push vs. Pull transport:** Will Niagara HTTP `POST` to CDE every 10s, or does CDE need to poll a Niagara REST/oBIX endpoint? | Niagara Vendor | Determines whether `POST /v1/niagara/power-status` is sufficient or an n8n/Python poller is needed. |
| 3 | **Network & Auth capabilities:** Can Niagara send HTTPS `POST` with an `X-API-Key` header (or Basic Auth only)? Single supervisor IP or two separate JACEs? | Niagara Vendor | Configures Kong auth plugin and firewall/allowlist rules. |
| 4 | **Digital Twin real-time protocol:** Can DT subscribe to **MQTT over WSS** (`mqtt.js` / Paho), or does it require plain WebSocket / Socket.IO? | Digital Twin Team | Confirms Tier 1 delivery (Mosquitto WSS vs. FastAPI WS / iMOPS Socket.IO). |
| 5 | **Staleness SLA & Alert Escalation:** How many missed 10s ticks constitute `OFFLINE` (recommended: `60s` = 6 missed ticks), and which faults should auto-create iMOPS incidents? | MoE Ops / CDE Team | Configures watchdog threshold and `hotpath_bridge.py` severity rules. |
| 6 | **3D Asset / Location IDs:** Exact building/room/panel IDs in the DT 3D scene for Boys School & Girls School. | Digital Twin Team | Populates `building/ontology/niagara_moe_schools.ttl` so Brick URIs match DT 3D nodes 1:1. |

---

## 10. Verification Guide (`curl`, MQ & Automated Tests)

### 10.1 Existing Scripts & What Each Component Needs

| Component | Required for Niagara? | Start Service | Provision Routes / ACLs / Schema | Notes |
| :--- | :---: | :--- | :--- | :--- |
| **Kong API Gateway + Redis** | **Yes** | `docker compose -f apigw/docker-compose.yml up -d` | `.\apigw\scripts\setup_building_power.ps1` (`.sh`) | Creates `cde-building-power-service`, routes (`/v1/niagara`, `/v1/schools`, `/v1/power-events`, `/v1/sensors`, `/v1/datamart`, `/v1/kg`), rate limit, and `X-API-Key`. |
| **Mosquitto MQ + Cedalo UI** | **Yes** | `.\MQ\scripts\deploy_mq.ps1` (`.sh`) | `.\MQ\scripts\setup_building_power_acl.ps1` (`.sh`) | MQTT topics are created dynamically on first publish/subscribe; the ACL script creates the roles, `schools/+/power/#` topic permissions, `school-power-pub`, `cde-building-sub`, and read-only `dt-power-sub`. |
| **Data Mart (PostgreSQL + MinIO) & `cde-building-api`** | **Yes** | `.\building\scripts\deploy_building.ps1 -EnableMqtt` (`.sh`) | Handled automatically inside `deploy_building.ps1` | Starts `cde-datamart-db` (`:5433`) & `cde-minio` (`:9000`), applies `building/db/schema.sql`, builds/starts `cde-building-api` (`:8095`), and syncs all Brick `.ttl` models (including `niagara_moe_schools.ttl`). |
| **n8n Workflow Engine** | **No** *(Optional)* | `docker compose -f n8n/docker-compose.yml up -d` | *(None needed for Niagara push)* | Not required for Niagara push ingestion (Kong routes directly to `cde-building-api`). Only needed if Niagara later requires scheduled HTTP polling or for Proscalar workflows (`.\apigw\scripts\setup_proscalar_n8n.ps1`). |

### 10.2 Full CDE Stack Bring-Up Runbook

#### What `deploy_building.sh` / `deploy_building.ps1` Does Inside
1. Creates `cde-network` (if missing) and starts Data Mart (`cde-datamart-db` `:5433` + `cde-minio` `:9000` / `:9001`).
2. Applies `building/db/schema.sql` (`ontology`, `kg`, `raw`, `silver`, `smart_building`, including `vendor_raw_value` and `FIRE_ALARM` / `FIRE_NORMAL`).
3. Builds and starts `cde-building-api` (`:8095`) with `SYNC_ON_STARTUP=true` (syncs all Brick `.ttl` files including `niagara_moe_schools.ttl` to PostgreSQL + MinIO). Passing `--enable-mqtt` / `-EnableMqtt` enables both `MQTT_ENABLED=true` and `MQTT_PUBLISH_ENABLED=true`.
4. Polls `http://localhost:8095/health` until healthy.
5. Prints PostgreSQL row counts across `ontology`, `kg`, `raw`, `silver`, and `smart_building`.

> **Note:** `deploy_building` does **not** start or configure **Kong** or **Mosquitto MQ**. Choose the scenario below that matches your current environment.

#### Scenario A — Kong & Mosquitto Are Already Running (3 Commands)

**Linux / Bash:**
```bash
./MQ/scripts/setup_building_power_acl.sh
./building/scripts/deploy_building.sh --enable-mqtt
./apigw/scripts/setup_building_power.sh
```

**Windows PowerShell:**
```powershell
.\MQ\scripts\setup_building_power_acl.ps1
.\building\scripts\deploy_building.ps1 -EnableMqtt
.\apigw\scripts\setup_building_power.ps1
```

#### Scenario B — Cold Start (All Containers Stopped)

Run all steps in order from the repository root (`c:\Projects\cde` or `/opt/cde`):

**Windows PowerShell:**
```powershell
# 1. Ensure shared Docker network exists
docker network create cde-network 2>$null

# 2. Start Kong API Gateway (:8088 proxy, :8001 admin, :8002 UI) + Redis (:6380)
docker compose -f .\apigw\docker-compose.yml up -d

# 3. Deploy Mosquitto MQTT (:1883 TCP, :9002 WS) + Cedalo UI (:8089) and initialize Dynamic Security
#    (If you see "Not authorized" due to an older dynamic-security.json, run: .\MQ\scripts\deploy_mq.ps1 -ResetSecurity)
.\MQ\scripts\deploy_mq.ps1

# 4. Provision MQTT topic ACLs (schools/+/power/#) & clients (school-power-pub, cde-building-sub, dt-power-sub)
.\MQ\scripts\setup_building_power_acl.ps1

# 5. Start Data Mart (Postgres :5433 + MinIO :9000), apply DDL, sync Brick ontology & start cde-building-api (:8095) with MQTT enabled
.\building\scripts\deploy_building.ps1 -EnableMqtt

# 6. Register Kong routes (/v1/niagara, /v1/schools, /v1/power-events, /v1/sensors, /v1/datamart, /v1/kg) + X-API-Key
.\apigw\scripts\setup_building_power.ps1

# 7. (Optional) Only if you also want n8n running (https://localhost:5678)
# docker compose -f .\n8n\docker-compose.yml up -d
```

**Linux / Bash:**
```bash
docker network create cde-network 2>/dev/null || true
docker compose -f apigw/docker-compose.yml up -d
./MQ/scripts/deploy_mq.sh
./MQ/scripts/setup_building_power_acl.sh
./building/scripts/deploy_building.sh --enable-mqtt
./apigw/scripts/setup_building_power.sh
```

#### Scenario C — Direct API Testing Only (`:8095`, Without Kong or MQ)

```bash
./building/scripts/deploy_building.sh   # or .\building\scripts\deploy_building.ps1
```

#### Verify All Services Are Up Before Testing

```powershell
# Check all required containers are Up / healthy
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"

# Check Kong Admin API (expect HTTP 200)
curl.exe -s -o NUL -w "Kong Admin HTTP: %{http_code}`n" http://localhost:8001/status

# Check cde-building-api health (expect status=ok, mqtt_enabled=true, mqtt_publish_enabled=true)
curl.exe -s http://localhost:8095/health

# Check Mosquitto MQ health & ACLs
.\MQ\scripts\verify_mq.ps1
```

**Management UIs (optional visual inspection):**
* **Kong Manager UI:** `http://localhost:8002` (verify `cde-building-power-service` has `building-niagara-route` & `building-schools-route`)
* **Building API Swagger UI:** `http://localhost:8095/docs`
* **Cedalo MQTT Management UI:** `http://localhost:8089` (verify `school-power-pub` and `dt-power-sub` roles/ACLs)
* **MinIO Console:** `http://localhost:9001` (`cdeadmin` / `cdepassword123` — check `lake-raw/building/power/`)

### 10.3 Step 1 — Subscribe to MQ as the Digital Twin (Terminal 1)

*(Visual option: Open [power_digital_twin_simulator.html](power_digital_twin_simulator.html) directly in Chrome/Edge — it boots via `GET /v1/schools/power-status` and refreshes live from Mosquitto MQ over WS/WSS!)*

Leave this running in Terminal 1 to watch live retained snapshots (`schools/+/power/status`) and COV events (`schools/+/power/+/events`) arrive in real time as you run the `curl` commands in Terminal 2:

```powershell
# Local Mosquitto over WebSockets (:9002) using the read-only Digital Twin client
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host 127.0.0.1 --port 9002 --transport websockets -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/#"
```

*(Over Cloudflare Tunnel WSS `:443`:)*

```powershell
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/#"
```

*(Or directly inside the Mosquitto container via `mosquitto_sub`:)*

```bash
docker exec -it cde-mosquitto mosquitto_sub -h localhost -p 1883 -u dt-power-sub -P 'DtPowerSub!2026' -t 'schools/+/power/#' -v
```

### 10.3b Visual Digital Twin Test & Verification (`power_digital_twin_simulator.html`)

Use [power_digital_twin_simulator.html](power_digital_twin_simulator.html) to visually verify the full **REST Boot → Live MQ Push → Page Reload Retained Sync** flow:

1. **Open the Simulator in Chrome / Edge:**
   * Double-click `docs\3rd Party Integrations\power_digital_twin_simulator.html` (no web server required).
   * Select your preset at the top:
     * **Local Docker (`http://localhost:8088` + `ws://127.0.0.1:9002`)**
     * **Direct API (`http://localhost:8095` + `ws://127.0.0.1:9002`)**
     * **Production Cloudflare (`https://isems-office-cde.somesolutions.xyz` + `wss://isems-office-cde-mq.somesolutions.xyz:443`)** — pre-fills `X-API-Key: cde-building-power-key-2026` and `dt-power-sub` / `DtPowerSub!2026`.
   * Click the blue **`1. Init API & Connect MQ`** button whenever switching presets so the browser opens the new MQTT WebSocket connection.
2. **Verify Dual-Mode Connection (Top-Right Badges Both Green):**
   * `REST: Synced (...)` — confirms initial boot hydrated both schools from `GET /v1/schools/power-status`.
   * `MQ: Connected (WSS/WS)` — confirms live Mosquitto WebSocket subscription on `schools/+/power/status` and `schools/+/power/+/events`.
   * *(If `REST: Failed` shows a CORS error on Kong `:8088`, run `.\apigw\scripts\setup_building_power.ps1` once to attach the Kong CORS plugin, then click **1. Init API & Connect MQ**.)*
3. **Trigger Live State Transitions (Watch MQ Auto-Refresh the Twin):**
   * **In-page quick test:** Click **Normal** → **SCECO L1 Fail** → **Fire Alarm** → **UPS Outage** → **Normal** at the bottom of either school card.
   * **External vendor simulation:** Run any `POST /v1/niagara/power-status` PowerShell `curl.exe` command in **Section 10.4** below while watching the browser tab.
   * **Expected Visual Result:** Each state change flashes the school card cyan, appends `[MQ-SNAP]` + `[MQ-EVT]` to the live telemetry log, updates all 8 point statuses + raw vendor strings, and transitions the animated SVG power-flow diagram (`MAINS` green → `ON_UPS_BATTERY` amber → `CRITICAL` red).
4. **Verify Boot & Retained State Recovery:**
   * Leave a school in **SCECO L1 Fail** or **Fire Alarm**, then press **`F5`** to reload the browser tab.
   * **Expected:** The school immediately restores the active fault state via `REST Boot` (`GET /v1/schools/power-status`) and `MQ Retained` (`schools/+/power/status [RETAINED]`), then restore to **Normal** via Step 2 or the **Normal** button.

### 10.4 Step 2 — Verify CDE Ingestion, COV Deduplication & DT REST Endpoints (PowerShell `curl.exe` — Terminal 2)

> **Gateway vs. Direct API:** Replace `http://localhost:8088` with `https://isems-office-cde.somesolutions.xyz` for Cloudflare Tunnel, or `http://localhost:8095` to call `cde-building-api` directly without Kong (omit `-H "X-API-Key: ..."` when calling `:8095` directly).
>
> Uses PowerShell here-strings (`@' ... '@`) piped into `curl.exe --data-binary "@-"` so Windows PowerShell 5.1 preserves JSON spaces (`"System Status"`) cleanly.
>
> **Simulation / Dry-Run Tip:** Add `-H "X-Simulated: true"` to any `POST` below to mark events as simulated (routed to the isolated simulated stream and excluded from production iMOPS alerts and Gold KPIs).

#### 1. Health Check (verify `mqtt_publish_enabled: true`)

```powershell
curl.exe -s http://localhost:8095/health
```

#### 2. Ingest Initial Healthy Snapshot — Boys School

```powershell
@'
{
  "Boys_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Available",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Normal",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Expected:** `"state_changes_detected": 8`, `"overall_status": "NORMAL"`, `"power_mode": "MAINS"`. Terminal 1 immediately receives the retained snapshot on `schools/MOE_BOYS_SCHOOL/power/status` plus 8 initial COV events.

#### 3. Re-Send Identical 10-Second Heartbeat (Verify COV Deduplication)

Run the exact same command from Step 2 again.

**Expected:** `"state_changes_detected": 0`, `"changed_points": []`, `"mqtt_published_topics": []`. `silver.sensor_latest_status.last_heartbeat_at` updates, with **zero duplicate rows** in `silver.fact_power_events` and **zero redundant MQ messages** in Terminal 1.

#### 4. Ingest Healthy Snapshot — Girls School

```powershell
@'
{
  "Girls_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Available",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Normal",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

#### 5. Simulate Utility Mains Phase L1 Loss → Verify `ON_UPS_BATTERY` & Live MQ Push

```powershell
@'
{
  "Boys_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Failure",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Normal",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Expected:** `"state_changes_detected": 1`, `"changed_points": ["Main_SCECO_Input_L1"]`, `"power_mode": "ON_UPS_BATTERY"`, `"overall_status": "WARNING"`. Terminal 1 immediately receives `schools/MOE_BOYS_SCHOOL/power/status` and `schools/MOE_BOYS_SCHOOL/power/MOE-BOYS-SCECO-L1/events`.

#### 6. Simulate Fire Alarm Trigger → Verify `CRITICAL` & `fire_alarm_active: true`

```powershell
@'
{
  "Boys_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Failure",
      "Main_SCECO_Input_L2": "Phase Available",
      "Main_SCECO_Input_L3": "Phase Available",
      "UPS_Output_L1": "Phase Available",
      "UPS_Output_L2": "Phase Available",
      "UPS_Output_L3": "Phase Available",
      "Fire_Alarm_Status": "Alarm",
      "Fire_Alarm_Panel_Power_Status": "Power Available"
    }
  }
}
'@ | curl.exe -s -X POST http://localhost:8088/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Expected:** `"overall_status": "CRITICAL"`, `"fire_alarm_active": true`, `"changed_points": ["Fire_Alarm_Status"]`.

#### 6b. Restore Back to Healthy (Verify Recovery Push)

Re-run the **Step 2** healthy Boys School command above.

**Expected:** `"state_changes_detected": 2`, `"overall_status": "NORMAL"`, `"power_mode": "MAINS"`, `"fire_alarm_active": false`. Terminal 1 immediately receives the recovered `NORMAL` snapshot on `schools/MOE_BOYS_SCHOOL/power/status`.

#### 7. Query Digital Twin REST Snapshots (Initial Load & Reconciliation)

```powershell
# Boys School 8-point aggregated snapshot
curl.exe -s http://localhost:8088/v1/schools/MOE_BOYS_SCHOOL/power-status -H "X-API-Key: cde-building-power-key-2026"

# Girls School 8-point aggregated snapshot
curl.exe -s http://localhost:8088/v1/schools/MOE_GIRLS_SCHOOL/power-status -H "X-API-Key: cde-building-power-key-2026"

# All schools summary (Boys + Girls in one call)
curl.exe -s http://localhost:8088/v1/schools/power-status -H "X-API-Key: cde-building-power-key-2026"

# Sensor inventory & individual point status (with Brick context)
curl.exe -s "http://localhost:8088/v1/sensors?school_id=MOE_BOYS_SCHOOL" -H "X-API-Key: cde-building-power-key-2026"
curl.exe -s http://localhost:8088/v1/sensors/MOE-BOYS-SCECO-L1/status -H "X-API-Key: cde-building-power-key-2026"
```

#### 8. Verify Data Mart History, Gold Rollups & Knowledge Graph Topology

```powershell
# Historical COV power/fire events in Silver
curl.exe -s "http://localhost:8088/v1/power-events?school_id=MOE_BOYS_SCHOOL&limit=20" -H "X-API-Key: cde-building-power-key-2026"

# Gold Data Mart hourly / daily rollups (outage counts & downtime seconds)
curl.exe -s "http://localhost:8088/v1/datamart/schools/MOE_BOYS_SCHOOL/summary?granularity=HOURLY" -H "X-API-Key: cde-building-power-key-2026"

# Brick Knowledge Graph downstream impact (Main_SCECO_Incomer -> Main_UPS -> Fire_Alarm_Panel)
curl.exe -s "http://localhost:8088/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer/impact" -H "X-API-Key: cde-building-power-key-2026"

# Brick Knowledge Graph upstream root-cause (Fire_Alarm_Panel -> Main_UPS -> Main_SCECO_Incomer)
curl.exe -s "http://localhost:8088/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel/root-cause" -H "X-API-Key: cde-building-power-key-2026"
```

*(Interactive Swagger UI for all endpoints: `http://localhost:8095/docs`.)*

#### 9. Verify MQ Retained Snapshot on Fresh Digital Twin Connect

Open a new terminal and run a 2-message subscribe check — both Boys & Girls School snapshots should arrive **instantly with `[RETAINED]`** without sending any new `curl` request:

```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host 127.0.0.1 --port 9002 --transport websockets -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/status" --count 2
```

#### 10. Verify PostgreSQL Data Mart Tables Directly

```powershell
docker exec -i cde-datamart-db psql -U cdeadmin -d cde_datamart -c "
SELECT school_id, sensor_id, power_status, alert_type, vendor_raw_value, last_heartbeat_at
FROM silver.sensor_latest_status
WHERE school_id IN ('MOE_BOYS_SCHOOL', 'MOE_GIRLS_SCHOOL')
ORDER BY school_id, sensor_id;
"
```

### 10.5 Automated Brick & Pytest Verification

```powershell
# Validate Niagara Brick ontology (.ttl) against Brick v1.4 SHACL + CDE custom SHACL
uv run --project building python building/scripts/validate_brick.py building/ontology/niagara_moe_schools.ttl

# Run Niagara + full Building Vertical automated test suite
uv run --project building pytest -v
```

---

## 11. Production Deployment & Cloudflare Tunnel Checklist

### 11.0 Production Endpoints & Active Credentials Summary

| Service / Role | Public Cloudflare URL | Internal / LAN URL (`10.65.51.252`) | Auth / Credentials | Scope / Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Kong API Proxy (Niagara Push)** | `https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status` | `http://10.65.51.252:8088/v1/niagara/power-status` | Header `X-API-Key: cde-building-power-key-2026` | `POST` only (10s Niagara snapshot ingestion) |
| **Kong API Proxy (Digital Twin REST)** | `https://isems-office-cde.somesolutions.xyz/v1/schools/power-status` | `http://10.65.51.252:8088/v1/schools/power-status` | Header `X-API-Key: cde-building-power-key-2026` | `GET` (also `/v1/schools/{school_id}/power-status`, `/v1/sensors`, `/v1/power-events`, `/v1/datamart/*`, `/v1/kg/*`) |
| **Kong Manager Web UI** | *(Internal / LAN only — never exposed)* | `http://10.65.51.252:8002` *(Admin API `:8001`)* | No login (Kong OSS) | Inspect `cde-building-power-service`, routes, and CORS/key-auth plugins |
| **Mosquitto MQ — Digital Twin (WSS)** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | `ws://10.65.51.252:9002` | `dt-power-sub` / `DtPowerSub!2026` | Read-only `subscribePattern` on `schools/+/power/#` (`keepalive = 45s`) |
| **Mosquitto MQ — CDE Publisher** | *(Internal `cde-building-api`)* | `mqtt://cde-mosquitto:1883` | `school-power-pub` / `PowerPub!2026` | `publishClientSend` on `schools/+/power/#` |
| **Mosquitto MQ — CDE Subscriber** | *(Internal `cde-building-api`)* | `mqtt://cde-mosquitto:1883` | `cde-building-sub` / `BuildingSub!2026` | `subscribePattern` on `schools/+/power/+/events` |
| **Cedalo MQTT Management UI** | `https://isems-office-cde-celado.somesolutions.xyz/` | `http://10.65.51.252:8089` | `admin` / `MmcUi!7bY#3cF9qH5sL2dE` | Manage Dynamic Security clients, roles, and topic ACLs |

> **Note:** Opening the bare root URL `https://isems-office-cde.somesolutions.xyz/` in a browser returns Kong's expected `no Route matched with those values.` — always target a registered route path (`/v1/schools/power-status` or `/v1/niagara/power-status`). Rotate default keys/passwords before final vendor cutover if stricter production isolation is required.

Follow these safeguards when deploying to the production CDE host fronted by **Cloudflare Tunnel**:

### 11.1 Cloudflare Tunnel & Edge Rules

* **Tunnel Hostname Routing:**
  * `https://isems-office-cde.somesolutions.xyz` → `http://localhost:8088` (Kong Proxy only — **never** expose `:8095`, `:8001`, `:5433`, `:9000`, `:9001`, or `:6380` in Cloudflare Tunnel).
  * `wss://isems-office-cde-mq.somesolutions.xyz:443` → `http://localhost:9002` (Mosquitto WebSocket listener, not `:1883` TCP). Ensure **Network → WebSockets** is **ON** in Cloudflare.
* **Cloudflare WAF / Bot Fight Mode (Prevent Blocking Niagara 10s POSTs):**
  * Niagara sends automated non-browser `POST /v1/niagara/power-status` requests every 10s with `"System Status"` (space in key). Add a **Cloudflare WAF Skip rule** for `URI Path starts with /v1/niagara/` (ideally scoped to Niagara's egress IP(s) once confirmed).
* **Bypass Edge Cache on `/v1/*`:**
  * Add a **Cloudflare Cache Rule → Bypass Cache** for `/v1/*` so `GET /v1/schools/power-status` never returns stale cached responses to the Digital Twin.
* **WebSocket Idle Timeout (~100s):**
  * Ensure Digital Twin MQTT clients set **`keepalive = 45s`** (under 60s) with auto-reconnect enabled so Cloudflare never drops idle WSS connections.
* **Browser CORS:**
  * Kong's `cors` plugin is attached automatically by `setup_building_power.sh` / `.ps1` (allowing `X-API-Key`, `Content-Type`, `X-Simulated`, `GET`, `POST`, `OPTIONS`). In strict production, replace `origins: ["*"]` with the exact Digital Twin origin domain in Kong Manager (`:8002`).

### 11.2 Production Security & Credentials

* **Do NOT run `deploy_mq.ps1 -ResetSecurity` on production!** Production Mosquitto already has active clients (`cedalo`, `cde-publisher`, `client_alarms`). Use `./MQ/scripts/setup_building_power_acl.sh` to append `schools/+/power/#` ACLs and `dt-power-sub` with zero downtime to existing users.
* **Rotate all dev defaults:**
  * Provision strong random passwords for `school-power-pub`, `cde-building-sub`, and `dt-power-sub` (and set matching `MQTT_PUB_PASSWORD` / `MQTT_PASSWORD` in `building/.env`).
  * Replace the default `cde-building-power-key-2026` API key; ideally create separate Kong Consumers (`niagara-power-client` and `dt-power-client`) so keys and rate limits can be managed independently.
* **Verify production environment flags in `building/.env` / `docker-compose.yml`:**
  * `STORAGE_BACKEND=postgres`, `SYNC_ON_STARTUP=true`, `AUTO_REFRESH_GOLD=true`, `MINIO_ENABLED=true`, `REDIS_ENABLED=true`
  * `MQTT_ENABLED=true`, `MQTT_PUBLISH_ENABLED=true`
  * `NIAGARA_WATCHDOG_ENABLED=true`, `NIAGARA_STALE_THRESHOLD_SECONDS=60`

### 11.3 Safe Production Deploy Order (Linux Host)

```bash
cd /opt/cde
chmod +x MQ/scripts/*.sh building/scripts/*.sh apigw/scripts/*.sh

# 1. Add schools/+/power/# ACLs & dt-power-sub (preserves existing prod MQ users)
#    (Replace defaults below with strong production passwords before go-live)
./MQ/scripts/setup_building_power_acl.sh \
  school-power-pub 'PowerPub!2026' \
  cde-building-sub 'BuildingSub!2026' \
  'schools/+/power/#' \
  dt-power-sub 'DtPowerSub!2026'

# 2. Persist MQTT settings in building/.env, apply schema.sql & rebuild cde-building-api
cat <<'EOF' >> building/.env
MQTT_ENABLED=true
MQTT_PUBLISH_ENABLED=true
MQTT_USERNAME=cde-building-sub
MQTT_PASSWORD=BuildingSub!2026
MQTT_PUB_USERNAME=school-power-pub
MQTT_PUB_PASSWORD=PowerPub!2026
NIAGARA_WATCHDOG_ENABLED=true
NIAGARA_STALE_THRESHOLD_SECONDS=60
EOF
./building/scripts/deploy_building.sh --enable-mqtt

# 3. Register /v1/niagara & /v1/schools routes + CORS + key-auth in Kong
./apigw/scripts/setup_building_power.sh 'cde-building-power-key-2026'
```

### 11.4 Post-Deploy Smoke Test Through Cloudflare (Public URLs)

1. **Sample Digital Twin Visual Test (Fastest End-to-End Check):**
   * Open [power_digital_twin_simulator.html](power_digital_twin_simulator.html) in Chrome/Edge.
   * Click **`Production Cloudflare (HTTPS + WSS :443)`** (auto-fills `https://isems-office-cde.somesolutions.xyz`, `cde-building-power-key-2026`, `wss://isems-office-cde-mq.somesolutions.xyz:443`, `dt-power-sub` / `DtPowerSub!2026`).
   * Click **`1. Init API & Connect MQ`** → verify both **`REST: Synced`** and **`MQ: Connected (WSS/WS)`** turn green.
   * Click **SCECO L1 Fail** or **Fire Alarm** (or send a PowerShell `curl.exe` `POST` to `https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status`) → confirm Boys School flashes cyan with **`Source: MQ Live Push`**, **`CRITICAL`**, and **`ON_UPS_BATTERY`**.
2. **WSS MQ Stability (CLI):** Connect with `uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/#"` and keep open **> 2 minutes** to confirm `keepalive=45s` prevents Cloudflare idle disconnect.
3. **Inbound POST via Cloudflare:** Send a simulated snapshot (`-H "X-Simulated: true"`) to `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status` — verify HTTP `200` (not Cloudflare `403` / JS challenge) and instant delivery to the WSS subscriber.
4. **Cache-Bypass GET Check:** Query `GET https://isems-office-cde.somesolutions.xyz/v1/schools/MOE_BOYS_SCHOOL/power-status` immediately before and after a simulated fault transition to verify live updates are never cached at Cloudflare Edge.
