# Digital Twin — CDE Integration Quick Guide

Simple developer guide for the **3rd-Party Digital Twin** team to connect to the **Common Data Environment (CDE)** for **Niagara Power & Fire (`D15.1`–`D15.5`)**, **Navori Digital Signage (`D16.1`–`D16.2`)**, and **HikCentral Pro Access Control**.

> **Working Reference Examples Included:**
> - **Power, Access & Signage All-in-One:** Open [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) in Chrome/Edge.
> - **Dedicated Signage Live Map & Click-to-Inspect Twin:** Open [`signage_digital_twin_simulator.html`](signage_digital_twin_simulator.html) in Chrome/Edge — plots all GPS-pinned Navori players on a dark interactive map, lists unpinned screens, renders authenticated MinIO slide previews (`NO SIGNAL` when offline), and opens the full `D16.2` screen modal (`GET /v1/signage/players/{id}`) on click.

---

## 1. Connection & Authentication (2-Tier Pattern)

CDE uses a **2-tier real-time pattern**:
1. **Boot & Reconcile (REST HTTPS):** Load initial state on page load (and re-sync on reconnect or every 30s).
2. **Live Updates (MQTT over WebSockets):** Receive instant (`< 100 ms`) COV state pushes, alarms, and signage updates without polling.

| Channel | URL | Credentials / Headers | Notes |
| :--- | :--- | :--- | :--- |
| **REST API (Kong HTTPS)** | `https://isems-office-cde.somesolutions.xyz` | Header: `X-API-Key: cde-building-power-key-2026` | CORS enabled (`GET, POST, PUT, OPTIONS`) |
| **Live Push (Mosquitto WSS)** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | Username: `dt-power-sub`<br>Password: `DtPowerSub!2026` | Read-only subscriber · **Set `keepalive: 45`** (prevents Cloudflare 100s idle timeout) · `QoS 1` |

---

## 2. Live WebSocket Topics (`mqtt.js` over WSS)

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

## 3. REST Endpoints by Vertical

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
> - **When user clicks a screen pin/row:** Call **`GET /v1/signage/players/{player_id}`**. Behind the scenes, CDE queries Navori SaaS live (`GetPlayersById` + today's `GetReportingDetails` in `Asia/Riyadh`, falling back to cache if Navori is unreachable) and returns the full modal payload (`screen_card`, `playlist_loop`, `live_alerts`, `today_alert_messages`, `playback_today`) in one response.

### 3.3 HikCentral Pro Access Control

| Method | Endpoint | Purpose / UI Binding |
| :---: | :--- | :--- |
| `GET` | `/v1/hikvision/doors/status` | Reconcile all school doors & active door alarms (`?school_id=MOE_BOYS_SCHOOL`) |
| `GET` | `/v1/hikvision/events` | Historical access/door events (`?school_id=&door_id=&limit=50`) |
| `POST` | `/v1/hikvision/doors/{door_id}/control` | Remote door control (`control_type`: `0`=remain open, `1`=close, `2`=open, `3`=remain closed) |

---

## 4. Minimal JavaScript Starter (Same Pattern as `power_digital_twin_simulator.html`)

```javascript
const API_BASE = "https://isems-office-cde.somesolutions.xyz";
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

// 2. Live updates via Mosquitto WSS (using mqtt.js)
const client = mqtt.connect("wss://isems-office-cde-mq.somesolutions.xyz:443", {
  username: "dt-power-sub",
  password: "DtPowerSub!2026",
  keepalive: 45,          // Required for Cloudflare Tunnel WebSockets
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

## 5. How to Use the Reference Simulator (`power_digital_twin_simulator.html`)

1. Open [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) in Chrome or Edge.
2. It defaults to the **Production Cloudflare** preset and connects automatically to both REST (`HTTPS`) and Mosquitto (`WSS :443`).
3. Use it to verify live events and inspect working UI bindings:
   - **Power & Fire cards:** Live schematic, 8+ point tiles, **`Niagara Open Alarm Sources (D15.1.3)`**, **`Ack`** & **`✓ Acknowledge All`** buttons, and **`Combined Alarm`** / **`Clear Alarm`** simulators.
   - **Navori Digital Signage card:** **`D16.1.1`** KPI pills (`SCREENS`, `ONLINE`, `ALERT`, `ROUTINE`), slide preview thumbnails (`NO SIGNAL` when offline), **`Inspect`** single-click modal (`D16.2.1`–`D16.2.4`), **`Once` / `Release`**, and **`Ack Local`**.
   - **HikCentral Access Control:** Door state cards and access event simulators (`Face Granted`, `Access Denied`, `Force Open`, `Door Closed`).
   - **Live Event Stream:** Bottom console showing raw REST and MQ payloads in real time.

---

## 6. End-to-End `curl` Test Commands (Niagara & Navori)

Run these commands while your Digital Twin (or [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html)) is connected over WSS to verify live state changes, alarms, acknowledgements, and signage control.

*(On Windows PowerShell, replace `curl` with `curl.exe` or pipe JSON via `--data-binary "@-"`.)*

### 6.1 Niagara Power & Fire Tests (`D15.1` – `D15.5`)

**1. Raise Combined `{RealTime}{Alarm}` on Boys School (`Offnormal`, FACP Power Loss):**
```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}{"timestamp":"2026-12-22 10:00:00.000+0300","uuid":"dt-test-facp-001","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}'
```

**2. Read School Panel Cards (`panels` + `recent_status_changes`) & Open Alarm Sources (`D15.1.3`):**
```bash
# Panel cards & status changes timeline
curl -s https://isems-office-cde.somesolutions.xyz/v1/schools/MOE_BOYS_SCHOOL/power-status \
  -H "X-API-Key: cde-building-power-key-2026"

# Grouped Open Alarm Sources (optional filter: &panel_group=mains|ups_output|fire_alarm_panel)
curl -s "https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL" \
  -H "X-API-Key: cde-building-power-key-2026"
```

**3. Acknowledge Alarm (`[✓ Acknowledge]` / `[✓ Acknowledge all]`):**
```bash
# Single alarm ack
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms/dt-test-facp-001/ack \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"acked_by":"dt-operator","note":"Verified panel power"}'

