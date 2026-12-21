# Digital Twin Power Monitoring Integration Guide (CDE — MoE Schools)

**Audience:** Digital Twin Engineering Team (3D Web / Unity / Unreal / Three.js / Vizzio Developers)  
**Source Platform:** Common Data Environment (CDE)  
**Covered Sites:** MoE Boys School (`MOE_BOYS_SCHOOL`) & MoE Girls School (`MOE_GIRLS_SCHOOL`)  
**Protocols:** MQTT over Secure WebSockets (`WSS`) + HTTPS REST (`JSON`)  
**Reference Simulator:** [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) *(unified Power + HikCentral Door Access viewer — auto-connects to Production Cloudflare on open)*  
**Companion Access Control Guide:** [`digital-twin-hikvision-access-guide.md`](digital-twin-hikvision-access-guide.md)  

---

## 1. Integration Architecture (Dual-Mode Pattern)

To keep the 3D Digital Twin **instantaneously responsive** while staying **100% resilient against network drops or browser tab suspension**, integrate using the CDE **Two-Tier Dual-Mode Pattern**:

| Tier | Protocol | Endpoint / Topic | Purpose |
| :--- | :--- | :--- | :--- |
| **Tier 1 — Real-Time Push** | **MQTT over WSS** (QoS 1) | `schools/+/power/status` *(retained)*<br>`schools/+/power/+/events` | Instant (< 100 ms) live updates whenever any electrical phase, UPS output, fire alarm, or online/offline state changes. |
| **Tier 2 — REST Snapshot & History** | **HTTPS REST** | `GET /v1/schools/power-status`<br>`GET /v1/schools/{school_id}/power-status` | Initial 3D scene hydration on boot, periodic **30–60s background reconciliation**, historical event timelines, KPIs, and fault impact graph. |

![Niagara Power Status — CDE Brick & Digital Twin Pipeline](Niagara%20power%20status%20digital%20twin%20pipeline.png)

### Recommended Client Lifecycle

1. **On 3D Scene Boot:** Call `GET /v1/schools/power-status` to immediately render current status for both schools.
2. **Establish Live Stream:** Connect over MQTT-over-WSS and subscribe to `schools/+/power/status` (and optionally `schools/+/power/+/events` for alarm popups). Because the status topic uses `retain=True`, the broker immediately delivers the latest cached state on every connect/reconnect.
3. **Background Reconciliation:** Poll `GET /v1/schools/power-status` every **30–60 seconds** to verify `is_stale` and self-heal any missed WebSocket frames.

---

## 2. Tier 1 — Real-Time Push (MQTT over WebSockets / WSS)

### 2.1 Connection Details

| Parameter | Production (Public TLS / Cloudflare) | Local / On-Premise LAN |
| :--- | :--- | :--- |
| **Broker URL** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | `ws://<CDE_HOST>:9002` |
| **Transport** | MQTT 3.1.1 / 5.0 over WebSockets | MQTT 3.1.1 / 5.0 over WebSockets |
| **WebSocket Path** | `/` | `/` |
| **Username** | `dt-power-sub` *(read-only ACL)* | `dt-power-sub` *(read-only ACL)* |
| **Password** | `DtPowerSub!2026` *(rotate before final cutover if required)* | `DtPowerSub!2026` |
| **Keepalive** | `45 seconds` *(recommended for TLS proxy stability)* | `45 seconds` |
| **QoS** | `1` (At-least-once delivery) | `1` |
| **Access Scope** | Subscribe-only on `schools/+/power/#` (publish denied) | Subscribe-only on `schools/+/power/#` |

### 2.2 Topic Directory

| Topic Pattern | Retained? | When Published | Use in Digital Twin |
| :--- | :---: | :--- | :--- |
| `schools/{school_id}/power/status` | **Yes** (`retain=True`) | On any point state change, offline timeout (> 60s), or recovery | **Primary state topic.** Contains the full 8-point snapshot + derived school status (`overall_status`, `power_mode`, `fire_alarm_active`, `is_stale`). |
| `schools/{school_id}/power/{sensor_id}/events` | No (`retain=False`) | Only when a specific point changes state (COV) | **Event/alarm feed.** CloudEvents 1.0 payload for toast alerts, alarm ticker, or jumping camera to the affected electrical panel. |

