# MoE Power & Fire Monitoring (Niagara) — Combined Real-Time State & Correlated Alarm Implementation Guide

Implementation specification for ingesting **Niagara** dry-contact relay power & fire telemetry from **MoE Boys School (`MOE_BOYS_SCHOOL`)** and **MoE Girls School (`MOE_GIRLS_SCHOOL`)** on a **single CDE webhook**, parsing combined `{RealTime}{Alarm}` payloads, correlating multi-step alarm lifecycles by `uuid` + physical device (`sensor_id` / Brick URI), and delivering transformed real-time state + alarm updates to the 3rd-party **Digital Twin** over **Mosquitto WebSockets (WSS)** and **REST reconciliation APIs**.

*Source specifications:* [`niagara Info.md`](niagara%20Info.md), [`MOE_BoysSchool_JSON.docx`](MOE_BoysSchool_JSON.docx), [`MOE_GirlsSchool_JSON.docx`](MOE_GirlsSchool_JSON.docx)

![Niagara Power Status Digital Twin Pipeline](Niagara%20power%20status%20digital%20twin%20pipeline.png)

---

## 1. Hardware & Device Model (Dry-Contact Relays)

Each school (`Boys_School` and `Girls_School`) monitors **3 physical electrical/fire devices** wired via **dry-contact relays** into channels of a **Niagara I/O module** (8 core points per school; any additional custom points sent by Niagara are dynamically ingested too):

| Device (Brick Equipment) | Niagara Point (`field_name` / `source Name`) | Canonical `sensor_id` (`*` = `BOYS`/`GIRLS`) | Normal State | Confirmed Alarm State | Fault Severity |
| :--- | :--- | :--- | :--- | :--- | :---: |
| **Main Breaker (SCECO Input)**<br>`equip:Main_SCECO_Incomer` | `Main_SCECO_Input_L1`<br>`Main_SCECO_Input_L2`<br>`Main_SCECO_Input_L3` | `MOE-*-SCECO-L1`<br>`MOE-*-SCECO-L2`<br>`MOE-*-SCECO-L3` | `"Phase Available"` | `"Phase Loss"` | `HIGH` |
| **UPS Output**<br>`equip:Main_UPS` | `UPS_Output_L1`<br>`UPS_Output_L2`<br>`UPS_Output_L3` | `MOE-*-UPS-L1`<br>`MOE-*-UPS-L2`<br>`MOE-*-UPS-L3` | `"Phase Available"` | `"Phase Loss"` | `CRITICAL` |
| **Fire Alarm Panel (FACP)**<br>`equip:Fire_Alarm_Panel` | `Fire_Alarm_Status`<br>`Fire_Alarm_Panel_Power_Status` | `MOE-*-FACP-ALARM`<br>`MOE-*-FACP-POWER` | `"Normal"`<br>`"Power Available"` | `"In Fire"`<br>`"Power Loss"` | `CRITICAL`<br>`CRITICAL` |

> **Fail-Safe & Dynamic Fields:** Core 8 point names are matched case-insensitively (tolerating spaces/hyphens). Any extra custom fields sent under `"System Status"` are automatically ingested with sensor ID `MOE-{BOYS|GIRLS}-EXT-<SLUG>` (never silently ignored). Unknown/blank strings normalize to `UNKNOWN` (`SENSOR_OFFLINE`), and any non-healthy string fails safe to fault (`OFF` / `ALARM`).

---

## 2. All 4 Supported Inbound Payload Formats (Single Webhook)

A single CDE webhook handles **all 4 Niagara payload formats** transparently:

* **Primary Single Endpoint (recommended for Format 1, 2 & 4 Combined):**
  `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status`
* **Optional Per-School Scoped Endpoints (required only if sending standalone Format 3 alarms):**
  * `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL`
  * `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL`

### Format 1 — Real-Time Data (Healthy)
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

### Format 2 — Real-Time Data (Change Value to Alarm)
```json
{
  "Boys_School": {
    "System Status": {
      "Main_SCECO_Input_L1": "Phase Loss",
      "Main_SCECO_Input_L2": "Phase Loss",
      "Main_SCECO_Input_L3": "Phase Loss",
      "UPS_Output_L1": "Phase Loss",
      "UPS_Output_L2": "Phase Loss",
      "UPS_Output_L3": "Phase Loss",
      "Fire_Alarm_Status": "In Fire",
      "Fire_Alarm_Panel_Power_Status": "Power Loss"
    }
  }
}
```