# Bulk ack all unacked alarms for Boys School
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms/ack-all \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"school_id":"MOE_BOYS_SCHOOL","acked_by":"dt-operator"}'
```

**4. Clear Back to Normal (Same `uuid` → `CLEARED` + `duration_seconds`):**
```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-22 10:00:00.000+0300","uuid":"dt-test-facp-001","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-22 10:03:30.000+0300","ack State":"Acked","ack Required":true,"ack Time":""}'
```

---

### 6.2 Navori Digital Signage Tests (`D16.1` – `D16.2`)

**1. Force Live Sync from Navori SaaS & Read All-Screens Fleet KPIs (`D16.1.1`):**
```bash
# Pull fresh players & playlists from saas.navori.com -> publish to MQ signage/status & signage/playlists
curl -s -X POST "https://isems-office-cde.somesolutions.xyz/v1/signage/sync?force_publish=true" \
  -H "X-API-Key: cde-building-power-key-2026"

# All screens inventory + KPIs (total, online, offline, showing_alert, routine_content, mapped/no-pin)
curl -s https://isems-office-cde.somesolutions.xyz/v1/signage/players \
  -H "X-API-Key: cde-building-power-key-2026"

# Playlist catalog (Group 150333)
curl -s "https://isems-office-cde.somesolutions.xyz/v1/signage/playlists?group_id=150333" \
  -H "X-API-Key: cde-building-power-key-2026"
```

**2. Single-Click Screen Detail (`D16.2.1`–`D16.2.4`) & Cached Slide Preview:**
```bash
# One-call modal payload (screen_card + playlist_loop + live_alerts + Riyadh playback_today)
curl -s https://isems-office-cde.somesolutions.xyz/v1/signage/players/135265 \
  -H "X-API-Key: cde-building-power-key-2026"

# Download cached slide preview image for playlist 278381
curl -s -o welcome-preview.jpg https://isems-office-cde.somesolutions.xyz/v1/signage/playlists/278381/preview \
  -H "X-API-Key: cde-building-power-key-2026"
```

**3. Guarded `TriggerContent` (`Once` / `Release`) & Local Alert Ack:**
```bash
# Play test playlist 278381 once on Player6 (add -H "X-Simulated: true" for dry-run UAT)
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/signage/players/135265/trigger \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"action":"Once","playlist_id":278381,"operator":"dt-operator"}'

# Release active trigger
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/signage/players/135265/trigger \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"action":"Release","operator":"dt-operator"}'

# Local Digital Twin alert acknowledgement (stored in CDE only)
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/signage/players/135265/ack-alert \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"acked_by":"dt-operator","note":"Checked DS01 screen"}'
```

---

### 6.3 HikCentral Pro Access Control Quick Check
```bash
curl -s https://isems-office-cde.somesolutions.xyz/v1/hikvision/doors/status \
  -H "X-API-Key: cde-building-power-key-2026"
```
