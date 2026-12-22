# MoE Digital Signage (Navori QL SaaS) — CDE Integration & Digital Twin Implementation Guide

Implementation specification for integrating **Navori QL SaaS** (`https://saas.navori.com/navoriservice/api/{method}`, QL API v2.25.0.0) into the **Common Data Environment (CDE)** as a **fleet-wide, school-agnostic** vertical — polling players, groups, and playlists, normalizing device telemetry & GPS mapping (`Total / Mapped / No Pin`), persisting Bronze/Silver/Gold Data Mart records, enforcing guarded test-player playback triggers (`TriggerContent`), auditing to **ELK & CR2 SIEM**, and delivering real-time updates to the 3rd-party **Digital Twin** over **Mosquitto WebSockets (`signage/#`)** and **Kong REST (`/v1/signage/*`)**.

*Source references:* [`Navori Info.md`](Navori%20Info.md), [`MOE-Navori-API-Summary-EN.html`](MOE-Navori-API-Summary-EN.html), [`Navori-map.jpeg`](Navori-map.jpeg), [`Navori-player.jpeg`](Navori-player.jpeg)

![Navori Live Map Reference](Navori-map.jpeg)

---

## 1. Architecture & Data Flow

Unlike Niagara Power and HikCentral Pro (which push webhooks into CDE), **Navori QL SaaS is pull + outbound command**. CDE acts as the credential-safe poller, normalizer, COV broadcaster, and guarded command proxy:

```text
                       ┌──────────────────────────────────────┐
                       │  Navori QL SaaS (saas.navori.com)    │
                       │  8 JSON POST methods (QL v2.25.0.0)  │
                       └──────────────────▲───────────────────┘
                                          │ HTTPS POST + Token header
                                          │ (auto GetToken & re-auth)
                       ┌──────────────────┴───────────────────┐
                       │     cde-building-api (:8095)         │
                       │  • navori_client.py (8 QL methods)   │
                       │  • navori_adapter.py (60s poller,    │
                       │    COV diff, .NET date & GPS norm,   │
                       │    guarded TriggerContent, local ack)│
                       └───┬──────────────┬───────────────┬───┘
                           │              │               │
           ┌───────────────▼──┐    ┌──────▼──────┐   ┌────▼──────────────────┐
           │ Data Mart (PG +  │    │ Mosquitto   │   │ Kong API GW (:8088)   │
           │ MinIO Lake)      │    │ MQ WSS :443 │   │ /v1/signage/*         │
           │ • raw.signage_*  │    │ signage/#   │   │ + ELK / CR2 SIEM      │
           │ • silver.signage │    └──────┬──────┘   └────┬──────────────────┘
           └──────────────────┘           │               │
                                          └───────┬───────┘
                                                  ▼
                                 ┌─────────────────────────────────┐
                                 │  3rd-Party Digital Twin         │
                                 │  • Spatial Map Pins + No-Pin    │
                                 │  • Node Detail & Riyadh Playback│
                                 │  • Guarded Once / Release Ctrl  │
                                 └─────────────────────────────────┘
```

---

## 2. Navori QL SaaS API Coverage (All 8 Methods)

Base URL: `POST https://saas.navori.com/navoriservice/api/{method}`

| # | Method | Role in CDE | Frequency / Trigger |
| :---: | :--- | :--- | :--- |
| 1 | `GetToken` | Obtains access token (`Token` header) using server-side `NAVORI_LOGIN` / `NAVORI_PASSWORD` | Startup, token expiry/auth failure, or every 5 min refresh |
| 2 | `GetGroups` | Resolves missing `GroupName` values for players | Every 60s background sync & `POST /v1/signage/sync` |
| 3 | `GetPlayers` | Discovers all players across groups (`Active`, `LastNotify`, `AlertCount`, `SerialNumber`, `TriggerAddon`, playlist, GPS) | Every 60s background sync & `POST /v1/signage/sync` |
| 4 | `GetPlayersById` | Fetches live device alerts and verifies `Active` + `TriggerAddon == true` | `GET /v1/signage/players/{id}` & before `TriggerContent` |
| 5 | `GetPlaylists` | Tracks playlist catalog per group (COV-diffed so playlist edits push live to MQ!) | Every 60s background sync & `GET /v1/signage/playlists` |
| 6 | `GetPlaylistsById` | Verifies playlist group membership & media content before triggering playback | Before `TriggerContent` (`Once`) |
| 7 | `GetReportingDetails` | Retrieves playback log for **today in Riyadh (`Asia/Riyadh`, UTC+03:00)** | `GET /v1/signage/players/{id}/playback-today` |
| 8 | `TriggerContent` | Guarded playback action: `Once` (play once) or `Release` (release trigger) | `POST /v1/signage/players/{id}/trigger` |

