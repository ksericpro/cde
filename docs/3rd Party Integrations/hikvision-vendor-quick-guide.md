# MoE Access Control — HikCentral Pro (Hikvision) Vendor Quick Guide

Simple integration guide for the **HikCentral Pro (HCP OpenAPI V3.1.1)** team to push real-time Access Control events (`OnEventNotify`) to CDE and enable optional remote door control.

---

## 1. CDE Webhook Endpoints & Authentication

Configure HikCentral Pro to push `OnEventNotify` (`ability: "event_acs"`) JSON callbacks to CDE:

| Setting | Value |
| :--- | :--- |
| **Method** | `POST` *(Note: `GET` in a browser will return `404`)* |
| **URL — Boys School** | `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL` |
| **URL — Girls School** | `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_GIRLS_SCHOOL` |
| **Header 1** | `Content-Type: application/json` |
| **Header 2** | `X-API-Key: cde-building-power-key-2026` |
| **Optional Header** | `token: <shared-webhook-token>` *(if set in HCP `eventSubscriptionByEventTypes`)* |

*(Note: If a single HikCentral server sends events for both schools to one URL, use `POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events` and share the `srcIndex` → school mapping with the CDE team.)*

---

## 2. Recommended Event Type Codes (`event_acs`)

Register these decimal `eventTypes` in HikCentral (`POST /artemis/api/eventService/v1/eventSubscriptionByEventTypes`):

| Event Code | Event Name | Door State in CDE |
| :---: | :--- | :--- |
| `196893` | Access Granted by Face | `OPEN` |
| `198914` | Access Granted by Card | `OPEN` |
| `110025` | Access Granted via QR Code | `OPEN` |
| `197151` | Access Denied by Face | `ACCESS_DENIED` *(Warning)* |
| `197635` | No Access Level Assigned | `ACCESS_DENIED` *(Warning)* |
| `80121` | Tailgating Alarm | `TAILGATING` *(Critical)* |
| `198657` | Force Open / Force Accessing | `FORCED_OPEN` *(Critical)* |
| `198913` | Door Open | `OPEN` |
| `199169` | Door Closed | `CLOSED` *(Normal)* |

---

## 3. HikCentral OpenAPI Checklist *(For Remote Door Control & Auto-Subscription)*

If CDE will also manage event subscriptions or trigger remote door lock/unlock (`POST /artemis/api/acs/v1/door/doControl`):
1. Confirm the **Third-Party Integration** license is active in HikCentral.
2. Enable **Open API** under `System Configuration → Third-Party Integration → OpenAPI Gateway`.
3. Create an **Integration Partner** with modules: **Alarm & Event API**, **Access Control API**, **Logical Resources API**, and **Physical Resources API**.
4. Share with the CDE team: **HCP Server URL** (`https://<host>:<port>`), **AppKey**, **AppSecret**, **userId** (e.g., `admin`), and the list of door `doorIndexCode` (`srcIndex`) values for Boys & Girls schools.

---

## 4. Example `curl` Commands

> **Important:** Each event must have a unique `eventId`. Sending the exact same `eventId` twice is safely deduplicated (`"status": "duplicate"`). `cardNo` is automatically masked inside CDE (`****1872`).

### 4.1 Boys School — Face Access Granted (`196893`)

**Linux / macOS / Git Bash:**
```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:00:00+03:00","ability":"event_acs","events":[{"eventId":"BOYS-GRANT-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":196893,"status":0,"happenTime":"2026-12-22T10:00:00+03:00","data":{"cardNo":"18446744073609551872","personId":"4","personCode":"1234567","personType":"0","checkInAndOutType":0,"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}'
```

**Windows PowerShell:**
```powershell
'{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:00:00+03:00","ability":"event_acs","events":[{"eventId":"BOYS-GRANT-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":196893,"status":0,"happenTime":"2026-12-22T10:00:00+03:00","data":{"cardNo":"18446744073609551872","personId":"4","personCode":"1234567","personType":"0","checkInAndOutType":0,"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

### 4.2 Boys School — Force Open Alarm (`198657`)

**Linux / macOS / Git Bash:**
```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:01:00+03:00","ability":"event_acs","events":[{"eventId":"BOYS-FORCE-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":198657,"status":0,"happenTime":"2026-12-22T10:01:00+03:00","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}'
```

**Windows PowerShell:**
```powershell
'{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:01:00+03:00","ability":"event_acs","events":[{"eventId":"BOYS-FORCE-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":198657,"status":0,"happenTime":"2026-12-22T10:01:00+03:00","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}' | curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL -H "Content-Type: application/json" -H "X-API-Key: cde-building-power-key-2026" --data-binary "@-"
```

---

### 4.3 Boys School — Door Closed (`199169`, Clears Alarm)

**Linux / macOS / Git Bash:**
```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:02:00+03:00","ability":"event_acs","events":[{"eventId":"BOYS-CLOSE-001","srcIndex":"7","srcType":"door","srcName":"Door 01","eventType":199169,"status":0,"happenTime":"2026-12-22T10:02:00+03:00","data":{"readerIndexCode":"1","readerName":"Cardreader 01"}}]},"isHistory":0}'
```

---

### 4.4 Girls School — Face Access Granted (`196893`)

**Linux / macOS / Git Bash:**
```bash
curl -s -X POST https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_GIRLS_SCHOOL \
  -H "Content-Type: application/json" \
  -H "X-API-Key: cde-building-power-key-2026" \
  -d '{"method":"OnEventNotify","params":{"sendTime":"2026-12-22T10:03:00+03:00","ability":"event_acs","events":[{"eventId":"GIRLS-GRANT-001","srcIndex":"101","srcType":"door","srcName":"Girls Door 01","eventType":196893,"status":0,"happenTime":"2026-12-22T10:03:00+03:00","data":{"cardNo":"18446744073609559901","personId":"12","personCode":"7654321","personType":"0","readerIndexCode":"2","readerName":"Girls Cardreader 01"}}]},"isHistory":0}'
```

---

## 5. Expected Response & Troubleshooting

A successful push returns **`HTTP 200`** with `"status": "accepted"`:

```json
{
  "status": "accepted",
  "received_at": "2026-12-22T07:00:01Z",
  "processed": 1,
  "deduplicated": 0,
  "is_history": false,
  "events": [
    {
      "event_id": "BOYS-GRANT-001",
      "status": "accepted",
      "school_id": "MOE_BOYS_SCHOOL",
      "door_id": "MOE-BOYS-DOOR-07",
      "door_name": "Door 01",
      "event_type": 196893,
      "event_name": "Access Granted by Face",
      "door_state": "OPEN",
      "severity": "INFO",
      "card_no_masked": "****1872"
    }
  ]
}
```

| HTTP Code | Cause | Fix |
| :---: | :--- | :--- |
| **`200`** | Accepted (`processed` or `deduplicated`) | Success — use a new `eventId` when re-testing |
| **`401`** | Missing/invalid `X-API-Key` or `token` | Send `X-API-Key: cde-building-power-key-2026` |
| **`404`** | Used `GET` or wrong path | Use `POST` to `/v1/hikvision/events/MOE_BOYS_SCHOOL` or `/MOE_GIRLS_SCHOOL` |
| **`422`** | Malformed JSON or missing `params.events` | Include `Content-Type: application/json` and valid `OnEventNotify` JSON |
