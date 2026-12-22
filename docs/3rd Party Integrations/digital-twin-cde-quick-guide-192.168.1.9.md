# Digital Twin — CDE LAN Integration Quick Guide (`192.168.1.9`)

Simple developer guide for the **3rd-Party Digital Twin** team to connect directly to the on-premise Windows **Common Data Environment (CDE)** server at **`192.168.1.9`** for **Niagara Power & Fire (`D15.1`–`D15.5`)**, **Navori Digital Signage (`D16.1`–`D16.2`)**, and **HikCentral Pro Access Control**.

> **Working Reference Examples Included:**
> - **Power, Access & Signage All-in-One:** Open [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) in Chrome/Edge → set API Base URL to `http://192.168.1.9:8088` and MQ URL to `ws://192.168.1.9:9002`, then click **Reconnect** *(or click **Local Docker** if opening directly on `192.168.1.9`)*.
> - **Dedicated Signage Live Map & Click-to-Inspect Twin:** Open [`signage_digital_twin_simulator.html`](signage_digital_twin_simulator.html) in Chrome/Edge → set API Base URL to `http://192.168.1.9:8088` and MQ URL to `ws://192.168.1.9:9002`, then click **Reconnect** *(or click **Local Kong (:8088)** if opening on `192.168.1.9`)*.

---

## 1. Connection & Authentication (`192.168.1.9`, 2-Tier Pattern)

CDE uses a **2-tier real-time pattern**:
1. **Boot & Reconcile (REST HTTP):** Load initial state on page load (and re-sync on reconnect or every 30s).
2. **Live Updates (MQTT over WebSockets):** Receive instant (`< 100 ms`) COV state pushes, alarms, and signage updates without polling.

| Channel | URL | Credentials / Headers | Notes |
| :--- | :--- | :--- | :--- |
| **REST API (Kong HTTP)** | `http://192.168.1.9:8088` | Header: `X-API-Key: cde-building-power-key-2026` | CORS enabled (`GET, POST, PUT, OPTIONS`) |
| **Live Push (Mosquitto WS)** | `ws://192.168.1.9:9002` | Username: `dt-power-sub`<br>Password: `DtPowerSub!2026` | Read-only subscriber · `keepalive: 45` · `QoS 1` |

---

## 2. Live WebSocket Topics (`mqtt.js` over WS `:9002`)

Subscribe to these topics with `QoS 1` (read-only user `dt-power-sub` is pre-authorized for all of them):

| Vertical | Topic | Retained? | Payload Summary |
| :--- | :--- | :---: | :--- |
| **Power & Fire** | `schools/+/power/status` | **Yes** | Full 8+ point school snapshot (`overall_status`, `power_mode`, `fire_alarm_active`, `panels`, `recent_status_changes`, `points`) |
| **Power & Fire** | `schools/+/power/alarms` | No | Live correlated Niagara alarms (`ACTIVE` / `CLEARED` / `Acked`, `uuid`, `panel_group`, `alert_category`, `duration_seconds`) |
| **Power & Fire** | `schools/+/power/+/events` | No | Granular CloudEvents 1.0 per-point COV transitions |
| **Digital Signage** | `signage/status` | **Yes** | Fleet snapshot (`total_count`, `online_count`, `offline_count`, `showing_alert_count`, `routine_content_count`, `mapped_count`, `unmapped_count`, `floors[]`, `players[]`) |
| **Digital Signage** | `signage/playlists` | **Yes** | Playlist catalog (`count`, `playlists[]` with `content_items`, `has_preview`, `preview_url`) |
| **Digital Signage** | `signage/players/+/events` | No | Live signage COV, `TRIGGER_COMMAND_ACCEPTED`, and local `ALERT_ACKED` events |
| **Access Control** | `schools/+/access/status` | **Yes** | School door summary (`overall_status`, `door_count`, `active_alarm_count`, `doors[]`) |
| **Access Control** | `schools/+/access/+/events` | No | Live masked access/door alarm events (`ACCESS_GRANTED`, `ACCESS_DENIED`, `FORCED_OPEN`, `CLOSED`) |

---

## 3. REST Endpoints by Vertical (`http://192.168.1.9:8088`)

All requests require `X-API-Key: cde-building-power-key-2026` (plus `Content-Type: application/json` for `POST`/`PUT`).

### 3.1 Niagara Power & Fire (`D15.1` – `D15.5`)
School IDs: `MOE_BOYS_SCHOOL`, `MOE_GIRLS_SCHOOL`