### Scope Boundaries (Enforced by CDE)
* **In scope:** Fleet inventory & GPS pin mapping (`Total / Mapped / No Pin`), connectivity & alerts, playlist catalog & COV change push, Riyadh same-day playback history, Digital Twin-local alert acknowledgements, and guarded test-player `Once` / `Release` control (returning `"command_accepted"`, never `"playing"`).
* **Out of scope:** Live video screen preview, two-way alert ack sync back to Navori, automated CMS scheduling/media publishing.

### Navori Data Quirks Handled Automatically
* **`.NET DateTime.MinValue` (`"0001-01-01T00:00:00"`):** Normalized to `last_contact_at: null` and `connectivity_status: "NEVER_CONNECTED"`.
* **Missing GPS Coordinates:** Players with null or `(0, 0)` coordinates are flagged `has_coordinates: false` and counted in `unmapped_count` (matching Navori's `TOTAL / MAPPED / NO PIN` UI).
* **`TriggerAddon: false`:** Surfaced as `supports_trigger: false` and blocked with HTTP `403` if a caller attempts `TriggerContent` on a player without the Trigger add-on.

---

## 3. Data Mart Schema (`building/db/schema.sql`)

| Table | Layer | Primary / Unique Key | Purpose |
| :--- | :--- | :--- | :--- |
| `raw.signage_snapshots` | Bronze | `raw_id BIGSERIAL` | Raw Navori sync/command archives + MinIO `s3://lake-raw/building/signage/dt=YYYY-MM-DD/*.json.gz` |
| `silver.signage_players_latest` | Silver | `PRIMARY KEY (player_id)` | Fleet-wide latest player inventory, GPS coordinates, `has_coordinates`, `active`, `connectivity_status`, `last_contact_at`, `alert_count`, `current_playlist`, `supports_trigger` |
| `silver.signage_playlists` | Silver | `PRIMARY KEY (playlist_id)` | Latest playlist catalog per `group_id` (`name`, `color`, `priority_option`, `mute`) |
| `silver.signage_events` | Silver | `event_id VARCHAR(128) UNIQUE` | COV status/alert/playlist transitions, `TriggerContent` command audit, and local alert ack audit |
| `silver.signage_alert_acks` | Silver | `PRIMARY KEY (player_id)` | Digital Twin-local operator alert acknowledgement (`acked_by`, `acked_at`, `note`, `acked_alert_count`) |
| `silver.signage_player_metadata` | Silver | `PRIMARY KEY (player_id)` | Optional LLD / as-built overlay (`screen_code`, `floor`, `location`, `zone`, `hardware_label`, `nearest_camera_id`, `plan_x`, `plan_y`) |
| `silver.signage_playlist_previews` | Silver + Publish | `PRIMARY KEY (playlist_id)` | Cached slide preview image metadata pointing to MinIO `s3://lake-publish/signage/previews/{playlist_id}.{ext}` |

---

## 4. Digital Twin Integration Contract (REST + Mosquitto MQ WSS)

### 4.1 Mosquitto WebSocket Topics (`wss://isems-office-cde-mq.somesolutions.xyz:443`)

Read-only Digital Twin user `dt-power-sub` subscribes to **`signage/#`** (`QoS 1`, `keepalive = 45s`):

| Topic | Retain? | Purpose |
| :--- | :---: | :--- |
| `signage/status` | **Yes (`retain=True`)** | Full fleet snapshot (`total_count`, `online_count`, `offline_count`, `showing_alert_count`, `routine_content_count`, `mapped_count`, `unmapped_count`, `floors[]`, `players[]` with `lld_metadata` & `preview_url`) — published on any player COV change, metadata/preview update, or sync |
| `signage/playlists` | **Yes (`retain=True`)** | Playlist catalog (`count`, `playlists[]`) — republished automatically whenever Navori playlists change |
| `signage/players/{player_id}/events` | No (`retain=False`) | Live COV events (`PLAYER_DISCOVERED`, `STATUS_CHANGED`, `ALERT_COUNT_CHANGED`, `PLAYLIST_CHANGED`, `TRIGGER_COMMAND_ACCEPTED`, `ALERT_ACKED`) |

### 4.2 Kong REST Endpoints (`https://isems-office-cde.somesolutions.xyz`)

All endpoints require `X-API-Key: cde-building-power-key-2026`:

| Method | Endpoint | Purpose |
| :---: | :--- | :--- |
| `GET` | `/v1/signage/players` | **All screens (`D16.1.1`–`D16.1.3`)**: fleet KPIs (`total_count`, `online_count`, `offline_count`, `showing_alert_count`, `routine_content_count`, `mapped_count`, `unmapped_count`, `floors[]`) & `players[]` — optional `?group_id=`, `?mapped_only=true`, or `?floor=GF` |
| `GET` | `/v1/signage/players/{player_id}` | **Single-click Screen Modal (`D16.2.1`–`D16.2.4`)**: returns `player`, ready-to-render `screen_card` (`last_report_seconds_ago`, `now_playing`, `next_up`, `location`, `zone`, `hardware_label`, `preview_url`), ordered `playlist_loop` (`Playing` / `Next` / `In the loop`), `active_playlist_contents`, `live_alerts`, `today_alert_messages`, and same-day Riyadh `playback_today` |
| `PUT` | `/v1/signage/players/{player_id}/metadata` | Upsert optional LLD / as-built overlay (`screen_code`, `floor`, `location`, `zone`, `hardware_label`, `nearest_camera_id`, `plan_x`, `plan_y`) — merged into fleet & detail responses and republished to `signage/status` |
| `GET` | `/v1/signage/players/{player_id}/playback-today` | Today's playback timeline in `Asia/Riyadh` timezone (`GetReportingDetails`) |
| `GET` | `/v1/signage/playlists` | Current playlist catalog with `content_items` (`PlaylistContentList`), `tickers`, `has_preview`, and `preview_url` (optional `?group_id=150333`) |
| `POST` | `/v1/signage/playlists/{playlist_id}/preview` | Upload & cache a slide preview image in MinIO `lake-publish` (accepts raw `image/png` / `image/jpeg` body or JSON `{"image_base64":"..."}`) |
| `GET` | `/v1/signage/playlists/{playlist_id}/preview` | Serve the cached playlist slide preview image (players offline return `preview_url: null` so DT shows `NO SIGNAL`) |
| `POST` | `/v1/signage/players/{player_id}/trigger` | Guarded `Once` or `Release` playback trigger (`{"action":"Once","playlist_id":278381}`) -> returns `"status":"command_accepted"` |
| `POST` | `/v1/signage/players/{player_id}/ack-alert` | Record Digital Twin-local alert acknowledgement (`{"acked_by":"operator","note":"Checked screen"}`) |
| `POST` | `/v1/signage/sync` | Force immediate sync from Navori SaaS (or inject mock snapshot in local/offline UAT when body is provided) |
| `GET` | `/v1/signage/events` | Historical signage COV, trigger, and ack audit trail (`?player_id=&limit=50`) |

---

## 5. Environment Configuration (`building/.env` / `building/docker-compose.yml`)

| Env Var | Default | Purpose |
| :--- | :--- | :--- |
| `NAVORI_ENABLED` | `false` | Set `true` to enable live Navori SaaS polling & outbound commands |
| `NAVORI_BASE_URL` | `https://saas.navori.com/navoriservice/api` | Navori QL SaaS REST API base URL |
| `NAVORI_LOGIN` | *(empty)* | Navori SaaS login (e.g., `poc.moe`) |
| `NAVORI_PASSWORD` | *(empty)* | Navori SaaS password |
| `NAVORI_POLL_INTERVAL_SECONDS` | `60` | Background poll interval for `GetPlayers` + `GetGroups` + `GetPlaylists` |
| `NAVORI_ALLOWED_PLAYER_IDS` | *(empty)* | Optional comma-separated allowlist of Player IDs permitted for `TriggerContent` (if empty, any player with `TriggerAddon=true` is allowed) |
| `NAVORI_ALLOWED_GROUP_IDS` | `150333` | Optional comma-separated allowlist of Group IDs whose playlists are permitted for `TriggerContent` |
| `NAVORI_TIMEZONE` | `Asia/Riyadh` | Timezone used for `GetReportingDetails` same-day playback window |

---

## 6. Deployment & Verification Commands

### 6.1 Deploy to Production (`/opt/cde`)
```bash
cd /opt/cde
git pull

# 1. Configure Navori credentials in /opt/cde/building/.env (keep gitignored!)
cat <<'EOF' >> /opt/cde/building/.env
NAVORI_ENABLED=true
NAVORI_BASE_URL=https://saas.navori.com/navoriservice/api
NAVORI_LOGIN=poc.moe
NAVORI_PASSWORD=Pass1234
NAVORI_POLL_INTERVAL_SECONDS=60
NAVORI_ALLOWED_GROUP_IDS=150333
EOF

# 2. Rebuild & restart cde-building-api (auto-applies signage tables & starts 60s poller)
./building/scripts/deploy_building.sh --enable-mqtt

# 3. Provision Kong /v1/signage route
./apigw/scripts/setup_building_power.sh

# 4. Add signage/# topic ACLs to Mosquitto (dt-power-sub read-only, school-power-pub publish)
./MQ/scripts/setup_building_power_acl.sh
```

### 6.2 Verification Commands (PowerShell from Laptop)
```powershell
# 1. Trigger an immediate live sync from Navori SaaS -> Data Mart -> MQ
curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/signage/sync -H "X-API-Key: cde-building-power-key-2026"

# 2. Read fleet snapshot (Total / Mapped / No Pin + players)
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/signage/players -H "X-API-Key: cde-building-power-key-2026"

# 3. Read playlist catalog (Group 150333)
curl.exe -s "https://isems-office-cde.somesolutions.xyz/v1/signage/playlists?group_id=150333" -H "X-API-Key: cde-building-power-key-2026"

# 4. Inspect single-click player detail (D16.2.1–D16.2.4: screen_card + playlist_loop + alerts + Riyadh playback)
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/signage/players/135265 -H "X-API-Key: cde-building-power-key-2026"
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/signage/players/135265/playback-today -H "X-API-Key: cde-building-power-key-2026"

# 5. Optional: attach LLD / as-built metadata (floor, location, zone, nearest camera) & upload slide preview to MinIO
curl.exe -s -X PUT https://isems-office-cde.somesolutions.xyz/v1/signage/players/135265/metadata -H "X-API-Key: cde-building-power-key-2026" -H "Content-Type: application/json" -d "{\"screen_code\":\"DS01\",\"floor\":\"GF\",\"location\":\"Main entrance, GF\",\"zone\":\"Main gate and drop-off\",\"hardware_label\":\"Navori QL player, indoor 43 in\",\"nearest_camera_id\":\"CAM-09\"}"
curl.exe -s -X POST https://isems-office-cde.somesolutions.xyz/v1/signage/playlists/278381/preview -H "X-API-Key: cde-building-power-key-2026" -H "Content-Type: image/png" --data-binary "@welcome-slide.png"

# 6. Listen live to Signage MQ updates over Cloudflare WSS
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "signage/#"
```
