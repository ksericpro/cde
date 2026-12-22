# HikCentral Pro (OpenAPI V3.1.1) — Registering Section A.3 Access Control Events

Step-by-step guide to enable OpenAPI in **HikCentral Professional (HCP)**, register **Section A.3.1 & A.3.2 Access Control events** via `eventSubscriptionByEventTypes`, verify active subscriptions, and route callbacks cleanly into CDE.

---

## 1. Enable OpenAPI & Generate AK/SK Credentials in HikCentral Pro

1. Confirm the **Third-Party Integration** license is active in HikCentral Pro.
2. In the HikCentral Web Client, open **`System Configuration → Third-Party Integration → OpenAPI Gateway`** and toggle **Open API** to **ON**.
3. Under **Integration Partner**, click **Add**:
   - **Linked User:** Select `admin` (or a dedicated user with Access Control & Event permissions).
   - **Authorized API Modules:** Check:
     - **Alarm and Event API**
     - **Access Control API**
     - **Logical Resources API**
     - **Physical Resources API**
4. Save and record the generated **`AppKey`** (`Integration Partner Key`) and **`AppSecret`** (`Integration Partner Secret`).

---

## 2. Section A.3 Access Control Event Type Codes

HikCentral accepts up to **256** decimal event codes in a single `eventTypes` array. CDE's default list (`DEFAULT_ACS_EVENT_TYPES` in `building/src/hikvision_client.py`) covers all core swipes and door alarms:

| Section | Event Code | Event Name | CDE Door State | Severity |
| :---: | :---: | :--- | :--- | :---: |
| **A.3.1** | `196893` | Access Granted by Face | `OPEN` | `INFO` |
| **A.3.1** | `198914` | Access Granted by Card | `OPEN` | `INFO` |
| **A.3.1** | `110025` | Access Granted via QR Code | `OPEN` | `INFO` |
| **A.3.1** | `110026` | Access Granted by Palm Print/Vein | `OPEN` | `INFO` |
| **A.3.1** | `197151` | Access Denied by Face | `ACCESS_DENIED` | `WARNING` |
| **A.3.1** | `197635` | No Access Level Assigned | `ACCESS_DENIED` | `WARNING` |
| **A.3.2** | `80001` | Access Granted by Valid Card | `OPEN` | `INFO` |
| **A.3.2** | `80005` | Exit Button Pressed | `OPEN` | `INFO` |
| **A.3.2** | `80121` | Tailgating Detected | `TAILGATING` | `HIGH` |
| **A.3.2** | `198657` | Force Accessing (Door Forced Open) | `FORCED_OPEN` | `CRITICAL` |
| **A.3.2** | `198913` | Door Open | `OPEN` | `INFO` |
| **A.3.2** | `199169` | Door Closed | `CLOSED` | `INFO` |

---

## 3. Webhook Destination & Authentication (`token` vs Kong `X-API-Key`)

HikCentral's `OnEventNotify` webhook callback sends an HTTP header named **`token`** (it does not natively add a custom `X-API-Key` header). Choose one of these two `eventDest` patterns:

| Option | `eventDest` URL | Setup Needed |
| :--- | :--- | :--- |
| **Option A — LAN Direct to CDE (`:8095`)** *(Simplest on LAN)* | `http://192.168.1.9:8095/v1/hikvision/events/MOE_BOYS_SCHOOL`<br>*(or `/MOE_GIRLS_SCHOOL` / `/v1/hikvision/events`)* | Set `HIKVISION_WEBHOOK_TOKEN=hik-cde-token-2026` in `building\.env` and open Windows Firewall port `8095` for the HCP server IP:<br>`New-NetFirewallRule -DisplayName "CDE Building API (8095 HCP)" -Direction Inbound -Protocol TCP -LocalPort 8095 -RemoteAddress "<HCP_IP>" -Action Allow` |
| **Option B — Through Kong (`:8088` / Cloudflare HTTPS)** | `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL`<br>*(or `http://192.168.1.9:8088/...`)* | Add `"token"` to Kong's `key-auth` plugin `key_names` (`["X-API-Key","x-api-key","apikey","token"]`) and pass `"token": "cde-building-power-key-2026"` in the subscription body below. |

---

## 4. Register Events Using CDE's Built-In Signed Client *(Recommended)*

CDE already implements HikCentral's **AK/SK HMAC-SHA256** signing in `building/src/hikvision_client.py` (no manual signature calculation required).

### Step 4.1 — Configure HCP Credentials in `C:\cde\building\.env`
Update these values in `C:\cde\building\.env` (or `/opt/cde/building/.env` on Linux):
```env
HIKVISION_ENABLED=true
HIKVISION_BASE_URL=https://<HCP_SERVER_IP>:443
HIKVISION_APP_KEY=<YOUR_APP_KEY>
HIKVISION_APP_SECRET=<YOUR_APP_SECRET>
HIKVISION_USER_ID=admin
HIKVISION_WEBHOOK_TOKEN=hik-cde-token-2026
HIKVISION_VERIFY_SSL=false
```