| Method | Endpoint | Purpose / UI Binding |
| :---: | :--- | :--- |
| `GET` | `/v1/schools/power-status` | Reconcile both schools on boot |
| `GET` | `/v1/schools/{school_id}/power-status` | **Power Popup (`D15.1.1`, `D15.1.2`, `D15.2.3`, `D15.3.3`)**: returns `points`, pre-grouped `panels` (`mains`, `ups_output`, `fire_alarm_panel` with `since`), `data_room` (`PMS01`), and `recent_status_changes[]` |
| `GET` | `/v1/niagara/alarms` | **Open Alarm Sources (`D15.1.3`)**: returns `open_sources_count`, `open_alarms_count`, `unacked_count`, grouped `open_sources[]`, and correlated `alarms[]` *(filters: `?school_id=`, `?panel_group=mains\|ups_output\|fire_alarm_panel`, `?alert_category=`, `?active_only=true`)* |
| `POST` | `/v1/niagara/alarms/{alarm_uuid}/ack` | **`[✓ Acknowledge]` button**: body `{"acked_by":"dt-operator","note":"..."}` → updates CDE & broadcasts on `schools/{id}/power/alarms` |
| `POST` | `/v1/niagara/alarms/ack-all` | **`[✓ Acknowledge all]` button**: body `{"school_id":"MOE_BOYS_SCHOOL","acked_by":"dt-operator"}` |

### 3.2 Navori Digital Signage (`D16.1` – `D16.2`)

| Method | Endpoint | Purpose / UI Binding |
| :---: | :--- | :--- |
| `GET` | `/v1/signage/players` | **All Screens (`D16.1.1`–`D16.1.3`)**: KPIs (`total_count`, `online_count`, `offline_count`, `showing_alert_count`, `routine_content_count`, `mapped_count`, `unmapped_count`, `floors[]`) & `players[]` *(filters: `?group_id=`, `?mapped_only=true`, `?floor=GF`)* |
| `GET` | `/v1/signage/players/{player_id}` | **Single-Click Screen Modal (`D16.2.1`–`D16.2.4`)**: one call returns `player`, `screen_card` (`status_label`, `last_report_seconds_ago`, `now_playing`, `next_up`, `location`, `zone`, `hardware_label`, `nearest_camera_id`, `preview_url`), ordered `playlist_loop` (`Playing` / `Next` / `In the loop`), `live_alerts`, `today_alert_messages`, and `playback_today` (`Asia/Riyadh`) |
| `GET` | `/v1/signage/playlists` | Cached playlist catalog (`?group_id=150333`) with `content_items` & `preview_url` |
| `GET` / `POST` | `/v1/signage/playlists/{playlist_id}/preview` | Fetch or upload cached slide preview image (`image/png` / `image/jpeg`). Offline players return `preview_url: null` → render **`NO SIGNAL`** |
| `PUT` | `/v1/signage/players/{player_id}/metadata` | Optional LLD overlay (`screen_code`, `floor`, `location`, `zone`, `hardware_label`, `nearest_camera_id`, `plan_x`, `plan_y`) |
| `POST` | `/v1/signage/players/{player_id}/trigger` | Guarded playback control: `{"action":"Once","playlist_id":278381,"operator":"dt-op"}` or `{"action":"Release"}` → returns `"status":"command_accepted"` |
| `POST` | `/v1/signage/players/{player_id}/ack-alert` | Local Digital Twin alert ack (`{"acked_by":"dt-op","note":"..."}`; stored in CDE only, not pushed to Navori) |