*Wildcard subscriptions:*
* Subscribe to **`schools/+/power/status`** to receive live state snapshots for **both** Boys School and Girls School.
* Subscribe to **`schools/+/power/#`** to receive both snapshots and granular per-sensor CloudEvents.

### 2.3 Message Payload — `schools/{school_id}/power/status`

```json
{
  "school_id": "MOE_BOYS_SCHOOL",
  "school_name": "Boys School",
  "overall_status": "CRITICAL",
  "power_mode": "ON_UPS_BATTERY",
  "fire_alarm_active": true,
  "is_stale": false,
  "last_heartbeat_at": "2026-12-16T02:06:05Z",
  "last_state_change_at": "2026-12-16T02:06:05Z",
  "points": {
    "Main_SCECO_Input_L1": {
      "sensor_id": "MOE-BOYS-SCECO-L1",
      "subsystem": "niagara_power",
      "status": "OFF",
      "alert_type": "POWER_LOSS",
      "raw": "Phase Failure",
      "severity": "HIGH",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-SCECO-L1_Status",
      "last_event_time": "2026-12-16T02:06:05Z"
    },
    "Main_SCECO_Input_L2": {
      "sensor_id": "MOE-BOYS-SCECO-L2",
      "subsystem": "niagara_power",
      "status": "ON",
      "alert_type": "POWER_RESTORED",
      "raw": "Phase Available",
      "severity": "INFO",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-SCECO-L2_Status",
      "last_event_time": "2026-12-16T02:00:00Z"
    },
    "Main_SCECO_Input_L3": {
      "sensor_id": "MOE-BOYS-SCECO-L3",
      "subsystem": "niagara_power",
      "status": "ON",
      "alert_type": "POWER_RESTORED",
      "raw": "Phase Available",
      "severity": "INFO",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-SCECO-L3_Status",
      "last_event_time": "2026-12-16T02:00:00Z"
    },
    "UPS_Output_L1": {
      "sensor_id": "MOE-BOYS-UPS-L1",
      "subsystem": "niagara_power",
      "status": "ON",
      "alert_type": "POWER_RESTORED",
      "raw": "Phase Available",
      "severity": "INFO",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-UPS-L1_Status",
      "last_event_time": "2026-12-16T02:00:00Z"
    },
    "UPS_Output_L2": {
      "sensor_id": "MOE-BOYS-UPS-L2",
      "subsystem": "niagara_power",
      "status": "ON",
      "alert_type": "POWER_RESTORED",
      "raw": "Phase Available",
      "severity": "INFO",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-UPS-L2_Status",
      "last_event_time": "2026-12-16T02:00:00Z"
    },
    "UPS_Output_L3": {
      "sensor_id": "MOE-BOYS-UPS-L3",
      "subsystem": "niagara_power",
      "status": "ON",
      "alert_type": "POWER_RESTORED",
      "raw": "Phase Available",
      "severity": "INFO",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-UPS-L3_Status",
      "last_event_time": "2026-12-16T02:00:00Z"
    },
    "Fire_Alarm_Status": {
      "sensor_id": "MOE-BOYS-FACP-ALARM",
      "subsystem": "niagara_fire",
      "status": "ALARM",
      "alert_type": "FIRE_ALARM",
      "raw": "Alarm",
      "severity": "CRITICAL",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-FACP-ALARM_Fire",
      "last_event_time": "2026-12-16T02:06:05Z"
    },
    "Fire_Alarm_Panel_Power_Status": {
      "sensor_id": "MOE-BOYS-FACP-POWER",
      "subsystem": "niagara_fire",
      "status": "ON",
      "alert_type": "POWER_RESTORED",
      "raw": "Power Available",
      "severity": "INFO",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel",
      "brick_point_uri": "urn:brick:site:MOE_BOYS_SCHOOL:point:MOE-BOYS-FACP-POWER_Status",
      "last_event_time": "2026-12-16T02:00:00Z"
    }
  }
}
```

> **Dynamic Extra Points:** Beyond the 8 core fields above, if Niagara sends additional custom points (e.g., `Generator_Status`, `MDB_Breaker_Status`), CDE dynamically ingests them and includes them in `points` with sensor IDs formatted as `MOE-{BOYS|GIRLS}-EXT-<SLUG>` (and publishes COV events on `schools/{school_id}/power/MOE-*-EXT-*/events`). Render `points` dynamically rather than hardcoding only the 8 keys so new vendor points appear automatically.

