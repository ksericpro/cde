# MoE Power & Fire Monitoring — Niagara Push Integration Guide

Simple integration guide for the **Niagara (iot2)** team to push **Real-Time Status** and **Alarm** payloads to CDE.

---

## 1. Endpoint & Authentication

Use **one single endpoint** for both **Boys School** and **Girls School** (and for both Real-Time status and Combined `{RealTime}{Alarm}` pushes):

| Setting                | Value                                                                |
| :--------------------- | :------------------------------------------------------------------- |
| **Method**             | `POST` _(Note: `GET` in a browser will return `404`)_                |
| **URL (Both Schools)** | `https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status` |
| **Header 1**           | `Content-Type: application/json`                                     |
| **Header 2**           | `X-API-Key: cde-building-power-key-2026`                             |

---

## 2. Monitored Points & Expected Values

School top-level keys: **`Boys_School`** or **`Girls_School`** (inside `"System Status"`):

| Point Name                      | Normal Value        | Fault / Alarm Value |
| :------------------------------ | :------------------ | :------------------ |
| `Main_SCECO_Input_L1`           | `"Phase Available"` | `"Phase Loss"`      |
| `Main_SCECO_Input_L2`           | `"Phase Available"` | `"Phase Loss"`      |
| `Main_SCECO_Input_L3`           | `"Phase Available"` | `"Phase Loss"`      |
| `UPS_Output_L1`                 | `"Phase Available"` | `"Phase Loss"`      |
| `UPS_Output_L2`                 | `"Phase Available"` | `"Phase Loss"`      |
| `UPS_Output_L3`                 | `"Phase Available"` | `"Phase Loss"`      |
| `Fire_Alarm_Status`             | `"Normal"`          | `"In Fire"`         |
| `Fire_Alarm_Panel_Power_Status` | `"Power Available"` | `"Power Loss"`      |

_(Any additional points under `"System Status"` are automatically accepted too.)_

---

## 3. Example `curl` Commands

### 3.1 Real-Time Status Only — Boys School (Healthy)

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

### 3.2 Real-Time Status Only — Girls School (Healthy)

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
```

**Windows PowerShell:**

```powershell
'{"Girls_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

### 3.3 Combined `{RealTime}{Alarm}` — Alarm Raised (`Offnormal`)

Send the Real-Time JSON and Alarm JSON concatenated directly in one POST body. Keep the **`uuid`** consistent so CDE correlates the alarm when it clears.

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}'
```

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!","alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked","ack Required":true,"ack Time":""}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

### 3.4 Combined `{RealTime}{Alarm}` — Alarm Cleared (`Normal`, Same `uuid`)

When the condition returns to normal, send `"source State": "Normal"`, `"normal Time"`, and the **same `"uuid"`**:

**Linux / macOS / Git Bash:**

```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:12:02.320+0300","ack State":"Unacked","ack Required":true,"ack Time":""}'
```

**Windows PowerShell:**

```powershell
'{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available","Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available","UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available","Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890","source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal","alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:12:02.320+0300","ack State":"Unacked","ack Required":true,"ack Time":""}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

## 4. Expected Response & Troubleshooting

A successful push returns **`HTTP 200`** with `"status": "accepted"`:

```json
{
  "status": "accepted",
  "received_at": "2026-12-22T01:50:21Z",
  "schools": [
    {
      "school_id": "MOE_BOYS_SCHOOL",
      "points_received": 8,
      "overall_status": "NORMAL",
      "power_mode": "MAINS",
      "fire_alarm_active": false
    }
  ],
  "alarms": [
    {
      "uuid": "c43e8914-07b4-4f3b-962c-c12680402890",
      "source_name": "Fire_Alarm_Panel_Power_Status",
      "lifecycle_status": "CLEARED",
      "duration_seconds": 417.67
    }
  ]
}
```

| HTTP Code | Cause                              | Fix                                                               |
| :-------: | :--------------------------------- | :---------------------------------------------------------------- |
| **`200`** | Accepted                           | Success                                                           |
| **`401`** | Missing or invalid API key         | Send header `X-API-Key: cde-building-power-key-2026`              |
| **`404`** | Wrong URL or used `GET`            | Use `POST` to `/v1/niagara/power-status`                          |
| **`422`** | Invalid JSON or missing school key | Check JSON syntax and include `"Boys_School"` or `"Girls_School"` |