> **Recommended Signage UI Flow (Never call Navori directly):**
> - **All Screens map/table:** Render from MQ `signage/status` + initial `GET /v1/signage/players` (served from CDE cache — no polling needed).
> - **When user clicks a screen pin/row:** Call **`GET /v1/signage/players/{player_id}`**. Behind the scenes, CDE queries Navori SaaS live (`GetPlayersById` + today's `GetReportingDetails` in `Asia/Riyadh`, falling back to cache if Navori is unreachable) and returns the full modal payload in one response.

### 3.3 HikCentral Pro Access Control

| Method | Endpoint | Purpose / UI Binding |
| :---: | :--- | :--- |
| `GET` | `/v1/hikvision/doors/status` | Reconcile all school doors & active door alarms (`?school_id=MOE_BOYS_SCHOOL`) |
| `GET` | `/v1/hikvision/events` | Historical access/door events (`?school_id=&door_id=&limit=50`) |
| `POST` | `/v1/hikvision/doors/{door_id}/control` | Remote door control (`control_type`: `0`=remain open, `1`=close, `2`=open, `3`=remain closed) |

---

## 4. Minimal JavaScript Starter (`192.168.1.9`)

```javascript
const API_BASE = "http://192.168.1.9:8088";
const HEADERS  = { "X-API-Key": "cde-building-power-key-2026" };

// 1. Cold-start boot via REST
async function bootFromCde() {
  const [power, alarms, signage, doors] = await Promise.all([
    fetch(`${API_BASE}/v1/schools/power-status`, { headers: HEADERS }).then(r => r.json()),
    fetch(`${API_BASE}/v1/niagara/alarms?limit=50`, { headers: HEADERS }).then(r => r.json()),
    fetch(`${API_BASE}/v1/signage/players`, { headers: HEADERS }).then(r => r.json()),
    fetch(`${API_BASE}/v1/hikvision/doors/status`, { headers: HEADERS }).then(r => r.json()),
  ]);
  console.log({ power, alarms, signage, doors });
}

// 2. Live updates via Mosquitto WebSockets (using mqtt.js)
const client = mqtt.connect("ws://192.168.1.9:9002", {
  username: "dt-power-sub",
  password: "DtPowerSub!2026",
  keepalive: 45,
  reconnectPeriod: 3000,
});

client.on("connect", () => {
  client.subscribe([
    "schools/+/power/status",
    "schools/+/power/alarms",
    "schools/+/access/status",
    "signage/#",
  ], { qos: 1 });
});

client.on("message", (topic, buf) => {
  const payload = JSON.parse(buf.toString("utf-8"));
  if (topic.endsWith("/power/status"))  console.log("Power update:", payload.school_id, payload.panels);
  if (topic.endsWith("/power/alarms"))  console.log("Power alarm:",  payload.uuid, payload.lifecycle_status, payload.ack_state);
  if (topic === "signage/status")       console.log("Signage fleet:", payload.total_count, "online:", payload.online_count);
  if (topic.endsWith("/access/status")) console.log("Access doors:", payload.school_id, payload.doors);
});

// 3. On-click handler when user selects a signage player in the Digital Twin
async function onClickSignagePlayer(playerId) {
  const detail = await fetch(`${API_BASE}/v1/signage/players/${playerId}`, { headers: HEADERS }).then(r => r.json());
  console.log("Screen modal:", detail.screen_card, detail.playlist_loop, detail.live_alerts, detail.playback_today);
  return detail;
}

bootFromCde();
```

---

## 5. End-to-End `curl` Test Commands (`http://192.168.1.9:8088`)

*(On Windows PowerShell, pipe JSON with `'...' | curl.exe -s -X POST ... --data-binary "@-"` or use Git Bash.)*

### 5.1 Niagara Power & Fire Tests (`D15.1` – `D15.5`)

**1. Raise Combined `{RealTime}{Alarm}` on Boys School (`Offnormal`, FACP Power Loss):**
```bash
curl -s -X POST http://192.168.1.9:8088/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}{"timestamp":"2026-12-22 10:00:00.000+0300","uuid":"lan-dt-facp-001","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}'
```

**2. Read School Panel Cards & Open Alarm Sources (`D15.1.3`):**
```bash
curl -s http://192.168.1.9:8088/v1/schools/MOE_BOYS_SCHOOL/power-status -H "X-API-Key: cde-building-power-key-2026"
curl -s "http://192.168.1.9:8088/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL" -H "X-API-Key: cde-building-power-key-2026"
```

**3. Acknowledge Alarm (`[✓ Acknowledge]` / `[✓ Acknowledge all]`):**
```bash
curl -s -X POST http://192.168.1.9:8088/v1/niagara/alarms/lan-dt-facp-001/ack \
  -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"acked_by":"dt-operator","note":"Verified panel power"}'

curl -s -X POST http://192.168.1.9:8088/v1/niagara/alarms/ack-all \
  -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"school_id":"MOE_BOYS_SCHOOL","acked_by":"dt-operator"}'
```

**4. Clear Back to Normal (Same `uuid` → `CLEARED` + `duration_seconds`):**
```bash
curl -s -X POST http://192.168.1.9:8088/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-22 10:00:00.000+0300","uuid":"lan-dt-facp-001","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-22 10:03:30.000+0300","ack State":"Acked","ack Required":true,"ack Time":""}'
```

### 5.2 Navori Digital Signage Tests (`D16.1` – `D16.2`)

```bash
# Force live sync from saas.navori.com
curl -s -X POST "http://192.168.1.9:8088/v1/signage/sync?force_publish=true" -H "X-API-Key: cde-building-power-key-2026"

# All screens KPIs & playlists
curl -s http://192.168.1.9:8088/v1/signage/players -H "X-API-Key: cde-building-power-key-2026"
curl -s "http://192.168.1.9:8088/v1/signage/playlists?group_id=150333" -H "X-API-Key: cde-building-power-key-2026"

# Single-click Screen Detail (D16.2)
curl -s http://192.168.1.9:8088/v1/signage/players/135265 -H "X-API-Key: cde-building-power-key-2026"

# Guarded TriggerContent (Once & Release) + Local Ack
curl -s -X POST http://192.168.1.9:8088/v1/signage/players/135265/trigger \
  -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"action":"Once","playlist_id":278381,"operator":"dt-operator"}'

curl -s -X POST http://192.168.1.9:8088/v1/signage/players/135265/trigger \
  -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"action":"Release","operator":"dt-operator"}'

curl -s -X POST http://192.168.1.9:8088/v1/signage/players/135265/ack-alert \
  -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"acked_by":"dt-operator","note":"Checked DS01 screen"}'
```

### 5.3 HikCentral Pro Access Control Quick Check

```bash
# Push a Face Access Granted event (196893) & read door status
curl -s -X POST http://192.168.1.9:8088/v1/hikvision/events/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:10:00Z","ability":"event_acs","events":[{"eventId":"LAN-DT-HIK-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":196893,"status":0,"happenTime":"2026-12-22T10:10:00Z","data":{"cardNo":"18446744073609551872","personId":"4","personCode":"1234567","personType":"0","readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}'

curl -s http://192.168.1.9:8088/v1/hikvision/doors/status -H "X-API-Key: cde-building-power-key-2026"
```