### 2.4 Message Payload — `schools/{school_id}/power/{sensor_id}/events` (CloudEvents 1.0)

```json
{
  "specversion": "1.0",
  "id": "niagara-moe-boys-sceco-l1-20261216T020605-a1b2c3d4e5f6",
  "source": "//niagara/schools/MOE_BOYS_SCHOOL",
  "type": "sg.cde.power.alert.raised.v1",
  "subject": "MOE-BOYS-SCECO-L1",
  "time": "2026-12-16T02:06:05Z",
  "datacontenttype": "application/json",
  "data": {
    "sensor_id": "MOE-BOYS-SCECO-L1",
    "school_id": "MOE_BOYS_SCHOOL",
    "power_status": "OFF",
    "alert_type": "POWER_LOSS",
    "severity": "HIGH",
    "location": {
      "building": "Boys School Main Building",
      "level": "1",
      "room": "Main Electrical Room",
      "panel": "Main SCECO Incomer (Boys School)"
    },
    "vendor_raw_value": "Phase Failure",
    "simulated": false
  }
}
```

### 2.5 Reference Web Client Snippet (`mqtt.js`)

```javascript
import mqtt from "mqtt";

const client = mqtt.connect("wss://isems-office-cde-mq.somesolutions.xyz:443", {
  username: "dt-power-sub",
  password: "DtPowerSub!2026",
  keepalive: 45,
  reconnectPeriod: 3000,
  clean: true,
});

client.on("connect", () => {
  client.subscribe("schools/+/power/status", { qos: 1 });
  client.subscribe("schools/+/power/+/events", { qos: 1 });
});

client.on("message", (topic, payloadBuf) => {
  const data = JSON.parse(payloadBuf.toString("utf-8"));
  if (topic.endsWith("/power/status")) {
    // Update 3D building/panel indicators from data.overall_status, data.power_mode, data.points
    updateSchoolPowerUI(data);
  } else if (topic.endsWith("/events")) {
    // Trigger toast notification / alarm ticker from CloudEvent data.data
    pushAlarmFeed(data);
  }
});
```

---

## 3. Tier 2 — REST API (Boot, Reconciliation, History & Knowledge Graph)

### 3.1 Base URL & Authentication

| Parameter | Value |
| :--- | :--- |
| **Production Base URL** | `https://isems-office-cde.somesolutions.xyz` |
| **LAN / On-Premise URL** | `http://<CDE_GATEWAY_HOST>:8088` *(Prod LAN: `http://10.65.51.252:8088`)* |
| **Auth Header** | `X-API-Key: cde-building-power-key-2026` |
| **Rate Limit** | `600 requests/minute` |

### 3.2 Endpoint Directory

| Method & Endpoint | Purpose |
| :--- | :--- |
| `GET /v1/schools/power-status` | Latest 8-point power & fire status for **all schools** (`MOE_BOYS_SCHOOL` + `MOE_GIRLS_SCHOOL`) in one call. |
| `GET /v1/schools/{school_id}/power-status` | Latest 8-point power & fire status for one school (`MOE_BOYS_SCHOOL`, `MOE_GIRLS_SCHOOL`, `Boys_School`, or `Girls_School`). Returns exact same JSON shape as Section 2.3. |
| `GET /v1/sensors?school_id={school_id}` | Full sensor inventory & Brick spatial/equipment hierarchy. |
| `GET /v1/sensors/{sensor_id}/status` | Latest status & Brick context for a single sensor (e.g., `MOE-BOYS-SCECO-L1`). |
| `GET /v1/power-events?school_id={school_id}&from={ISO}&to={ISO}&limit=50&cursor={cursor}` | Cursor-paginated historical state-change (COV) timeline for UI history panels. |
| `GET /v1/datamart/schools/{school_id}/summary?granularity=HOURLY\|DAILY` | Pre-aggregated Gold Data Mart KPIs (outage counts, restored counts, total downtime seconds). |
| `GET /v1/kg/assets/{asset_uri}/impact` | Downstream blast-radius traversal (`Main_SCECO_Incomer` → `Main_UPS` → `Fire_Alarm_Panel`). |
| `GET /v1/kg/assets/{asset_uri}/root-cause` | Upstream dependency trace (`Fire_Alarm_Panel` → `Main_UPS` → `Main_SCECO_Incomer`). |

### 3.3 Quick REST Examples

