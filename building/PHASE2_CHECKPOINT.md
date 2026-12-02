# CDE Building Vertical — Phase 2 Checkpoint (Live Infrastructure Verified)

> **Date:** 2026-12-02  
> **Status:** Phase 1 & Phase 2 Complete & Live-Verified (`Kong :8088` → `cde-building-api :8095` → `cde-datamart-db :5433`, `cde-minio :9000`, `kong-redis :6380/2`, `cde-mosquitto :1883`)  
> **Automated Tests:** `8/8` passing (`uv run --project building pytest -v`)

---

## 1. Verified Live State (PostgreSQL `cde_datamart`)

Verified via Postman Collection (all 11 requests through Kong Gateway `:8088` with `X-API-Key: cde-building-power-key-2026` + Standard Webhooks HMAC-SHA256):

| Table | Verified Rows | Description |
| :--- | :---: | :--- |
| `ontology.brick_entity_mapping` | `1` | `SCH042` / `SENSOR-DB1-017` synced from `building/ontology/building_schema.ttl` |
| `kg.nodes` | `10` | Spatial (`Site`, `Building`, `Floor`, `Room`), Assets (`MSB-A`, `DB-2A`, `UPS-2A`), Telemetry points |
| `kg.edges` | `14` | `HAS_PART`, `LOCATED_IN`, `FEEDS`, `IS_POINT_OF`, `HAS_MEASUREMENT` |
| `raw.power_events` | `2` | Immutable Bronze CloudEvents JSONB with `(source, event_id)` deduplication |
| `silver.fact_power_events` | `2` | Curated enriched events (`POWER_LOSS` `0.0V` + `POWER_RESTORED` `230.4V`) |
| `silver.sensor_latest_status` | `1` | Latest sensor state (`ON`, `230.4V`) |
| `smart_building.gold_building_telemetry_rollups` | `2` | `HOURLY` & `DAILY` rollups (`downtime_seconds = 420`, `avg_voltage_v = 115.2`) |

---

## 2. Quick Restart / Bring-Up Commands (After Reboot)

Run from `c:\Projects\cde` in PowerShell:

```powershell
# 1. Start Kong Gateway & Redis
docker compose -f apigw/docker-compose.yml up -d

# 2. Start Datamart (Postgres + MinIO) & Building API (:8095)
.\building\scripts\deploy_building.ps1 -EnableMqtt

# 3. Re-apply Kong routes (idempotent)
.\apigw\scripts\setup_building_power.ps1

# 4. (If Mosquitto restarted clean) Re-apply MQTT ACLs
docker compose -f MQ/docker-compose.yml up -d
.\MQ\scripts\setup_building_power_acl.ps1
```

### Quick Health & Live Verification
- **API Health:** `http://localhost:8095/health` | **Swagger UI:** `http://localhost:8095/docs`
- **Kong Proxy:** `http://localhost:8088` (`X-API-Key: cde-building-power-key-2026`)
- **MinIO Console:** `http://localhost:9001` (`cdeadmin` / `cdepassword123`) → `lake-raw`, `lake-curated`, `lake-publish`
- **Redis Streams (DB 2):** `docker exec kong-redis redis-cli -n 2 XLEN cde:building:power:enriched`
- **Postman:** Run `building/postman/CDE_Brick_Pipeline.postman_collection.json` with environment `CDE Building Vertical — Kong Gateway (:8088)`.

---

## 3. Next Up When Resuming

### A. Grafana BI Dashboard for `smart_building.*`
- Add a provisioned Grafana dashboard under `grafana/` querying `cde-datamart-db` (`smart_building.gold_building_telemetry_rollups`, `silver.sensor_latest_status`, `silver.fact_power_events`, and `ontology.brick_entity_mapping`):
  - Live sensor/panel status KPIs (`ON`/`OFF`, latest voltage, active outages)
  - Hourly/Daily `downtime_seconds` & event counts by School / Building / Room / Panel
  - Voltage trend time-series (`avg_voltage_v`, `min_voltage_v`)
  - Quarantined / unmapped sensor monitor (`raw.power_events WHERE is_quarantined = TRUE`)
- *(Optional)* Add a launchpad tile & health probe for `cde-building-api` (`:8095`) in `portal/`.

### B. Phase 3 — Onboard Optergy P864 / MITEC BACnet into Brick Ontology & KG
- Model the MITEC site (`Malaysia International Trade and Exhibition Centre`, Optergy P864 controller `device_id: 864077`) in Brick Schema `.ttl`:
  - **5 continuous environmental points:** `AI-101`, `AI-102`, `AV-27126`, `AI-201`, `AI-202` (Temperature, Humidity, etc. as `brick:Sensor` subclasses)
  - **7 safety/security dry-contact points:** `BI-1`..`BI-7` (as `brick:Alarm` / `brick:Status` points)
- Validate with `validate_brick.py` and sync into `ontology.brick_entity_mapping` + `kg.nodes` / `kg.edges`.
- Link existing `silver.bacnet_sensor_history` / `silver.bacnet_controllers` into `smart_building.*` rollups while keeping `mart_security.dm_bacnet_sensors` 100% backward-compatible.
- Add `FEEDS` dependencies in `kg.edges` to enable cross-vertical Building → Security root-cause queries (`GET /v1/kg/assets/{uri}/impact` & `/root-cause`).
