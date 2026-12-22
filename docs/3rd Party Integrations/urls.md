# Production CDE & MQ — Cloudflare URLs & Credentials Quick Reference

> **Internal Reference:** Keep internal admin credentials (Cedalo UI, `cedalo`, `school-power-pub`) restricted to the CDE Ops team. Only share scoped keys/accounts with external vendors.

---

## 1. CDE API Gateway (Kong — Cloudflare Tunnel)

| Item | Value |
| :--- | :--- |
| **Public Base URL (HTTPS)** | `https://isems-office-cde.somesolutions.xyz` |
| **LAN / Internal Proxy** | `http://10.65.51.252:8088` |
| **Kong Manager UI *(LAN only)*** | `http://10.65.51.252:8002` *(Admin API `:8001`, no login)* |
| **Building / Power Auth Header** | `X-API-Key: cde-building-power-key-2026` |

### Key Power Monitoring Endpoints

| Method | Endpoint | Consumer |
| :---: | :--- | :--- |
| `POST` | `https://isems-office-cde.somesolutions.xyz/v1/niagara/power-status` | Niagara Power Vendor (Real-Time + Combined `{RealTime}{Alarm}` push) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms` | Digital Twin (`D15.1.3` Open Alarm Sources + correlated alarm lifecycles) |
| `POST` | `https://isems-office-cde.somesolutions.xyz/v1/niagara/alarms/{uuid}/ack` | Digital Twin (`[✓ Acknowledge]` single alarm; `/ack-all` for bulk ack) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/schools/power-status` | Digital Twin (all schools snapshot) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/schools/MOE_BOYS_SCHOOL/power-status` | Digital Twin (Boys School snapshot) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/schools/MOE_GIRLS_SCHOOL/power-status` | Digital Twin (Girls School snapshot) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/sensors?school_id=MOE_BOYS_SCHOOL` | Digital Twin / Ops (Brick sensor inventory) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/power-events?school_id=MOE_BOYS_SCHOOL&limit=20` | Digital Twin / Ops (historical COV events) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/datamart/schools/MOE_BOYS_SCHOOL/summary?granularity=HOURLY` | BI / Ops (Gold Data Mart KPIs) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer/impact` | Digital Twin / Ops (KG fault blast radius) |

### Key HikCentral (Hikvision) Access Control Endpoints

| Method | Endpoint | Consumer |
| :---: | :--- | :--- |
| `POST` | `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events/MOE_BOYS_SCHOOL` | HikCentral Pro (`OnEventNotify` webhook — Boys School; `/MOE_GIRLS_SCHOOL` for Girls School; `/v1/hikvision/events` shared) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/hikvision/doors/status?school_id=MOE_BOYS_SCHOOL` | Digital Twin (door status snapshot) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/hikvision/events?school_id=MOE_BOYS_SCHOOL&limit=20` | Digital Twin / Ops (access & alarm history) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/datamart/hikvision/MOE_BOYS_SCHOOL/summary?granularity=HOURLY` | BI / Ops (Gold access KPIs) |

### Key Navori Digital Signage Endpoints (`D16.1` / `D16.2`)

| Method | Endpoint | Consumer |
| :---: | :--- | :--- |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/signage/players` | Digital Twin (`D16.1` All Screens KPIs, map pins & inventory) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/signage/players/{player_id}` | Digital Twin (`D16.2` single-click screen modal + live Navori detail & Riyadh playback) |
| `GET` | `https://isems-office-cde.somesolutions.xyz/v1/signage/playlists` | Digital Twin (playlist catalog & preview URLs) |
| `GET` / `POST` | `https://isems-office-cde.somesolutions.xyz/v1/signage/playlists/{playlist_id}/preview` | Digital Twin / Ops (MinIO cached slide preview image) |
| `POST` | `https://isems-office-cde.somesolutions.xyz/v1/signage/players/{player_id}/trigger` | Digital Twin (guarded `Once` / `Release` playback control) |
| `POST` | `https://isems-office-cde.somesolutions.xyz/v1/signage/sync` | Ops / DT (force immediate live pull from `saas.navori.com`) |