### Format 3 — Standalone 10-Field Alarm Record (Offnormal -> Normal Lifecycle)
```json
{
  "timestamp": "2026-12-13 21:05:04.648+0300",
  "uuid": "c43e8914-07b4-4f3b-962c-c12680402890",
  "source Name": "Fire_Alarm_Panel_Power_Status",
  "alarm Message": "Fire Alarm Panel Power is in Loss!",
  "alarm Severity": "Critical",
  "source State": "Offnormal",
  "normal Time": "",
  "ack State": "Unacked",
  "ack Required": true,
  "ack Time": ""
}
```
*Return-to-Normal (reuses the **same `uuid`** and **same `source Name`**):*
```json
{
  "timestamp": "2026-12-13 21:05:04.648+0300",
  "uuid": "c43e8914-07b4-4f3b-962c-c12680402890",
  "source Name": "Fire_Alarm_Panel_Power_Status",
  "alarm Message": "Fire Alarm Panel Power Back To Normal",
  "alarm Severity": "Critical",
  "source State": "Normal",
  "normal Time": "2026-12-13 21:12:02.320+0300",
  "ack State": "Unacked",
  "ack Required": true,
  "ack Time": ""
}
```

### Format 4 — Combined Concatenated Real-Time + Alarm Body (`{...}{...}`)
Niagara concatenates two JSON objects directly back-to-back in a single HTTP request body (no array brackets or comma):
```json
{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-13 21:34:06.895+0300","uuid":"a8589845-b293-41fb-97b3-ed6a09b551b4","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:36:34.769+0300","ack State":"Unacked","ack Required":true,"ack Time":""}
```

---

## 3. Parsing & Dual-Key Alarm Correlation Architecture

### 3.1 Multi-JSON Raw Stream Parser (`building/src/niagara_adapter.py`)
* FastAPI reads raw request bytes (`await request.body()`) and extracts all JSON objects sequentially via `json.JSONDecoder().raw_decode()`.
* Automatically accepts: single JSON object `{...}`, concatenated objects `{...}{...}`, NDJSON `{...}\n{...}`, and JSON arrays `[{...}, {...}]`.
* **School Resolution:**
  * In **Combined** bodies (`Format 4`), alarm objects automatically inherit the school (`MOE_BOYS_SCHOOL` or `MOE_GIRLS_SCHOOL`) from their paired Real-Time snapshot object in the same HTTP request.
  * In **Standalone** alarm bodies (`Format 3`), school is resolved from the URL path `{school_id}` (`/v1/niagara/power-status/MOE_BOYS_SCHOOL` or `/MOE_GIRLS_SCHOOL`), `X-School-Id` header, or optional `school` key inside the JSON (returns `422` if ambiguous).

### 3.2 Dual-Key Alarm Correlation (`uuid` + Physical Device/Point)
Every 10-field alarm record is correlated on **both**:
1. **`uuid` (Alarm Episode Lifecycle):**
   * **Alarm Raised (`source State: "Offnormal"`):** Creates 1 row in `silver.niagara_alarms` (`PRIMARY KEY (alarm_uuid)`) with `lifecycle_status = "ACTIVE"`, `raised_message = "Fire Alarm Panel Power is in Loss!"`, `raised_time = 2026-12-13T18:05:04.648Z`, `normal_time = NULL`, `duration_seconds = NULL`.
   * **Back to Normal (`source State: "Normal"`, SAME `uuid`):** Updates that **exact same row** in-place to `lifecycle_status = "CLEARED"`, preserves `raised_message`, sets `cleared_message = "Fire Alarm Panel Power Back To Normal"`, `normal_time = 2026-12-13T18:12:02.320Z`, and computes **`duration_seconds = 417.67`** (`normal_time - raised_time`).
   * **Acknowledgement (`ack State: "Acked"`):** Updates `ack_state` and `ack_time` on the same `alarm_uuid` row without losing alarm history.
   * **Transition Deduplication:** Raw transitions are archived in `raw.niagara_alarm_events` with unique key `(alarm_uuid, source_state, normal_time_raw, ack_state)` so retries are deduplicated while `Offnormal -> Normal -> Acked` transitions for the same `uuid` are never dropped.
