# Digital Twin Access Control Integration Guide (CDE — HikCentral Pro / MoE Schools)

**Audience:** Digital Twin Engineering Team (3D Web / Unity / Unreal / Three.js / Vizzio Developers)  
**Source Platform:** Common Data Environment (CDE)  
**Covered Sites:** MoE Boys School (`MOE_BOYS_SCHOOL`) & MoE Girls School (`MOE_GIRLS_SCHOOL`)  
**Protocols:** MQTT over Secure WebSockets (`WSS`) + HTTPS REST (`JSON`)  
**Reference Simulator:** [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) *(unified Power + HikCentral Door Access live viewer — auto-connects to Production Cloudflare on open)*  
**Companion Power Monitoring Guide:** [`digital-twin-power-integration-guide.md`](digital-twin-power-integration-guide.md)  

---

## 1. Dual-Mode Integration Pattern

Use the exact same **Two-Tier Dual-Mode Pattern** as Power Monitoring (sharing the same API Key and read-only MQ subscriber account):

| Tier | Protocol | Endpoint / Topic | Purpose |
| :--- | :--- | :--- | :--- |
| **Tier 1 — Real-Time Push** | **MQTT over WSS** (`QoS 1`) | `schools/+/access/status` *(retained)*<br>`schools/+/access/+/events` | Instant live updates for door swipes, door open/close state, forced entry, and tailgating alarms. |
| **Tier 2 — REST Snapshot & History** | **HTTPS REST** | `GET /v1/hikvision/doors/status`<br>`GET /v1/hikvision/events` | Initial 3D scene hydration on boot, periodic **30–60s reconciliation**, historical access logs, Gold KPIs, and on-demand event snapshots. |

![HikCentral Access Control — CDE Brick & Digital Twin Pipeline](HikCentral%20Access%20Control%20Digital%20Twin%20Pipeline.png)

---

## 2. Tier 1 — Real-Time Push (MQTT over WSS)

### 2.1 Connection Details

| Parameter | Production (Public TLS / Cloudflare) | Local / On-Premise LAN |
| :--- | :--- | :--- |
| **Broker URL** | `wss://isems-office-cde-mq.somesolutions.xyz:443` | `ws://<CDE_HOST>:9002` |
| **Transport** | MQTT 3.1.1 / 5.0 over WebSockets (path `/`) | MQTT 3.1.1 / 5.0 over WebSockets (path `/`) |
| **Username / Password** | `dt-power-sub` / `DtPowerSub!2026` *(read-only ACL)* | `dt-power-sub` / `DtPowerSub!2026` |
| **Keepalive** | `45 seconds` | `45 seconds` |
| **Topics to Subscribe** | `schools/+/access/status` *(retained)* & `schools/+/access/+/events` | Same (`schools/+/access/#`) |

### 2.2 Retained School Door Snapshot (`schools/{school_id}/access/status`)

```json
{
  "school_id": "MOE_BOYS_SCHOOL",
  "overall_status": "CRITICAL",
  "door_count": 1,
  "active_alarm_count": 1,
  "updated_at": "2026-12-16T06:56:50Z",
  "doors": [
    {
      "door_id": "HIK-DOOR-7",
      "door_name": "Door 01",
      "door_state": "FORCED_OPEN",
      "last_event_id": "HIK-FORCE-ALARM-0001",
      "last_event_type": 198657,
      "last_event_name": "Force Accessing (Door Forced Open)",
      "event_category": "DOOR_ALARM",
      "severity": "CRITICAL",
      "last_reader_name": "Cardreader 01",
      "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:HIK-DOOR-7",
      "last_event_time": "2026-12-16T06:10:00Z"
    }
  ]
}
```

### 2.3 Per-Door Live Event (`schools/{school_id}/access/{door_id}/events`)

> **PII Safety:** Raw `cardNo` is masked (`****1872`) and Base64 face snapshots are never broadcast on MQ. Historical replays (`isHistory: 1`) are persisted in CDE Data Mart without triggering live MQ popups.

