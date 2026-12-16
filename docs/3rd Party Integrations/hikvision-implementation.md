To build a connector for HikCentral Professional (HCP) OpenAPI V3.1.1 that subscribes to Access Control events and integrates with the Section 5.9 Access Control endpoints, implement the following architecture and workflow.

---

### 1. Platform Prerequisites & Partner Setup

Before writing code, ensure the HikCentral server is configured to accept API requests:

- **License Verification:** Confirm the **Third-Party Integration** license is enabled in HikCentral.

- **Enable OpenAPI Gateway:** In the HikCentral Web Client, navigate to `System Configuration → Third-Party Integration → OpenAPI Gateway` and toggle **Open API** on.

- **Create an Integration Partner:** Click **Add** under Integration Partner to generate your credentials:

- **Linked User:** Select an HCP user (e.g., `admin`)—all API calls inherit this user's permissions.

- **Credentials:** Record the generated `Integration Partner Key` (**AppKey**) and `Integration Partner Secret` (**AppSecret**).

- **Authorized APIs:** Select the **Alarm and Event API**, **Access Control API**, **Logical Resources API**, and **Physical Resources API** modules.

---

### 2. Authentication & Request Signing (AK/SK)

All requests to HikCentral OpenAPI use **HTTPS POST** (`https://[serverAddress]:[serverPort]/artemis/api/...`) with UTF-8 JSON payloads and require HMAC-SHA256 signature authentication in the HTTP headers.

1. **Construct Required Headers:**

- `Accept`: `application/json`

- `Content-Type`: `application/json;charset=UTF-8`

- `X-Ca-Key`: Your `AppKey`

- `X-Ca-Timestamp`: Current UTC timestamp in milliseconds

- `X-Ca-Nonce`: A unique UUID per request (for anti-replay)

- `X-Ca-Signature-Headers`: Comma-separated, alphabetically sorted list of custom headers included in the signature (e.g., `x-ca-key,x-ca-nonce,x-ca-timestamp`)

- `userId`: Included in the request header for most endpoints (1–32 characters, e.g., `admin`)

2. **Build the Signature String:**
   Concatenate the following components separated by `\n` (do not include spaces around header colons):

```text
POST
application/json
application/json;charset=UTF-8
x-ca-key:<Your_AppKey>
x-ca-nonce:<Generated_UUID>
x-ca-timestamp:<Epoch_Milliseconds>
/artemis/api/<endpoint_uri>

```

(Note: If you include `Content-MD5` or `Date` headers, they must be placed on separate lines between `Accept` and `Content-Type` or after `Content-Type` respectively; if omitted, omit their `\n` lines.)

3. **Compute `X-Ca-Signature`:**
   Hash the signature string using **HmacSHA256** with your `AppSecret` as the key, then **Base64-encode** the resulting digest and pass it in the `X-Ca-Signature` header.

---

### 3. Event Subscription & Webhook Listener Setup

HikCentral pushes real-time events via RESTful callbacks (`OnEventNotify`) to an HTTP/HTTPS webhook listener hosted by your connector.

1. **Expose a Webhook Receiver Endpoint:** HTTP/HTTPS POST.
   Stand up a lightweight web endpoint on your connector (e.g., `https://<connector-ip>:<port>/eventRcv`) capable of receiving JSON payloads.
   _Verification:_ Your endpoint must immediately return HTTP status `200` upon receipt and process the payload asynchronously in a background thread/queue; otherwise, HikCentral marks the push as failed and retries (caching up to 500 events for 24 hours).

2. **Select Section A.3 Event Type Codes:** Appendix A.3.1 & A.3.2.
   Compile the decimal `eventTypes` array (up to 256 codes per subscription) from Section A.3:

- **Card Swiping Events (A.3.1):** e.g., `196893` (Access Granted by Face), `198914` (Access Granted by Card), `110025` (Access Granted via QR Code), `110026` (Access Granted by Palm Print/Vein), `197151` (Access Denied by Face), `197635` (No Access Level Assigned).

- **Door Alarms (A.3.2):** e.g., `80001` (Access Granted by Valid Card), `80005` (Exit Button Pressed), `80121` (Tailgating), `198657` (Force Accessing), `198913` (Door Open), `199169` (Door Closed).

3. **Subscribe via Event Service API:** POST /artemis/api/eventService/v1/eventSubscriptionByEventTypes.
   Send a signed POST request registering your webhook URL (`eventDest`) and the selected `eventTypes`. You can optionally pass a `token` string, which HikCentral will include in the HTTP header of subsequent event pushes for verification.
   _Verification:_ Confirm the API returns `"code": "0"`, then call `POST /artemis/api/eventService/v1/eventSubscriptionView` to verify your active subscription list.

---

### 4. Parsing Incoming Event Payloads

When an event triggers, HikCentral sends a JSON payload matching your provided text file (`OpenAPI Access Control event.txt`) and Appendix A.1.1:

```json
{
  "method": "OnEventNotify",
  "params": {
    "sendTime": "2023-05-10T14:08:45+04:00",
    "ability": "event_acs",
    "events": [
      {
        "eventId": "C6E8DDF8B1184373989E5367F9BCD13B",
        "srcIndex": "7",
        "srcType": "door",
        "srcName": "Door 01",
        "eventType": 196893,
        "status": 0,
        "happenTime": "2023-05-10T14:08:11+04:00",
        "data": {
          "cardNo": "18446744073609551872",
          "personId": "4",
          "personCode": "1234567",
          "personType": "0",
          "checkInAndOutType": 0,
          "picUri": "Vsm://PHQG#20230502#20230502_155524233.d:2686437:51142",
          "temperatureData": "",
          "temperatureStatus": 0,
          "wearMaskStatus": 2,
          "readerIndexCode": "1",
          "readerName": "Cardreader 01"
        }
      }
    ]
  },
  "isHistory": 0
}
```

**Key Fields to Map in Your Connector:**

- **Event Routing & Deduplication:** `params.ability` (`event_acs`), `events[].eventId` (UUID; deduplicate retries using this ID), `events[].eventType` (matches A.3 code), and `isHistory` (`0` = real-time, `1` = cached replay).

- **Resource Identification:** `events[].srcIndex` (corresponds to `doorIndexCode`) and `events[].srcName`.

- **Person & Credential Details (`events[].data`):** `personId` (internal system ID), `personCode` (custom employee ID), `personType` (`"0"` = employee, `"1"` = visitor, added in V3.1.1), `cardNo`, and `checkInAndOutType` (`0`–`6` for attendance states).

- **Capture Image:** If `picUri` is populated (e.g., `Vsm://...`), pass it to the event picture endpoint (`POST /artemis/api/acs/v1/event/pictures`) to retrieve the Base64 snapshot.

---

### 5. Section 5.9 Access Control Endpoints & Supporting APIs

To operate doors, query historical records, and manage access privileges, integrate the following endpoints:

#### Prerequisite Resource Discovery (Section 5.3.5)

Before calling Section 5.9 endpoints, fetch your `doorIndexCode` values using:

- `POST /artemis/api/resource/v1/acsDoor/acsDoorList` (paginated list of all doors/access points).

#### Door Control & Historical Events (Section 5.9.1 – 5.9.3)

| Operation               | Endpoint                                  | Key Request Parameters                                                                                                                                    |
| ----------------------- | ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Remote Door Control** | `POST /artemis/api/acs/v1/door/doControl` | `doorIndexCodes` (array, max 10), `controlType` (`0`: remain open, `1`: close, `2`: open, `3`: remain closed), `controlDirection` (`0`: entry, `1`: exit) |

|
| **Query Access Logs** | `POST /artemis/api/acs/v1/door/events` | `startTime`, `endTime` (ISO 8601, max 31-day span), `pageNo`, `pageSize` (max 500), plus at least one of `eventType`/`eventTypes`, `personName`, `personId`, or `personCode`

|
| **Download Event Photo** | `POST /artemis/api/acs/v1/event/pictures` | Header: `domainId` (`0`: LAN, `1`: WAN); Body: `picUri` (from event webhook or `/door/events`)

|

#### Access Level & Privilege Management (Section 5.9.4 – 5.9.12)

If your connector also provisions user permissions to doors:

1. **Get Access Schedules:** `POST /artemis/api/acs/v1/schedule/accessSchedule/get` (retrieves schedule `indexCode`, e.g., `1` for all-day).

2. **Manage Access Levels (Privilege Groups):**

- List: `POST /artemis/api/acs/v1/privilege/group` (`type`: `1` for access control, `2` for visitor)

- Create / Update / Delete: `POST /artemis/api/acs/v1/privilege/group/add`, `/update`, or `/delete` (links `doorIndexCode`s in `ElementList` with a `timeSchedule`)

3. **Assign / Unassign Persons:**

- Add: `POST /artemis/api/acs/v1/privilege/group/single/addPersons` (pass `privilegeGroupId`, `type: 1`, and `list` of `id` or `personCode`)

- Remove: `POST /artemis/api/acs/v1/privilege/group/single/deletePersons`

- List Assigned Persons: `POST /artemis/api/acs/v1/privilege/group/single/personList`

4. **Verify & Reapply Sync to Hardware:**

- Check sync status: `POST /artemis/api/acs/v1/auth/applicationResult` (`applicationResultType`: `1` for counts, `2` for device error details; `type`: `1`)

- Force re-sync if failed: `POST /artemis/api/visitor/v1/auth/reapplication` (`ImmediateDownload`: `0` to include failed items, `personIds`, `doorIndexCodes`)

---

### 6. Connector Best Practices & Constraints

- **Unsubscribe on Shutdown:** Call `POST /artemis/api/eventService/v1/eventUnSubscriptionByEventTypes` with your subscribed `eventTypes` array if decommissioning the connector or changing callback URLs.

- **Rate Limiting:** Avoid rapid sequential control commands (`/door/doControl`) to the same controller, as hardware interaction introduces latency.

- **Time Format:** Always format timestamps in ISO 8601 with timezone offset (e.g., `2026-12-16T09:30:00+08:00`).