2. **Physical Device / Point (`school_id` + `sensor_id` + `brick_equipment_uri`):**
   * Resolves `"source Name": "Fire_Alarm_Panel_Power_Status"` to `MOE-BOYS-FACP-POWER` and `urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel`.
   * Links active alarm metadata (`active_alarm_uuid`, `active_alarm_message`) onto the point inside `GET /v1/schools/{school_id}/power-status` and `schools/{school_id}/power/status`, and computes `active_alarm_count` at the school level.
   * If a standalone alarm arrives without a Real-Time snapshot, CDE also synchronizes that point's latest status (`Offnormal` -> fault, `Normal` -> healthy) so the Digital Twin stays consistent.

---

## 4. Data Mart Schema Additions (`building/db/schema.sql`)

| Table | Layer | Primary / Unique Key | Purpose |
| :--- | :--- | :--- | :--- |
| `raw.niagara_alarm_events` | Bronze | `UNIQUE (alarm_uuid, source_state, normal_time_raw, ack_state)` | Immutable audit log of every alarm transition + MinIO `s3://lake-raw/building/niagara_alarms/dt=YYYY-MM-DD/*.json.gz` |
| `silver.niagara_alarms` | Silver | `PRIMARY KEY (alarm_uuid)` | Correlated alarm lifecycle (`ACTIVE` / `CLEARED`), `raised_message`, `cleared_message`, `duration_seconds`, `ack_state`, `sensor_id`, and Brick URIs |
| `silver.fact_power_events` / `silver.sensor_latest_status` | Silver | Existing | Real-Time COV history & O(1) latest point status (unchanged) |

---

## 5. Transformed Digital Twin Delivery (WebSockets + REST Reconciliation)

CDE transforms Niagara's raw combined stream into **clean, standard JSON** delivered via **Mosquitto WebSockets (`wss://isems-office-cde-mq.somesolutions.xyz:443`)** under the existing read-only subscription **`schools/+/power/#`** (zero MQ ACL changes needed):

| Channel | Topic / Endpoint | Retain / Mode | Purpose |
| :--- | :--- | :---: | :--- |
| **MQ WSS — Real-Time State** | `schools/{school_id}/power/status` | `QoS 1`, **`retain=True`** | Full 8+ point snapshot + `active_alarm_count` + per-point `active_alarm_uuid` & `active_alarm_message` |
| **MQ WSS — Correlated Alarms** | `schools/{school_id}/power/alarms` | `QoS 1`, `retain=False` | Live alarm lifecycle events (`ACTIVE` / `CLEARED` / `Acked`) keyed by `uuid` + `sensor_id` |
| **MQ WSS — Point COV Events** | `schools/{school_id}/power/{sensor_id}/events` | `QoS 1`, `retain=False` | Granular CloudEvents 1.0 per-point state transitions |
| **REST — State Reconciliation** | `GET /v1/schools/power-status`<br>`GET /v1/schools/{school_id}/power-status` | HTTP `GET` | Cold-start & periodic 30s reconciliation (`points`, pre-grouped `panels` (`mains`, `ups_output`, `fire_alarm_panel`), `data_room` `PMS01`, and `recent_status_changes[]` for **D15.1–D15.5**) |
| **REST — Alarm Reconciliation** | `GET /v1/niagara/alarms`<br>`?school_id=&panel_group=&alert_category=&active_only=&ack_state=&limit=` | HTTP `GET` | Correlated alarms + grouped `open_sources[]` (`open_sources_count`, `open_alarms_count`, `unacked_count`) tagged with `panel_group`, `alert_category`, `priority`, `detected_by`, `location` |
| **REST — Alarm Acknowledge** | `POST /v1/niagara/alarms/{alarm_uuid}/ack`<br>`POST /v1/niagara/alarms/ack-all` | HTTP `POST` | Powers `[✓ Acknowledge]` & `[✓ Acknowledge all]` (**D15.1.3 / D15.2.1 / D15.3.1**); updates `silver.niagara_alarms`, audits to CR2 SIEM, and broadcasts live on `schools/{id}/power/alarms` |

