# Niagara Power & Fire Monitoring — Vendor Integration Specification (MoE Schools)

**Audience:** Niagara / BMS System Integrator (MoE Boys School & Girls School)  
**Target Platform:** Common Data Environment (CDE) — Building Vertical API  
**Protocol:** HTTPS REST (`POST`, UTF-8 JSON)  
**Push Cadence:** Every 10 seconds per school  

---

## 1. Overview

This specification defines how the Niagara station(s) for **Boys School** and **Girls School** push real-time electrical power and fire alarm panel status to the **Common Data Environment (CDE)**.

* **Vendor-Native JSON:** Send your existing `"Boys_School"` / `"Girls_School"` `"System Status"` payload directly — no CloudEvents wrapping, HMAC signing, or Brick ontology mapping is required on the Niagara side.
* **Change-of-Value (COV) & Heartbeat Handling:** CDE automatically uses your 10-second pushes as a liveness heartbeat and records state changes when any phase or fire status transitions.

---

## 2. Endpoint & Authentication

| Parameter | Value |
| :--- | :--- |
| **HTTP Method** | `POST` |
| **Production URL (HTTPS)** | `https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status` |
| **LAN / On-Premise URL** | `http://<CDE_GATEWAY_HOST>:8088/v1/niagara/power-status` *(Prod LAN: `http://10.65.51.252:8088/v1/niagara/power-status`)* |
| **Optional Per-School URLs** | `POST /v1/niagara/power-status/MOE_BOYS_SCHOOL`<br>`POST /v1/niagara/power-status/MOE_GIRLS_SCHOOL` |
| **Content-Type Header** | `application/json` |
| **Authentication Header** | `X-API-Key: cde-building-power-key-2026` *(dedicated key can be rotated before production cutover)* |
| **Rate Limit** | Up to `600 requests/minute` (recommended cadence: `1 req / 10s` per school) |
| **Recommended HTTP Timeout** | `5 seconds` (typical CDE response time is `< 50 ms`) |

> **Authentication Fallback:** If your Niagara HTTP client only supports HTTP Basic Authentication instead of custom headers (`X-API-Key`), notify the CDE team so Basic Auth can be enabled on the gateway route.
>
> **UAT / Drill Mode:** During pre-production testing or fire/power drills, include the optional header `X-Simulated: true` so test payloads are isolated from live operational alarms and KPIs.

---

## 3. Request Payload Specification

A single endpoint (`POST /v1/niagara/power-status`) accepts payloads from **either** school (or both in a single JSON object).

### 3.1 Boys School Payload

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

### 3.2 Girls School Payload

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

### 3.3 Monitored Point Contract

| JSON Field Name | Equipment | Healthy String Value(s) | Fault / Abnormal Behavior |
| :--- | :--- | :--- | :--- |
| `Main_SCECO_Input_L1` | Main SCECO Utility Incomer (Phase 1) | `"Phase Available"` | Any non-healthy string (e.g., `"Phase Failure"`, `"Phase Loss"`, `"No Phase"`) raises `POWER_LOSS` (`HIGH`). |
| `Main_SCECO_Input_L2` | Main SCECO Utility Incomer (Phase 2) | `"Phase Available"` | Same as above. |
| `Main_SCECO_Input_L3` | Main SCECO Utility Incomer (Phase 3) | `"Phase Available"` | Same as above. |
| `UPS_Output_L1` | Main UPS Output (Phase 1) | `"Phase Available"` | Any non-healthy string raises `POWER_LOSS` (`CRITICAL`). |
| `UPS_Output_L2` | Main UPS Output (Phase 2) | `"Phase Available"` | Same as above. |
| `UPS_Output_L3` | Main UPS Output (Phase 3) | `"Phase Available"` | Same as above. |
| `Fire_Alarm_Status` | Fire Alarm Control Panel | `"Normal"` | Any non-healthy string (e.g., `"Alarm"`, `"Fire"`, `"Active"`) raises `FIRE_ALARM` (`CRITICAL`). |
| `Fire_Alarm_Panel_Power_Status` | Fire Alarm Control Panel Power | `"Power Available"` | Any non-healthy string (e.g., `"Power Fail"`, `"No Power"`) raises `POWER_LOSS` (`HIGH`). |

