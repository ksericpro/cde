# HikCentral Pro Access Control & Alarms — Vendor Integration Guide (MoE Schools)

**Audience:** HikCentral Professional (Hikvision) System Integrator / Administrator  
**Target Platform:** Common Data Environment (CDE) — Building Vertical API  
**Protocol:** HTTPS REST Webhook Push (`POST`, UTF-8 JSON — `OnEventNotify`) + OpenAPI V3.1.1  

---

## 1. Overview

This specification defines how **HikCentral Professional (HCP)** pushes real-time Access Control swipes and Door Alarms (Boys School & Girls School) into the **Common Data Environment (CDE)**.

* **Native HikCentral Payload:** Send standard HikCentral `OnEventNotify` (`ability: "event_acs"`) JSON directly — no custom transformation is required on the HikCentral side.
* **Immediate `200 OK` ACK:** CDE acknowledges every valid webhook immediately (`< 50 ms`), deduplicates retries by `events[].eventId`, and automatically handles cached historical replays (`"isHistory": 1`) without re-triggering live alarms.

---

## 2. HikCentral Pro Server Prerequisites

Before connecting to CDE, confirm the following on the HikCentral server:

1. **License:** **Third-Party Integration** license is active.
2. **OpenAPI Gateway:** Enabled under `System Configuration → Third-Party Integration → OpenAPI Gateway`.
3. **Integration Partner:** Create a partner entry linked to an authorized user (e.g., `admin`) and enable:
   * **Alarm and Event API**
   * **Access Control API**
   * **Logical Resources API** & **Physical Resources API**
4. **Share with CDE Team (for Subscription, Door Discovery & Optional Photo/Control APIs):**
   * HCP Server URL (`https://<HCP_HOST>:<HCP_PORT>`)
   * `AppKey`, `AppSecret`, and linked `userId`

---

## 3. CDE Webhook Endpoint & Authentication

| Parameter | Value |
| :--- | :--- |
| **HTTP Method** | `POST` |
| **Production URL (HTTPS)** | `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events` |
| **Optional Per-School URLs** *(if separate HCP servers)* | Boys School: `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL`<br>Girls School: `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_GIRLS_SCHOOL` |
| **LAN / On-Premise URL** | `http://10.65.51.252:8088/v1/hikvision/events` |
| **Content-Type Header** | `application/json` |
| **Gateway API Key Header** | `X-API-Key: cde-building-power-key-2026` *(dedicated key can be issued for production cutover)* |
| **Optional HCP Token Header** | `token: <SHARED_SECRET_SET_IN_SUBSCRIPTION>` |
| **UAT / Drill Header *(optional)*** | `X-Simulated: true` *(isolates test events from live operational alarms & KPIs)* |

> **Important HikCentral Header Note:** HikCentral's native `eventSubscriptionByEventTypes` callback supports a built-in `token` header rather than arbitrary custom headers like `X-API-Key`. If pushing directly from HikCentral OpenAPI (without a local relay), confirm this with the CDE team so the gateway route authenticates using HikCentral's `token` header + HCP egress IP allowlisting.

---

## 4. Event Subscription Configuration (`eventSubscriptionByEventTypes`)

Register CDE's webhook URL (`eventDest`) on HikCentral via `POST /artemis/api/eventService/v1/eventSubscriptionByEventTypes`:

```json
{
  "eventTypes": [
    196893,
    198914,
    110025,
    110026,
    80001,
    197151,
    197635,
    80005,
    80121,
    198657,
    198913,
    199169
  ],
  "eventDest": "https://isems-office-cde.somesolutions.xyz/v1/hikvision/events",
  "token": "<OPTIONAL_SHARED_WEBHOOK_TOKEN>"
}
```

### Supported Section A.3 Event Codes

| Code | HikCentral Event Name | CDE Category | CDE Door State | Severity |
| :---: | :--- | :--- | :--- | :--- |
| `196893` | Access Granted by Face | `ACCESS_GRANTED` | `OPEN` | `INFO` |
| `198914` | Access Granted by Card | `ACCESS_GRANTED` | `OPEN` | `INFO` |
| `110025` | Access Granted via QR Code | `ACCESS_GRANTED` | `OPEN` | `INFO` |
| `110026` | Access Granted by Palm Print/Vein | `ACCESS_GRANTED` | `OPEN` | `INFO` |
| `80001` | Access Granted by Valid Card | `ACCESS_GRANTED` | `OPEN` | `INFO` |
| `197151` | Access Denied by Face | `ACCESS_DENIED` | `ACCESS_DENIED` | `WARNING` |
| `197635` | No Access Level Assigned | `ACCESS_DENIED` | `ACCESS_DENIED` | `WARNING` |
| `80005` | Exit Button Pressed | `DOOR_STATUS` | `OPEN` | `INFO` |
| `198913` | Door Open | `DOOR_STATUS` | `OPEN` | `INFO` |
| `199169` | Door Closed | `DOOR_STATUS` | `CLOSED` | `INFO` |
| `80121` | **Tailgating Detected** | `DOOR_ALARM` | `TAILGATING` | `HIGH` |
| `198657` | **Force Accessing (Door Forced Open)** | `DOOR_ALARM` | `FORCED_OPEN` | `CRITICAL` |