```javascript
const headers = { "X-API-Key": "cde-building-power-key-2026" };
const baseUrl = "https://isems-office-cde.somesolutions.xyz";

// 1. Initial load / 30-60s reconciliation for both schools
const allSchools = await fetch(`${baseUrl}/v1/schools/power-status`, { headers }).then(r => r.json());

// 2. Single school snapshot
const boys = await fetch(`${baseUrl}/v1/schools/MOE_BOYS_SCHOOL/power-status`, { headers }).then(r => r.json());

// 3. Historical outage/alarm timeline (latest 20 state transitions)
const history = await fetch(`${baseUrl}/v1/power-events?school_id=MOE_BOYS_SCHOOL&limit=20`, { headers }).then(r => r.json());

// 4. Downstream fault blast radius
const impact = await fetch(
  `${baseUrl}/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer/impact`,
  { headers }
).then(r => r.json());
```

---

## 4. Recommended 3D Digital Twin Visual State Mapping

Use the pre-computed top-level fields (`overall_status`, `power_mode`, `fire_alarm_active`, `is_stale`) to drive building highlights, status badges, and alarms consistently:

| Field & Value | Meaning | Suggested 3D UI Treatment |
| :--- | :--- | :--- |
| `overall_status: "NORMAL"` | All mains phases, UPS outputs, and fire panel healthy | Green status badge |
| `overall_status: "WARNING"` | Mains phase fault while UPS is holding load, or FACP power fault | Amber highlight + warning banner |
| `overall_status: "CRITICAL"` | Fire alarm active (`fire_alarm_active: true`) OR UPS output degraded/outage | Red pulsing highlight + priority alarm modal |
| `overall_status: "OFFLINE"` | `is_stale: true` (no Niagara heartbeat received for `> 60s`) | Grey / hatched badge — display `"Telemetry Offline"` (never show stale green) |
| `power_mode: "MAINS"` | Normal SCECO utility + UPS power | `"Utility Mains"` |
| `power_mode: "ON_UPS_BATTERY"` | Utility phase lost; UPS still powering load | `"Running on UPS Battery"` (amber) |
| `power_mode: "UPS_DEGRADED"` | One or two UPS output phases down | `"UPS Phase Fault"` (red) |
| `power_mode: "POWER_OUTAGE"` | All three UPS output phases down | `"Total Power Outage"` (red) |

---

## 5. School, Equipment & Sensor ID Reference (For 3D Mesh Binding)

| School (`school_id`) | Equipment (`brick_equipment_uri`) | Point Key | `sensor_id` | Point `status` Values |
| :--- | :--- | :--- | :--- | :--- |
| `MOE_BOYS_SCHOOL` | `urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer` | `Main_SCECO_Input_L1..L3` | `MOE-BOYS-SCECO-L1`..`L3` | `ON` / `OFF` / `UNKNOWN` |
| `MOE_BOYS_SCHOOL` | `urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS` | `UPS_Output_L1..L3` | `MOE-BOYS-UPS-L1`..`L3` | `ON` / `OFF` / `UNKNOWN` |
| `MOE_BOYS_SCHOOL` | `urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel` | `Fire_Alarm_Status` | `MOE-BOYS-FACP-ALARM` | `NORMAL` / `ALARM` / `UNKNOWN` |
| `MOE_BOYS_SCHOOL` | `urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel` | `Fire_Alarm_Panel_Power_Status` | `MOE-BOYS-FACP-POWER` | `ON` / `OFF` / `UNKNOWN` |
| `MOE_GIRLS_SCHOOL` | `urn:brick:site:MOE_GIRLS_SCHOOL:equip:Main_SCECO_Incomer` | `Main_SCECO_Input_L1..L3` | `MOE-GIRLS-SCECO-L1`..`L3` | `ON` / `OFF` / `UNKNOWN` |
| `MOE_GIRLS_SCHOOL` | `urn:brick:site:MOE_GIRLS_SCHOOL:equip:Main_UPS` | `UPS_Output_L1..L3` | `MOE-GIRLS-UPS-L1`..`L3` | `ON` / `OFF` / `UNKNOWN` |
| `MOE_GIRLS_SCHOOL` | `urn:brick:site:MOE_GIRLS_SCHOOL:equip:Fire_Alarm_Panel` | `Fire_Alarm_Status` | `MOE-GIRLS-FACP-ALARM` | `NORMAL` / `ALARM` / `UNKNOWN` |
| `MOE_GIRLS_SCHOOL` | `urn:brick:site:MOE_GIRLS_SCHOOL:equip:Fire_Alarm_Panel` | `Fire_Alarm_Panel_Power_Status` | `MOE-GIRLS-FACP-POWER` | `ON` / `OFF` / `UNKNOWN` |