### Example MQ Payload — `schools/MOE_BOYS_SCHOOL/power/alarms` (Back to Normal)
```json
{
  "school_id": "MOE_BOYS_SCHOOL",
  "school_name": "Boys School",
  "sensor_id": "MOE-BOYS-FACP-POWER",
  "subsystem": "niagara_fire",
  "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel",
  "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-FACP-POWER_Alarm",
  "uuid": "c43e8914-07b4-4f3b-962c-c12680402890",
  "source_name": "Fire_Alarm_Panel_Power_Status",
  "lifecycle_status": "CLEARED",
  "source_state": "Normal",
  "alarm_severity": "Critical",
  "alarm_message": "Fire Alarm Panel Power Back To Normal",
  "raised_message": "Fire Alarm Panel Power is in Loss!",
  "cleared_message": "Fire Alarm Panel Power Back To Normal",
  "timestamp": "2026-12-13T18:05:04.648Z",
  "normal_time": "2026-12-13T18:12:02.320Z",
  "duration_seconds": 417.67,
  "ack_state": "Unacked",
  "ack_required": true,
  "ack_time": null,
  "simulated": false
}
```

---

## 6. Deployment & Verification Commands

### 6.1 Deploy to Production (`/opt/cde`)
```bash
cd /opt/cde
git pull

# 1. Rebuild & restart cde-building-api (auto-applies new raw.niagara_alarm_events & silver.niagara_alarms DDL)
./building/scripts/deploy_building.sh --enable-mqtt

# 2. Update Kong /v1/niagara route to allow GET /v1/niagara/alarms (alongside POST & OPTIONS)
./apigw/scripts/setup_building_power.sh
```

*(No Mosquitto ACL script re-run is required — `dt-power-sub` and `school-power-pub` already have `schools/+/power/#`, which includes `schools/+/power/alarms`.)*

### 6.2 End-to-End Verification (`curl.exe` PowerShell from Laptop)

**1. Send Combined `{RealTime}{Alarm}` — Alarm Raised (`Offnormal`):**
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**2. Send Combined `{RealTime}{Alarm}` — Back to Normal (SAME `uuid`, computes `duration_seconds: 417.67`):**
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:12:02.320+0300","ack State":"Unacked","ack Required":true,"ack Time":""}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**3. Reconcile State, Panel Cards, Open Alarm Sources & Acknowledge (`D15.1` – `D15.5`):**
```powershell
# State snapshot (includes pre-grouped panels, data_room PMS01, recent_status_changes & active_alarm_count)
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/schools/MOE_BOYS_SCHOOL/power-status -H "X-API-Key: cde-building-power-key-2026"

# Correlated alarm lifecycles + grouped open_sources[] (supports ?panel_group=mains|ups_output|fire_alarm_panel)
curl.exe -s "https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL&limit=20" -H "X-API-Key: cde-building-power-key-2026"

# Acknowledge a single alarm (D15.1.3 / D15.2.1 / D15.3.1) or all unacked alarms for a school
curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms/c43e8914-07b4-4f3b-962c-c12680402890/ack -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" -d "{\"acked_by\":\"dt-operator\"}"
curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms/ack-all -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" -d "{\"school_id\":\"MOE_BOYS_SCHOOL\",\"acked_by\":\"dt-operator\"}"
```

**4. Listen Live on Production MQ WSS (shows both `power/status` and `power/alarms`):**
```powershell
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/#"
```

---

## 7. Operational Note — Staleness Watchdog vs. Change-Only Transmission

If Niagara is configured to push **only on change of state** (with no periodic 10s/60s heartbeat when healthy), disable the 60-second staleness watchdog in `building/docker-compose.yml` or `/opt/cde/building/.env`:
```env
NIAGARA_WATCHDOG_ENABLED=false
```
If Niagara **does** push a periodic Real-Time heartbeat every 10 seconds alongside event-driven alarms, keep `NIAGARA_WATCHDOG_ENABLED=true` (`NIAGARA_STALE_THRESHOLD_SECONDS=60`) so loss of connectivity is detected automatically.