```json
{
  "specversion": "1.0",
  "id": "C6E8DDF8B1184373989E5367F9BCD13B",
  "source": "//hikcentral/schools/MOE_BOYS_SCHOOL",
  "type": "sg.cde.access.access_granted.v1",
  "subject": "HIK-DOOR-7",
  "time": "2026-12-16T06:08:11Z",
  "datacontenttype": "application/json",
  "data": {
    "school_id": "MOE_BOYS_SCHOOL",
    "door_id": "HIK-DOOR-7",
    "door_name": "Door 01",
    "reader_name": "Cardreader 01",
    "event_type": 196893,
    "event_name": "Access Granted by Face",
    "event_category": "ACCESS_GRANTED",
    "door_state": "OPEN",
    "severity": "INFO",
    "person_type": "0",
    "card_no_masked": "****1872",
    "has_picture": true,
    "brick_equipment_uri": "urn:brick:site:MOE_BOYS_SCHOOL:equip:HIK-DOOR-7",
    "simulated": false
  }
}
```

---

## 3. Tier 2 — REST API (Boot, Reconciliation, History & Photos)

* **Production Base URL:** `https://isems-office-cde.somesolutions.xyz`
* **Auth Header:** `X-API-Key: cde-building-power-key-2026`

| Method & Endpoint | Purpose |
| :--- | :--- |
| `GET /v1/hikvision/doors/status` | Latest door states for **all schools** (`MOE_BOYS_SCHOOL` + `MOE_GIRLS_SCHOOL`). |
| `GET /v1/hikvision/doors/status?school_id=MOE_BOYS_SCHOOL` | Latest door states for a single school (same JSON schema as Section 2.2). |
| `GET /v1/hikvision/events?school_id=MOE_BOYS_SCHOOL&limit=50` | Historical swipes & door alarms (optional filters: `door_id`, `event_category`). |
| `GET /v1/datamart/hikvision/{school_id}/summary?granularity=HOURLY\|DAILY` | Gold Data Mart KPIs (`granted_count`, `denied_count`, `forced_open_count`, `tailgating_count`). |
| `GET /v1/hikvision/events/{event_id}/picture` | Authenticated on-demand snapshot download via HikCentral (`when has_picture == true`). |
| `GET /v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS/impact` | Cross-vertical KG impact showing which doors/readers depend on `Main_UPS`. |

---

## 4. Recommended 3D Door Visual State Mapping

| `door_state` | Triggering Event Codes | Suggested 3D UI Treatment |
| :--- | :--- | :--- |
| `CLOSED` | `199169` (Door Closed) | Green / normal secured door |
| `OPEN` | `196893` (Face), `198914` (Card), `110025` (QR), `80005` (Exit), `198913` (Door Open) | Cyan highlight + door open animation |
| `ACCESS_DENIED` | `197151` (Face Denied), `197635` (No Access Level) | Amber flash + access denied badge |
| `TAILGATING` | `80121` (Tailgating) | Amber/orange alert + camera focus |
| `FORCED_OPEN` | `198657` (Force Accessing) | Red pulsing alert + priority security modal |

---

## 5. End-to-End Verification with `power_digital_twin_simulator.html`

1. Open [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) in Chrome/Edge — it defaults directly to **Production Cloudflare (`HTTPS` + `WSS :443`)** and auto-connects on open (switching presets auto-connects in 1 click and persists across `F5`).
2. Confirm both **`REST: Synced`** and **`MQ: Connected (WSS/WS)`** turn green in the top-right header.
3. Under **HikCentral Access Control Doors** on either school card, click **Face Granted**, **Door Closed**, **Access Denied**, and **Force Open** (or push webhooks via `POST /v1/hikvision/events`).
4. Verify the door card updates immediately via **`Source: MQ Live Push (Access)`** and logs `[MQ-ACS]` entries in the Live Telemetry Stream, and press **`F5`** to confirm state restores via **REST Boot** + **MQ Retained**.