**Dependency Topology (for 3D power-flow animation & root-cause highlighting):**
`Main_SCECO_Incomer` $\rightarrow$ `Main_UPS` $\rightarrow$ `Fire_Alarm_Panel`

---

## 6. End-to-End Verification Steps (Using `power_digital_twin_simulator.html`)

Before wiring your 3D engine, use the bundled reference client [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) to verify connectivity, credentials, REST boot hydration, and live MQTT push updates:

1. **Open the Reference Simulator (Auto-Connects to Production Cloudflare):**
   * Double-click `power_digital_twin_simulator.html` in Chrome or Edge (no web server required).
   * It defaults directly to **`Production Cloudflare (HTTPS + WSS :443)`** and auto-connects on open using:
     * **CDE REST API Base URL:** `https://isems-office-cde.somesolutions.xyz`
     * **X-API-Key:** `cde-building-power-key-2026`
     * **MQ WebSocket Broker URL:** `wss://isems-office-cde-mq.somesolutions.xyz:443`
     * **MQ Username / Password:** `dt-power-sub` / `DtPowerSub!2026`
   * Clicking any preset button (**Local Docker**, **Direct API**, or **Production Cloudflare**) auto-connects in 1 click and remembers your selection across `F5` reloads.
2. **Confirm Dual-Mode Connectivity (Top-Right Badges):**
   * `REST: Synced (...)` (green) — verifies `GET /v1/schools/power-status` (and `/v1/hikvision/doors/status`) hydrated both Boys & Girls schools on boot.
   * `MQ: Connected (WSS/WS)` (green) — verifies live MQTT-over-WSS subscription to `schools/+/power/#` and `schools/+/access/#` (`keepalive = 45s`).
3. **Verify Live MQ Refresh on State Transitions:**
   * Trigger a state change (either using the in-page **Normal / SCECO L1 Fail / UPS Outage / Fire Alarm** buttons during UAT, or while the CDE/Niagara team sends test payloads to `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status`).
   * Confirm the affected school card flashes cyan, displays **`Source: MQ Live Push`**, updates all 8 points and its power-flow schematic (`NORMAL` green → `WARNING` / `ON_UPS_BATTERY` amber → `CRITICAL` red), and logs `[MQ-SNAP]` + `[MQ-EVT]` in the Live Telemetry Stream.
   * *(Note: In live production mode, if no Niagara 10s heartbeat arrives for `> 60s`, the CDE staleness watchdog automatically transitions the school to `OFFLINE` / `is_stale: true` so stale green status is never shown.)*
4. **Verify Reload & Retained State Recovery:**
   * While a school is in `WARNING` or `CRITICAL`, press **`F5`** to reload the browser tab.
   * Confirm the exact state restores immediately via **REST Boot** (`GET /v1/schools/power-status`) and **MQ Retained** (`schools/+/power/status [RETAINED]`).
5. **Verify Periodic REST Reconciliation:**
   * Observe the `Sync: 30s` countdown in the header — at `0s`, confirm `[REST] GET /v1/schools/power-status (reconcile)` runs cleanly and refreshes `last_heartbeat_at` / `is_stale`.

---

## 7. Confirmation Checklist (Please Return to CDE Team)

| # | Item | Digital Twin Team Response |
| :--- | :--- | :--- |
| 1 | **Real-time protocol:** Confirm your DT runtime can connect via **MQTT over WSS** (`mqtt.js` / Paho / MQTTnet), or advise if you require plain WebSocket / Socket.IO instead. | *(To be confirmed)* |
| 2 | **3D asset IDs:** Share exact 3D scene node/panel IDs for Boys School & Girls School if you need them mapped into CDE's Brick model. | *(To be confirmed)* |
| 3 | **Reconciliation interval:** Confirm preferred background REST sync interval (recommended: `30–60s`). | *(To be confirmed)* |
| 4 | **UAT test window:** Preferred date/time to run live simulated power-loss, fire-alarm, and offline-timeout visual checks with CDE. | *(To be confirmed)* |