*(Additional Section A.3 codes are accepted and archived automatically without error.)*

---

## 5. Expected Webhook Payload & CDE Responses

### 5.1 Sample Inbound Payload (`OnEventNotify`)

```json
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2026-12-16T14:08:45+08:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "C6E8DDF8B1184373989E5367F9BCD13B",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 196893,
        "status": 0,
        "happenTime": "2026-12-16T14:08:11+08:00",
        "data": {
          "cardNo": "18446744073609551872",
          "personId": "4",
          "personCode": "1234567",
          "personType": "0",
          "checkInAndOutType": 0,
          "picUri": "Vsm://PHQG#20230502#20230502_155524233.d:2686437:51142",
          "readerIndexCode": "1",
          "readerName": "Cardreader 01"
        }
      }
    ]
  },
  "isHistory": 0
}
```

### 5.2 Success Response — `200 OK`

```json
{
  "status": "accepted",
  "received_at": "2026-12-16T06:08:46Z",
  "processed": 1,
  "deduplicated": 0,
  "is_history": false,
  "is_simulated": false,
  "events": [
    {
      "event_id": "C6E8DDF8B1184373989E5367F9BCD13B",
      "status": "accepted",
      "school_id": "MOE_BOYS_SCHOOL",
      "door_id": "HIK-DOOR-7",
      "door_name": "Door 01",
      "event_type": 196893,
      "event_name": "Access Granted by Face",
      "event_category": "ACCESS_GRANTED",
      "door_state": "OPEN",
      "severity": "INFO",
      "is_history": false,
      "card_no_masked": "****1872",
      "mqtt_published_topics": [
        "schools/MOE_BOYS_SCHOOL/access/HIK-DOOR-7/events",
        "schools/MOE_BOYS_SCHOOL/access/status"
      ]
    }
  ]
}
```

### 5.3 Retries, Replays & Error Codes

* **Retry Deduplication:** Re-sending the same `eventId` returns `200 OK` (`"deduplicated": 1`) so HikCentral clears its retry queue cleanly.
* **Cached Replays (`"isHistory": 1`):** Accepted (`200 OK`) and archived into CDE Data Mart for audit history without firing duplicate live alarms.
* **Errors:** `401 Unauthorized` (invalid key/token), `422 Unprocessable Entity` (missing `params.events` or `eventId`), `429 Too Many Requests` (rate limit exceeded).

---

## 6. Vendor Connectivity Self-Test

### Bash / Linux (`curl`)

```bash
curl -s -X POST "https://isems-office-cde.somesolutions.xyz/v1/hikvision/events" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -H "X-Simulated: true" \
  -d '{
    "method": "OnEventNotify",
    "params": {
      "sendTime": "2026-12-16T14:10:05+08:00",
      "ability": "event_acs",
      "events": [
        {
          "eventId": "UAT-TEST-FORCE-001",
          "srcIndex": "7",
          "srcType": "door",
          "srcName": "Door 01",
          "eventType": 198657,
          "status": 0,
          "happenTime": "2026-12-16T14:10:00+08:00",
          "data": { "readerIndexCode": "1", "readerName": "Cardreader 01" }
        }
      ]
    },
    "isHistory": 0
  }'
```

### Windows PowerShell (`curl.exe`)

```powershell
@'
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2026-12-16T14:10:05+08:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "UAT-TEST-FORCE-001",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 198657,
        "status": 0,
        "happenTime": "2026-12-16T14:10:00+08:00",
        "data": { "readerIndexCode": "1", "readerName": "Cardreader 01" }
      }
    ]
  },
  "isHistory": 0
}
'@ | curl.exe -s -X POST "https://isems-office-cde.somesolutions.xyz/v1/hikvision/events" -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" -H "X-Simulated: true" --data-binary "@-"
```

---

## 7. Confirmation Checklist (Please Return to CDE Team)

| # | Item | HikCentral Vendor Response |
| :--- | :--- | :--- |
| 1 | **HCP Server & Credentials:** Share HCP `https://<host>:<port>`, `AppKey`, `AppSecret`, and `userId` (if CDE will register the subscription & fetch photos/door lists). | *(To be confirmed)* |
| 2 | **Webhook Auth Capability:** Confirm whether HikCentral pushes directly via native `token` header only or via a relay supporting `X-API-Key`. | *(To be confirmed)* |
| 3 | **HCP Egress IP(s):** Share public/LAN IP(s) pushing webhooks so CDE can allowlist them in Cloudflare WAF & Kong. | *(To be confirmed)* |
| 4 | **Door Inventory (`doorIndexCode`):** Provide the list of `srcIndex` / `srcName` values belonging to **Boys School** vs. **Girls School**. | *(To be confirmed)* |
| 5 | **Event Scope:** Confirm the exact `eventTypes` array to subscribe to and whether **remote door control** (`/door/doControl`) is in scope. | *(To be confirmed)* |
