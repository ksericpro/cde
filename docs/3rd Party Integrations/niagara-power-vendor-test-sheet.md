# MoE Power Monitoring (Niagara) — Vendor API Quick-Test Sheet

Ready-to-run `curl` test commands for the **Niagara Power Monitoring** vendor to verify connectivity, payload ingestion, fault alerts, and custom fields against the **CDE Production API**.

> **Important:** The `/v1/niagara/power-status` endpoints accept **`POST` only** with `Content-Type: application/json` and `X-API-Key`. Opening the URL in a web browser sends a `GET` request and will return `404 no Route matched`.

---

## 1. Connection & Authentication

| Item                               | Value                                                                                      |
| :--------------------------------- | :----------------------------------------------------------------------------------------- |
| **Base URL**                       | `https://isems-office-cde.somesolutions.xyz`                                               |
| **Push Endpoint (Both Schools)**   | `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status`                  |
| **Push Endpoint (Boys School)**    | `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL`  |
| **Push Endpoint (Girls School)**   | `POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL` |
| **Read-Back Verification (`GET`)** | `GET https://isems-office-cde.somesolutions.xyz/v1/schools/power-status`                   |
| **Required Headers**               | `Content-Type: application/json`<br>`X-API-Key: cde-building-power-key-2026`               |
| **Optional Test Header**           | `X-Simulated: true` _(use during UAT testing to separate test data from production KPIs)_  |

---

## 2. Boys School (`MOE_BOYS_SCHOOL`) — Test Commands

### 2.1 Healthy (`NORMAL` / `MAINS`)

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

### 2.2 Fault — SCECO L1 Failure (`WARNING` / `ON_UPS_BATTERY`)

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

### 2.3 Fault — SCECO L1 Failure + Fire Alarm (`CRITICAL`)

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Alarm","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Alarm","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

---

## 3. Girls School (`MOE_GIRLS_SCHOOL`) — Test Commands

### 3.1 Healthy (`NORMAL` / `MAINS`)

**Windows PowerShell:**

```powershell
'{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

### 3.2 Fault — SCECO L1 Failure (`WARNING` / `ON_UPS_BATTERY`)

**Windows PowerShell:**

```powershell
'{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_GIRLS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Failure","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

---

## 4. Push Both Schools in a Single Call

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}},"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}},"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

---

## 5. Sending Additional / Custom Fields (Dynamic Ingestion)

Any extra points added under `"System Status"` (e.g., `Generator_Status`, `MDB_Breaker_Status`, `Smoke_Detector_L2`) are automatically accepted, stored, and forwarded to the Digital Twin (never ignored). Core 8 field names are also matched case-insensitively.

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available","Generator_Status":"Standby","MDB_Breaker_Status":"Normal"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available","Generator_Status":"Standby","MDB_Breaker_Status":"Normal"}}}'
```

---

## 6. Read-Back Verification (`GET`)

Verify the latest state recorded by CDE right after pushing:

```bash
# Both schools
curl -s https://isems-office-cde.somesolutions.xyz/v1/schools/power-status \
  -H "X-API-Key: cde-building-power-key-2026"

# Boys School only
curl -s https://isems-office-cde.somesolutions.xyz/v1/schools/MOE_BOYS_SCHOOL/power-status \
  -H "X-API-Key: cde-building-power-key-2026"

# Girls School only
curl -s https://isems-office-cde.somesolutions.xyz/v1/schools/MOE_GIRLS_SCHOOL/power-status \
  -H "X-API-Key: cde-building-power-key-2026"
```

_(On Windows PowerShell, use `curl.exe` instead of `curl`.)_

---

## 7. Expected Response & Quick Troubleshooting

**Successful `POST` (`HTTP 200`):**

```json
{
  "status": "accepted",
  "received_at": "2026-12-21T13:55:00Z",
  "is_simulated": false,
  "schools": [
    {
      "school_id": "MOE_GIRLS_SCHOOL",
      "school_name": "Girls School",
      "points_received": 8,
      "state_changes_detected": 1,
      "changed_points": ["Main_SCECO_Input_L1"],
      "overall_status": "WARNING",
      "power_mode": "ON_UPS_BATTERY",
      "fire_alarm_active": false
    }
  ]
}
```

|        HTTP Code        | Cause                                                        | Fix                                                                                             |
| :---------------------: | :----------------------------------------------------------- | :---------------------------------------------------------------------------------------------- |
|        **`404`**        | Used `GET` (e.g., opened URL in Chrome) or wrong path        | Use HTTP **`POST`** to `/v1/niagara/power-status` (or `/MOE_BOYS_SCHOOL` / `/MOE_GIRLS_SCHOOL`) |
|        **`401`**        | Missing or wrong `X-API-Key`                                 | Include header `X-API-Key: cde-building-power-key-2026`                                         |
|        **`422`**        | Malformed JSON or missing `Boys_School` / `Girls_School` key | Include `Content-Type: application/json` and valid JSON body                                    |
| **`OFFLINE` after 60s** | Expected watchdog behavior when pushes stop                  | Normal 10s Niagara heartbeat keeps the school online automatically                              |

# links

https://app.notion.com/p/MoM-Niagara-power-and-fire-integration-with-iot2-21-Dec-2026-43d0fd5260e88093a87ad74406bb5cec
