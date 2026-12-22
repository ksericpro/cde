# MoE Digital Signage — Navori QL SaaS Implementation Guide

Concise implementation and integration guide for **Navori QL SaaS** (`QL API v2.25.0.0`) inside CDE — covering the pull poller, Navori dashboard setup, all 8 verified Navori API calls, and the **Digital Twin REST + MQ (`D16.1` / `D16.2`)** contract.

*References:* [`Navori Info.md`](Navori%20Info.md), [`MOE-Navori-API-Summary-EN.html`](MOE-Navori-API-Summary-EN.html), [`Navori-map.jpeg`](Navori-map.jpeg), [`Navori-player.jpeg`](Navori-player.jpeg), [`navori-player-details.jpg`](navori-player-details.jpg), [`signage_digital_twin_simulator.html`](signage_digital_twin_simulator.html)

![Navori QL Digital Signage Pipeline](../../presentation/11.NavoriQL%20Digital%20Signage%20Pipeline.png)

---

## 1. Integration Model (Pull — No Webhook Needed from Navori)

CDE connects **outbound** to Navori QL SaaS every 60 seconds, normalizes player/playlist state, caches Bronze/Silver records in Postgres + MinIO, and broadcasts live COV updates to the Digital Twin over Mosquitto WSS (`signage/#`) and Kong REST (`/v1/signage/*`).

| Setting | Value |
| :--- | :--- |
| **Navori API Base URL** | `https://saas.navori.com/navoriservice/api/{method}` |
| **Service Account** | `poc.moe` *(Token obtained via `GetToken` and sent in `Token` header)* |
| **Background Poll** | Every **60 seconds** (`GetGroups`, `GetPlayers`, `GetPlayersById`, `GetPlaylists`, `GetPlaylistsById`) |
| **On-Demand Calls** | `GetPlayersById`, `GetReportingDetails` (`Asia/Riyadh` today), `TriggerContent` (`Once` / `Release`) |
| **Approved Test Group** | Group `150333` (`POC`) |

---

## 2. Navori Dashboard Checklist (Per Player & Playlist)

1. **Player Status & Group:** Keep the player **Active** and assigned to its target group (e.g., `POC` / `GroupId: 150333`).
2. **GPS Pin on Map:** Enter coordinates as `lat, lon` (e.g., `24.7136, 46.6753`) in **Player Properties → General → Address 1** (or dedicated GPS fields). CDE parses `"Address": "24.7136, 46.6753"` automatically; players without coordinates appear under **No Pin**.
3. **Trigger Playback Support:** Enable the **Trigger Media** add-on (`AddOnId: 4` → `TriggerAddon: true`) on designated test players, and ensure test playlists are published in Group `150333`.
4. **Online Reporting:** Once a physical player checks in (`LastNotify` updates from `0001-01-01T00:00:00`), CDE switches its status from `NEVER_CONNECTED` to `ONLINE` and surfaces `CurrentPlaylist` + same-day `GetReportingDetails`.
5. **Slide Preview Images *(Optional)*:** Because Navori's 8 approved APIs do not return live screen captures or media thumbnail URLs, upload slide preview artwork per `playlist_id` via `POST /v1/signage/playlists/{id}/preview` (stored in MinIO `lake-publish`). Offline players return `preview_url: null` so the Digital Twin renders **`NO SIGNAL`**.

![Navori Player Properties — General & Address 1 GPS](navori-player-details.jpg)

---

## 3. Verified Navori QL SaaS API Calls (All 8 Methods)

All 8 methods below are verified live against `https://saas.navori.com/navoriservice/api/`:

| # | Method | Request JSON Body Sent by CDE | Purpose |
| :---: | :--- | :--- | :--- |
| 1 | `GetToken` | `{"Login":"poc.moe","Password":"***"}` | Acquire `Token` header |
| 2 | `GetGroups` | `{"Filter":""}` | Resolve group names |
| 3 | `GetPlayers` | `{"Filter":""}` | List all players in account |
| 4 | `GetPlayersById` | `{"IdList":[135265]}` | Read `Address` (GPS), `TriggerAddon`, `PlayerAlertList` |
| 5 | `GetPlaylists` | `{"GroupId":150333}` | List playlists in group |
| 6 | `GetPlaylistsById` | `{"IdList":[278381]}` | Read `PlaylistContentList` & `PlaylistTickerList` |
| 7 | `GetReportingDetails` | `{"PlayerIdList":[135265],"StartDate":"YYYY-MM-DDT00:00:00","EndDate":"YYYY-MM-DDT23:59:59"}` | Today's playback history (`Asia/Riyadh`, `ReportingDetailList`) |
| 8 | `TriggerContent` | `{"PlayerIdList":[135265],"Option":"Once","PlaylistIdList":[278381],"MediaIdList":[],"TemplateIdList":[]}` | Play test playlist once (`"Option":"Once"`) or release (`"Option":"Release"`, `"PlaylistIdList":[]`) |

---

## 4. Digital Twin Contract (Kong REST + Mosquitto WSS)