*(Note: Hitting the bare root `https://isems-office-cde.somesolutions.xyz/` returns Kong's expected `no Route matched with those values.`)*

---

## 2. CDE Message Queue (Mosquitto MQTT over WSS — Cloudflare Tunnel)

| Item | Value |
| :--- | :--- |
| **Public MQTT WSS URL** | `wss://isems-office-cde-mq.somesolutions.xyz:443` |
| **LAN / Internal WebSockets** | `ws://10.65.51.252:9002` *(Internal TCP: `mqtt://cde-mosquitto:1883`)* |
| **Protocol Settings** | MQTT 3.1.1 / 5.0 over WebSockets, path `/`, `QoS 1`, **`keepalive = 45s`** |
| **Cedalo Management UI (HTTPS)** | `https://isems-office-cde-celado.somesolutions.xyz/` |
| **Cedalo UI Login** | `admin` / `MmcUi!7bY#3cF9qH5sL2dE` |

### MQTT Client Credentials & Topic ACLs

| Client Username | Password | Access / Topic ACL | Purpose |
| :--- | :--- | :--- | :--- |
| **`dt-power-sub`** | `DtPowerSub!2026` | **Subscribe only:** `schools/+/power/#`, `schools/+/access/#`, `signage/#` | **Digital Twin** (power, access & signage live snapshots + events) |
| **`school-power-pub`** | `PowerPub!2026` | **Publish only:** `schools/+/power/#`, `schools/+/access/#`, `signage/#` | `cde-building-api` internal publisher |
| **`cde-building-sub`** | `BuildingSub!2026` | **Subscribe only:** `schools/+/power/+/events` | `cde-building-api` internal subscriber |
| **`cde-publisher`** | `CdePub!4mT#8nW2xV9kJ6p` | **Publish only:** `cde/#` | Internal CDE / n8n publisher |
| **`client_alarms`** | `alarmpass123` | **Subscribe only:** `cde/alarms/#` | General alarms subscriber |
| **`cedalo`** | `MqAdm!9xK#2vL8pQ4zR7wN` | Dynamic Security Admin *(internal)* | Used by Cedalo UI & `mosquitto_ctrl` |

### Power & Access Control MQTT Topics

* `schools/{school_id}/power/status` — **Retained (`retain=True`)** full 8-point school power snapshot (`MOE_BOYS_SCHOOL`, `MOE_GIRLS_SCHOOL`)
* `schools/{school_id}/power/{sensor_id}/events` — Granular per-point power CloudEvents 1.0 (COV state changes only)
* `schools/{school_id}/access/status` — **Retained (`retain=True`)** latest HikCentral door status snapshot per school
* `schools/{school_id}/access/{door_id}/events` — Live PII-masked access swipe & door alarm CloudEvents (suppressed when `isHistory=1`)

---

## 3. ELK Stack & CR2 SIEM *(Internal Ops)*

| Item | Value |
| :--- | :--- |
| **Kibana UI *(Local / Host)*** | `http://127.0.0.1:5601/app/discover` *(Data View: `CDE Unified Logs` / `cde-*`)* |
| **CR2 SIEM Portal (HTTPS)** | `https://demo-siem.solution-ai.xyz/` |
| **CR2 SIEM Login** | `eric` / `Kspro123CR288` |
| **CR2 Kafka Ingest** | `demo-siem.solution-ai.xyz:9093` *(topic: `cr2.in.cde-kafka`, user: `pub.cde-kafka`, SASL_SSL / SCRAM-SHA-512)* |

*(See **[monitor-api-gw-elk-cr2.md](../monitor-api-gw-elk-cr2.md)** for ELK deployment, Kibana KQL filters, and CR2 cutover steps.)*

---

## 4. Quick Verification Commands (PowerShell)

```powershell
# 1. Test CDE REST API over Cloudflare
curl.exe -s https://isems-office-cde.somesolutions.xyz/v1/schools/power-status -H "X-API-Key: cde-building-power-key-2026"

# 2. Test Mosquitto MQ over Cloudflare WSS (Digital Twin read-only subscriber)
cd C:\Projects\cde\MQ
uv run scripts\test_pubsub.py sub --host isems-office-cde-mq.somesolutions.xyz --transport websockets --tls -u dt-power-sub -p "DtPowerSub!2026" -t "schools/+/power/#"
```

*For the full library of Power & Access reset commands, live trigger payloads, `demo_power_and_access.ps1`, and staleness watchdog toggles, see **[testing-and-reset-scripts.md](testing-and-reset-scripts.md)**.*
