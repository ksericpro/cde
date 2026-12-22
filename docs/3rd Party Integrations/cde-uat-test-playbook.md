# CDE End-to-End UAT Test Playbook (Niagara Power, Hikvision Access & Navori Signage)

Step-by-step **Windows PowerShell (`curl.exe`)** verification playbook for testing all three MoE CDE verticals end-to-end against a deployed CDE server (tested & passed on LAN Windows Server `192.168.1.9:8088` and Production Cloudflare `https://isems-office-cde.somesolutions.xyz`).

---

## 0. Pre-Test Setup (Digital Twin Simulators & Target URL)

### Open the Live Browser Simulators
1. **Niagara Power + Hikvision Access:** Open [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) in Chrome/Edge.
2. **Navori Digital Signage Map:** Open [`signage_digital_twin_simulator.html`](signage_digital_twin_simulator.html) in Chrome/Edge.
3. **Connect:**
   - **On the CDE Windows server (`192.168.1.9`) itself:** Click **`Local Docker`** / **`Local Kong (:8088)`**.
   - **From another PC on the LAN:** Set API Base URL = `http://192.168.1.9:8088`, MQ URL = `ws://192.168.1.9:9002`, `X-API-Key` = `cde-building-power-key-2026`, then click **Reconnect**.
   - **Against Production Cloudflare:** Select the **Production (Cloudflare)** preset.
4. Confirm both **`REST: Synced`** and **`MQ: Connected`** badges are green before starting.

*(Note: All commands below target `http://192.168.1.9:8088`. To run against Cloudflare Production, replace `http://192.168.1.9:8088` with `https://isems-office-cde.somesolutions.xyz`.)*

---

## Suite A — Niagara Power & Fire Monitoring (`D15.1` – `D15.5`)

### Test 1 — Boys School Healthy Baseline (`NORMAL` / `MAINS`)
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
**Expected:** HTTP `200`, `"overall_status": "NORMAL"`, `"power_mode": "MAINS"`. Boys School card turns **green** via MQ `schools/MOE_BOYS_SCHOOL/power/status`.

---