Apply the `.env` update (recreate the container — do **not** use `docker restart`):
```powershell
cd C:\cde
docker compose -f building\docker-compose.yml up -d
Invoke-RestMethod -Uri "http://127.0.0.1:8095/health"
```
Confirm `hikvision_outbound_enabled : True`.

### Step 4.2 — Subscribe All 12 Section A.3 Events
Run this PowerShell command on the CDE server (replace `eventDest` with your chosen Option A or Option B URL):

```powershell
# Register Section A.3.1 & A.3.2 Access Control events in HikCentral Pro
docker exec cde-building-api python -c "import asyncio; from src.config import get_settings; from src.hikvision_client import HikCentralClient; c = HikCentralClient(get_settings()); print(asyncio.run(c.subscribe_events('http://192.168.1.9:8095/v1/hikvision/events/MOE_BOYS_SCHOOL')))"
```
**Expected response:** `{'code': '0', 'msg': 'Success', ...}`

*(To subscribe a custom subset of A.3 event codes instead of all 12 defaults, pass `event_types=[196893, 198914, 197151, 80121, 198657, 199169]` to `c.subscribe_events(...)`.)*

### Step 4.3 — Verify Active Subscriptions (`eventSubscriptionView`)
```powershell
docker exec cde-building-api python -c "import asyncio; from src.config import get_settings; from src.hikvision_client import HikCentralClient; c = HikCentralClient(get_settings()); print(asyncio.run(c.view_subscriptions()))"
```
**Expected response:** `"code": "0"` with `detail[]` listing your `eventDest` URL and registered `eventTypes` array.

### Step 4.4 — Unsubscribe *(When Changing URL or Cleaning Up)*
```powershell
docker exec cde-building-api python -c "import asyncio; from src.config import get_settings; from src.hikvision_client import HikCentralClient; c = HikCentralClient(get_settings()); print(asyncio.run(c.unsubscribe_events()))"
```

---

## 5. Raw HikCentral OpenAPI Specification Reference *(If Calling from Postman / External Script)*

- **Endpoint:** `POST https://<HCP_SERVER_IP>:<PORT>/artemis/api/eventService/v1/eventSubscriptionByEventTypes`
- **Verify Endpoint:** `POST https://<HCP_SERVER_IP>:<PORT>/artemis/api/eventService/v1/eventSubscriptionView` (body `{}`)
- **Unsubscribe Endpoint:** `POST https://<HCP_SERVER_IP>:<PORT>/artemis/api/eventService/v1/eventUnSubscriptionByEventTypes`

### Required Signed Headers
| Header | Value |
| :--- | :--- |
| `Accept` | `application/json` |
| `Content-Type` | `application/json;charset=UTF-8` |
| `X-Ca-Key` | `<AppKey>` |
| `X-Ca-Timestamp` | Current UTC epoch milliseconds |
| `X-Ca-Nonce` | Random UUID v4 per request |
| `X-Ca-Signature-Headers` | `x-ca-key,x-ca-nonce,x-ca-timestamp` |
| `X-Ca-Signature` | `Base64(HMAC-SHA256(AppSecret, stringToSign))` |
| `userId` | `admin` *(linked HCP user)* |

### String-to-Sign (`\n` separated)
```text
POST
application/json
application/json;charset=UTF-8
x-ca-key:<AppKey>
x-ca-nonce:<UUID>
x-ca-timestamp:<EpochMs>
/artemis/api/eventService/v1/eventSubscriptionByEventTypes
```

### JSON Body
```json
{
  "eventTypes": [196893, 198914, 110025, 110026, 197151, 197635, 80001, 80005, 80121, 198657, 198913, 199169],
  "eventDest": "http://192.168.1.9:8095/v1/hikvision/events/MOE_BOYS_SCHOOL",
  "token": "hik-cde-token-2026"
}
```

---

## 6. End-to-End Verification After Subscribing

1. Trigger a real card/face swipe or door open/close on a HikCentral-managed door.
2. Check incoming webhook receipt in CDE:
   ```powershell
   docker logs --tail 30 cde-building-api
   Invoke-RestMethod -Uri "http://192.168.1.9:8088/v1/hikvision/doors/status" -Headers @{ "X-API-Key" = "cde-building-power-key-2026" } | ConvertTo-Json -Depth 5
   Invoke-RestMethod -Uri "http://192.168.1.9:8088/v1/hikvision/events?limit=5" -Headers @{ "X-API-Key" = "cde-building-power-key-2026" } | ConvertTo-Json -Depth 5
   ```
3. Watch [`power_digital_twin_simulator.html`](power_digital_twin_simulator.html) update live over MQ (`schools/+/access/#`).