> **Fail-Safe & Extensible Field Handling:**
> * `null`, `""`, `"Unknown"`, `"Offline"`, or `"Comm Fail"` is treated as `UNKNOWN` (`SENSOR_OFFLINE`).
> * All raw strings sent by Niagara are preserved verbatim alongside the normalized status.
> * **Flexible core field matching:** The 8 core point names above are matched case-insensitively and tolerate spaces or hyphens (e.g., `main_sceco_input_l1`, `Main SCECO Input L1`).
> * **Dynamic extra fields supported:** Any additional custom fields included under `"System Status"` (e.g., `Generator_Status`, `MDB_Breaker_Status`, `Smoke_Detector_L2`) are **automatically ingested** — never silently dropped — persisted to Bronze/Silver/Gold Data Mart with sensor ID `MOE-{BOYS|GIRLS}-EXT-<SLUG>`, returned in `/v1/schools/power-status`, and published live to Mosquitto MQ (`schools/{school_id}/power/{sensor_id}/events` & retained `.../status`). Field names containing `fire`, `smoke`, or `facp` are automatically classified as `niagara_fire` (`CRITICAL` on alarm); other custom points default to `niagara_power` (`HIGH` on fault).

---

## 4. HTTP Responses & Error Codes

### 4.1 Success — `200 OK`

**On first snapshot or when a point changes state:**

```json
{
  "status": "accepted",
  "received_at": "2026-12-16T02:06:05Z",
  "is_simulated": false,
  "schools": [
    {
      "school_id": "MOE_BOYS_SCHOOL",
      "school_name": "Boys School",
      "points_received": 8,
      "state_changes_detected": 1,
      "changed_points": ["Main_SCECO_Input_L1"],
      "overall_status": "WARNING",
      "power_mode": "ON_UPS_BATTERY",
      "fire_alarm_active": false,
      "mqtt_published_topics": [
        "schools/MOE_BOYS_SCHOOL/power/status",
        "schools/MOE_BOYS_SCHOOL/power/MOE-BOYS-SCECO-L1/events"
      ]
    }
  ]
}
```

**On steady-state 10-second heartbeat (nothing changed):**

```json
{
  "status": "accepted",
  "received_at": "2026-12-16T02:06:15Z",
  "is_simulated": false,
  "schools": [
    {
      "school_id": "MOE_BOYS_SCHOOL",
      "school_name": "Boys School",
      "points_received": 8,
      "state_changes_detected": 0,
      "changed_points": [],
      "overall_status": "NORMAL",
      "power_mode": "MAINS",
      "fire_alarm_active": false,
      "mqtt_published_topics": []
    }
  ]
}
```

### 4.2 Error Responses

| HTTP Status | Meaning | Action on Niagara Side |
| :--- | :--- | :--- |
| `401 Unauthorized` | Missing or invalid `X-API-Key` header | Verify API key with CDE team. |
| `422 Unprocessable Entity` | Malformed JSON or missing `Boys_School` / `Girls_School` key | Check payload structure matches Section 3. |
| `429 Too Many Requests` | Exceeded gateway rate limit | Ensure push interval is `>= 10s` and disable rapid retry loops. |
| `5xx` / Timeout | Transient network or server issue | Wait for the next 10-second cycle (do not buffer or replay stale snapshots). |

---

## 5. Heartbeat & Offline Detection Rules

* **Expected Interval:** Every **10 seconds** per school.
* **Offline Threshold:** If CDE does not receive a push from a school for **60 seconds** (6 consecutive missed intervals), CDE automatically flags the school as `OFFLINE` (`is_stale: true`) and notifies downstream operators and the Digital Twin.
* **Automatic Recovery:** As soon as Niagara resumes pushing, CDE clears the offline state automatically.
* **No Replay Backlog Needed:** Because each push contains the complete current 8-point state, Niagara does **not** need to queue old snapshots during network outages — simply resume sending the latest live state on reconnect.

---

## 6. Vendor Connectivity Self-Test

### Bash / Linux (`curl`)

```bash
curl -s -X POST "https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -H "X-Simulated: true" \
  -d '{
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
  }'
```

### Windows PowerShell (`curl.exe`)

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
'@ | curl.exe -s -X POST "https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status" -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" -H "X-Simulated: true" --data-binary "@-"
```

---

## 7. Confirmation Checklist (Please Return to CDE Team)

Please confirm the following items prior to UAT cutover:

| # | Item | Vendor Response |
| :--- | :--- | :--- |
| 1 | **Exact abnormal/fault strings** sent for each of the 8 fields (e.g., Phase Loss, UPS Failure, Fire Alarm Active, Panel Power Failure, Comm Fault). | *(To be confirmed)* |
| 2 | **Transport direction:** Confirm Niagara can initiate outbound HTTPS `POST` every 10s (vs. requiring CDE to poll Niagara). | *(To be confirmed)* |
| 3 | **Authentication method:** Confirm Niagara supports `X-API-Key` header over HTTPS (or specify Basic Auth if required). | *(To be confirmed)* |
| 4 | **Source topology:** Will both schools push from one Niagara Supervisor IP or two separate JACE stations? Please share egress IP(s) if IP allowlisting is needed. | *(To be confirmed)* |
| 5 | **UAT test window:** Preferred date/time to run live phase-loss and fire-alarm simulation tests with `X-Simulated: true`. | *(To be confirmed)* |