### 4.1 Mosquitto WebSocket Topics (`wss://isems-office-cde-mq.somesolutions.xyz:443`)
Read-only Digital Twin user `dt-power-sub` subscribes to **`signage/#`** (`QoS 1`, `keepalive = 45s`):

| Topic | Retain | Payload |
| :--- | :---: | :--- |
| `signage/status` | **Yes** | Fleet snapshot (`total_count`, `online_count`, `offline_count`, `showing_alert_count`, `routine_content_count`, `mapped_count`, `unmapped_count`, `floors[]`, `players[]`) |
| `signage/playlists` | **Yes** | Playlist catalog (`count`, `playlists[]` with `content_items`, `has_preview`, `preview_url`) |
| `signage/players/{id}/events` | No | Live COV events (`PLAYER_DISCOVERED`, `STATUS_CHANGED`, `ALERT_COUNT_CHANGED`, `PLAYLIST_CHANGED`, `TRIGGER_COMMAND_ACCEPTED`, `ALERT_ACKED`) |

### 4.2 Kong REST Endpoints (`https://isems-office-cde.somesolutions.xyz`)
Header required on all calls: `X-API-Key: cde-building-power-key-2026`

| Method | Endpoint | Purpose |
| :---: | :--- | :--- |
| `GET` | `/v1/signage/players` | **All screens (`D16.1.1`–`D16.1.3`)**: KPIs (`online`/`offline`/`alert`/`routine`), `mapped`/`no-pin`, `players[]` — optional `?group_id=`, `?mapped_only=true`, `?floor=GF` |
| `GET` | `/v1/signage/players/{player_id}` | **Single-click modal (`D16.2.1`–`D16.2.4`)**: `player`, `screen_card`, `playlist_loop` (`Playing`/`Next`/`In the loop`), `active_playlist_contents`, `live_alerts`, `today_alert_messages`, `playback_today` |
| `GET` | `/v1/signage/players/{player_id}/playback-today` | Same-day `Asia/Riyadh` playback history (`GetReportingDetails`) |
| `GET` | `/v1/signage/playlists` | Playlist catalog (`?group_id=150333`) with `content_items` & `preview_url` |
| `PUT` | `/v1/signage/players/{player_id}/metadata` | Optional LLD overlay (`screen_code`, `floor`, `location`, `zone`, `hardware_label`, `nearest_camera_id`, `plan_x`, `plan_y`) |
| `POST` / `GET` | `/v1/signage/playlists/{playlist_id}/preview` | Upload or fetch cached slide preview image in MinIO `lake-publish` |
| `POST` | `/v1/signage/players/{player_id}/trigger` | Guarded `Once` or `Release` playback trigger (`{"action":"Once","playlist_id":278381}`) |
| `POST` | `/v1/signage/players/{player_id}/ack-alert` | Digital Twin-local alert acknowledgement (stored in CDE only, not pushed back to Navori) |
| `POST` | `/v1/signage/sync` | Force immediate live pull from Navori SaaS (`?force_publish=true`) |
| `GET` | `/v1/signage/events` | Historical COV, trigger, and local ack audit trail (`?player_id=&limit=50`) |

---

## 5. Production Setup & Quick Verification

### 5.1 Environment (`building/.env` on `web-app-poc2`)
```env
NAVORI_ENABLED=true
NAVORI_BASE_URL=https://saas.navori.com/navoriservice/api
NAVORI_LOGIN=poc.moe
NAVORI_PASSWORD=Pass1234
NAVORI_POLL_INTERVAL_SECONDS=60
NAVORI_ALLOWED_GROUP_IDS=150333
```

```bash
cd /opt/cde
./building/scripts/deploy_building.sh --enable-mqtt
./apigw/scripts/setup_building_power.sh
./MQ/scripts/setup_building_power_acl.sh
```

### 5.2 Quick Verification (PowerShell)
```powershell
$base = "https://isems-office-cde.somesolutions.xyz"
$h = @{ "X-API-Key" = "cde-building-power-key-2026" }

# Force live sync, inspect fleet KPIs, single-click detail & live TriggerContent
Invoke-RestMethod -Uri "$base/v1/signage/sync?force_publish=true" -Method Post -Headers $h | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "$base/v1/signage/players" -Headers $h | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri "$base/v1/signage/players/135265" -Headers $h | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri "$base/v1/signage/players/135265/trigger" -Method Post -Headers $h -ContentType "application/json" -Body '{"action":"Once","playlist_id":278381,"operator":"dt-operator"}' | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "$base/v1/signage/players/135265/trigger" -Method Post -Headers $h -ContentType "application/json" -Body '{"action":"Release","operator":"dt-operator"}' | ConvertTo-Json -Depth 4
```

### Scope Notes
- **Alert Acknowledgements:** Stored locally in CDE / Digital Twin only (not written back to Navori).
- **Trigger Verification:** `"Status": "SUCCESS"` confirms Navori accepted the command; actual playback verification comes from `GetReportingDetails` once the physical player is online.