### Test 2 — Boys School Combined `{RealTime}{Alarm}` Raised (`Offnormal`, FACP Power Loss)
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}{"timestamp":"2026-12-22 10:00:00.000+0300","uuid":"lan-test-facp-001","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
**Expected:** HTTP `200`, `"overall_status": "CRITICAL"`, alarm `uuid: "lan-test-facp-001"` created with `lifecycle_status: "ACTIVE"`, `panel_group: "fire_alarm_panel"`, `alert_category: "FACP_POWER_LOSS"`. Simulator flashes red and shows **1 ACTIVE** under **Niagara Open Alarm Sources (`D15.1.3`)**.

---

### Test 3 — Read School Panels (`D15.1.2`) & Grouped Open Alarm Sources (`D15.1.3`)
```powershell
curl.exe -s http://192.168.1.9:8088/v1/schools/MOE_BOYS_SCHOOL/power-status -H "X-API-Key: cde-building-power-key-2026"
curl.exe -s "http://192.168.1.9:8088/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL" -H "X-API-Key: cde-building-power-key-2026"
```
**Expected:**
- `/power-status` returns `panels` (`mains`, `ups_output`, `fire_alarm_panel`), `data_room` (`PMS01`), and `recent_status_changes[]`.
- `/niagara/alarms` returns `open_sources_count >= 1`, `unacked_count >= 1`, and `open_sources[]` with `point_label: "Fire alarm panel power"`, `state: "Off normal"`, `ack_state: "To acknowledge"`.

---

### Test 4 — Acknowledge Alarm (`D15.1.3` / `D15.2.1` / `D15.3.1`)
```powershell
'{"acked_by":"dt-operator","note":"Verified panel power"}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/niagara/alarms/lan-test-facp-001/ack -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
**Expected:** HTTP `200`, `"status": "acknowledged"`, `alarm.ack_state: "Acked"`, `ack_time` populated, and live update published on MQ `schools/MOE_BOYS_SCHOOL/power/alarms`. *(Bulk ack alternative: `POST /v1/niagara/alarms/ack-all` with `{"school_id":"MOE_BOYS_SCHOOL","acked_by":"dt-operator"}`.)*

---

### Test 5 — Clear Back to Normal (Same `uuid` Correlation + `duration_seconds`)
```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-22 10:00:00.000+0300","uuid":"lan-test-facp-001","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-22 10:03:30.000+0300","ack State":"Acked","ack Required":true,"ack Time":""}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
**Expected:** Same `uuid` transitions to `lifecycle_status: "CLEARED"`, `duration_seconds: 210.0`, preserving both `raised_message` and `cleared_message`. Boys School returns to **green (`NORMAL` / `MAINS`)**.

---

## Suite B — HikCentral Pro (Hikvision) Access Control

> **Note:** Each Hikvision test event requires a unique `eventId`. If re-running Tests 6–8, increment `001` → `002` (otherwise CDE returns `"status": "duplicate"` by design).

### Test 6 — Boys School Face Access Granted (`196893` → `OPEN`, PII Card Masked)
```powershell
'{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:10:00Z","ability":"event_acs","events":[{"eventId":"LAN-HIK-GRANT-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":196893,"status":0,"happenTime":"2026-12-22T10:10:00Z","data":{"cardNo":"18446744073609551872","personId":"4","personCode":"1234567","personType":"0","readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
**Expected:** HTTP `200`, `door_state: "OPEN"`, `card_no_masked: "****1872"` (raw card number never exposed), published to MQ `schools/MOE_BOYS_SCHOOL/access/status` & `.../events`.

---

### Test 7 — Boys School Force Open Alarm (`198657` → `FORCED_OPEN` / `CRITICAL`)
```powershell
'{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:11:00Z","ability":"event_acs","events":[{"eventId":"LAN-HIK-FORCE-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":198657,"status":0,"happenTime":"2026-12-22T10:11:00Z","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
**Expected:** HTTP `200`, `door_state: "FORCED_OPEN"`, `severity: "CRITICAL"`. Boys School Access panel flashes **red (`CRITICAL`)** in the simulator.

---

### Test 8 — Boys School Door Closed Recovery (`199169`) & REST Read-Back
```powershell
'{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:12:00Z","ability":"event_acs","events":[{"eventId":"LAN-HIK-CLOSE-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":199169,"status":0,"happenTime":"2026-12-22T10:12:00Z","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"

curl.exe -s http://192.168.1.9:8088/v1/hikvision/doors/status -H "X-API-Key: cde-building-power-key-2026"
```
**Expected:** `Door 01` returns to **green (`CLOSED` / `NORMAL`)** and `/v1/hikvision/doors/status` reflects `door_state: "CLOSED"`.

---

## Suite C — Navori QL Digital Signage (`D16.1` – `D16.2`)

### Test 9 — Force Live Sync from `saas.navori.com`
```powershell
curl.exe -s -X POST "http://192.168.1.9:8088/v1/signage/sync?force_publish=true" -H "X-API-Key: cde-building-power-key-2026"
```
**Expected:** HTTP `200`, `"status": "synced"`, `total_players: 1`, `mapped_players: 1`, `playlists_count: 14`, and live MQ pushes on `signage/status` and `signage/playlists` visible in `signage_digital_twin_simulator.html`.

---

### Test 10 — Read All-Screens Fleet KPIs (`D16.1.1`) & Playlist Catalog
```powershell
curl.exe -s http://192.168.1.9:8088/v1/signage/players -H "X-API-Key: cde-building-power-key-2026"
curl.exe -s "http://192.168.1.9:8088/v1/signage/playlists?group_id=150333" -H "X-API-Key: cde-building-power-key-2026"
```
**Expected:** `Player6` (`135265`) with GPS `24.7136, 46.6753` (parsed from Navori `Address`), `supports_trigger: true`, KPI counters (`total_count`, `online_count`, `offline_count`, `showing_alert_count`, `routine_content_count`), and 14 playlists from Group `150333`.

---

### Test 11 — Single-Click Screen Detail (`D16.2.1` – `D16.2.4`)
```powershell
curl.exe -s http://192.168.1.9:8088/v1/signage/players/135265 -H "X-API-Key: cde-building-power-key-2026"
```
**Expected:** HTTP `200`, `"source": "live_navori"`, `screen_card`, `playlist_loop` (14 playlists with `content_count: 1`), `live_alerts`, and live Riyadh `playback_today` (`GetReportingDetails`). Clicking the `Player6` pin on `signage_digital_twin_simulator.html` opens the same data in the modal.

---

### Test 12 — Guarded `TriggerContent` (`Once` & `Release`)
```powershell
'{"action":"Once","playlist_id":278381,"operator":"dt-operator"}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/signage/players/135265/trigger -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"

'{"action":"Release","operator":"dt-operator"}' | curl.exe -s -X POST http://192.168.1.9:8088/v1/signage/players/135265/trigger -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```
**Expected:** Both return HTTP `200`, `"status": "command_accepted"`, `"navori_response": {"Status": "SUCCESS"}`, and publish `TRIGGER_COMMAND_ACCEPTED` to MQ `signage/players/135265/events`.

---

## UAT Sign-Off Summary

| # | Vertical | Test Case | Endpoint / MQ Verified | Result |
| :---: | :--- | :--- | :--- | :---: |
| 1 | Niagara Power | Healthy 8-point baseline (`NORMAL` / `MAINS`) | `POST /v1/niagara/power-status` + `power/status` | **PASS** |
| 2 | Niagara Power | Combined `{RealTime}{Alarm}` raised (`Offnormal`) | `POST /v1/niagara/power-status` + `power/alarms` | **PASS** |
| 3 | Niagara Power | School panels (`D15.1.2`) & Open Alarm Sources (`D15.1.3`) | `GET /v1/schools/{id}/power-status`, `GET /v1/niagara/alarms` | **PASS** |
| 4 | Niagara Power | Single alarm acknowledge (`Acked` + `ack_time`) | `POST /v1/niagara/alarms/{uuid}/ack` + `power/alarms` | **PASS** |
| 5 | Niagara Power | Combined `{RealTime}{Alarm}` cleared (`duration_seconds`) | `POST /v1/niagara/power-status` (same `uuid`) | **PASS** |
| 6 | Hikvision Access | Face Access Granted (`196893`, PII card masked) | `POST /v1/hikvision/events/MOE_BOYS_SCHOOL` + `access/#` | **PASS** |
| 7 | Hikvision Access | Force Open Alarm (`198657`, `CRITICAL`) | `POST /v1/hikvision/events/MOE_BOYS_SCHOOL` + `access/#` | **PASS** |
| 8 | Hikvision Access | Door Closed recovery (`199169`) & REST read-back | `GET /v1/hikvision/doors/status` | **PASS** |
| 9 | Navori Signage | Live sync from `saas.navori.com` + MQ retained push | `POST /v1/signage/sync?force_publish=true` + `signage/#` | **PASS** |
| 10 | Navori Signage | All-screens KPIs (`D16.1.1`) & 14 playlists | `GET /v1/signage/players`, `GET /v1/signage/playlists` | **PASS** |
| 11 | Navori Signage | Single-click detail (`D16.2`) + live Riyadh playback | `GET /v1/signage/players/135265` | **PASS** |
| 12 | Navori Signage | Guarded live `TriggerContent` (`Once` & `Release`) | `POST /v1/signage/players/135265/trigger` → `SUCCESS` | **PASS** |
