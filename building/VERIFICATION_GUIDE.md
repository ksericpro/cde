# CDE Building Vertical — End-to-End Verification Guide

> **Scope:** Complete verification runbook covering **Brick Ontology & SHACL**, **Kong Gateway**, **Postman (14 requests)**, **Power Monitoring (`SCH042`)**, **Optergy P864 BACnet (`OPTERGY-SDC`)**, **PostgreSQL (`ontology`, `kg`, `raw`, `silver`, `smart_building`)**, **MinIO Parquet (Bronze/Silver/Gold)**, **Redis Streams**, **Mosquitto MQTT**, and **Grafana (`:3000`)**.  
> **Run all commands from:** `c:\Projects\cde` (PowerShell)

---

## 0. Full Stack Bring-Up & Health Check

```powershell
# 1. Kong API Gateway (:8088 / :8001) & Redis (:6380)
docker compose -f apigw/docker-compose.yml up -d

# 2. Datamart PostgreSQL (:5433), MinIO (:9000/:9001) & BACnet Adapter (:8090)
docker compose -f datamart/docker-compose.yml up -d

# 3. Mosquitto MQTT (:1883 / :9002) & Cedalo UI (:8089) + Building Power ACLs
docker compose -f MQ/docker-compose.yml up -d
.\MQ\scripts\setup_building_power_acl.ps1

# 4. Grafana (:3000) & Prometheus (:9090)
docker compose -f grafana/docker-compose.yml up -d

# 5. Building Vertical API (:8095) — applies schema.sql & syncs all Brick .ttl models
.\building\scripts\deploy_building.ps1 -EnableMqtt

# 6. Provision Kong routes (:8088 -> cde-building-api:8095, raw-body passthrough)
.\apigw\scripts\setup_building_power.ps1
```

### Verify All Containers Are Up
```powershell
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
```
Expected running containers: `cde-building-api`, `cde-datamart-db`, `cde-minio`, `cde-datamart-etl`, `kong-gateway`, `kong-db`, `kong-redis`, `cde-mosquitto`, `cde-mq-ui`, `cde-grafana`, `cde-prometheus`.

---

## 1. Brick Ontology, SHACL & Automated Test Suite

```powershell
# A. Validate SCH042 Power Monitoring Brick ontology (expect: RESULT: VALID, 53 triples, 9 classes)
uv run --project building python building/scripts/validate_brick.py building/ontology/building_schema.ttl

# B. Validate MITEC Optergy P864 BACnet Brick ontology (expect: RESULT: VALID, 155 triples, 13 classes)
uv run --project building python building/scripts/validate_brick.py building/ontology/optergy_bacnet.ttl

# C. Verify multi-ontology SPARQL extraction (expect: 13 sensors, 30 KG nodes, 48 KG edges)
uv run --project building python building/scripts/sync_brick_mapping.py

# D. Run full automated test suite (expect: 10 passed)
uv run --project building pytest -v
```

---

## 2. Kong Gateway & Postman API Verification (14 Requests)

### Verify Kong Routes Registered
```powershell
(Invoke-RestMethod http://localhost:8001/services/cde-building-power-service/routes).data | Select-Object name, paths, methods
```
Expected 5 routes: `/v1/power-events`, `/v1/sensors`, `/v1/datamart`, `/v1/kg`, `/v1/etl`.

### Run Postman Collection Through Kong (`:8088`)
1. Import Collection: `building/postman/CDE_Brick_Pipeline.postman_collection.json` (14 requests)
2. Import Environment: `building/postman/CDE_Kong_Gateway.postman_environment.json`
3. Select environment **`CDE Building Vertical — Kong Gateway (:8088)`** (`X-API-Key: cde-building-power-key-2026`).
4. Click **Run Collection** and confirm all 14 pass:

| # | Request | Expected Result |
| :-: | :--- | :--- |
| 1 | `POST /v1/power-events` (Power Loss, `0.0V`) | `200 OK`, `brick_context.equipment_class: "brick:Breaker_Panel"` |
| 2 | `POST /v1/power-events` (Power Restored, `230.4V`) | `200 OK`, `room_uri: "...:Electrical_Room_2-01"` |
| 3 | `POST /v1/power-events` (Duplicate `(source, id)`) | `200 OK`, `status: "duplicate"`, `deduplicated: true` |
| 4 | `POST /v1/power-events` (Expired timestamp > 300s) | `401 Unauthorized` (replay rejected) |
| 5 | `GET /v1/sensors?school_id=SCH042` | `200 OK`, `count: 1` (`SENSOR-DB1-017`) |
| 6 | `GET /v1/sensors/SENSOR-DB1-017/status` | `200 OK`, `power_status: "ON"`, `voltage_v: 230.4`, full `brick_context` |
| 7 | `GET /v1/power-events?school_id=SCH042&limit=10` | `200 OK`, `count: 2` (no double-counting) |
| 8 | `GET /v1/datamart/schools/SCH042/summary` | `200 OK`, `avg_voltage_v: 115.2`, `downtime_seconds: 420` |
| 9 | `GET /v1/kg/assets/.../DB-2A/impact` | `200 OK`, downstream `UPS-2A` |
| 10 | `GET /v1/kg/assets/.../DB-2A/root-cause` | `200 OK`, upstream `MSB-A` |
| 11 | `POST /v1/etl/run` | `200 OK`, writes Silver & Gold Parquet to MinIO |
| 12 | `GET /v1/sensors?school_id=OPTERGY-SDC` | `200 OK`, `count: 12` (`AI-101`..`BI-7`) |
| 13 | `GET /v1/kg/assets/.../P864-864077/impact` | `200 OK`, `impacted_count: 3` (`BW-INT-M`, `BG-1000-M`, `WD3-DryContacts`) |
| 14 | `POST /v1/etl/run-bacnet` | `200 OK`, enriches `silver.bacnet_sensor_history` into `smart_building` Gold |

---

## 3. Optergy P864 BACnet → Brick End-to-End Verification

Proves Optergy's inbound BACnet API stays **100% unchanged** while its telemetry is enriched with Brick classes/URIs in `smart_building`:

```powershell
# 1. Push sample Optergy BACnet payload (AI-101 23.45 °C + BI-1 WD3 Water Leak Alarm)
curl.exe -i -X POST "http://localhost:8090/api/v1/bacnet/telemetry" `
  -H "Content-Type: application/json" `
  --data-binary "@apigw/scripts/fixtures/bacnet_telemetry.json"

# 2. Wait 2s for async BACnet adapter queue, then run Brick enrichment ETL via Kong (:8088)
Start-Sleep -Seconds 2
Invoke-RestMethod -Method Post `
  -Uri "http://localhost:8088/v1/etl/run-bacnet" `
  -Headers @{ "X-API-Key" = "cde-building-power-key-2026" }

# 3. Query Brick-enriched Optergy Gold Datamart via Kong (:8088)
Invoke-RestMethod `
  -Uri "http://localhost:8088/v1/datamart/bacnet/OPTERGY-SDC/summary?granularity=HOURLY" `
  -Headers @{ "X-API-Key" = "cde-building-power-key-2026" } | ConvertTo-Json -Depth 6
```
**Expected:** `AI-101` has `brick_point_class: "brick:Air_Temperature_Sensor"` (`23.45 °C`) and `BI-1` has `brick_point_class: "brick:Water_Alarm"` (`Water Detected`, `alarm_count: 1`, `latest_severity: "alarm"`).

---

## 4. PostgreSQL Verification (`cde-datamart-db :5433`)

### A. Row Counts Across All 8 Building / Ontology / KG Tables
```powershell
@"
SELECT 'ontology.brick_entity_mapping' AS tbl, COUNT(*) FROM ontology.brick_entity_mapping
UNION ALL SELECT 'kg.nodes', COUNT(*) FROM kg.nodes
UNION ALL SELECT 'kg.edges', COUNT(*) FROM kg.edges
UNION ALL SELECT 'raw.power_events', COUNT(*) FROM raw.power_events
UNION ALL SELECT 'silver.fact_power_events', COUNT(*) FROM silver.fact_power_events
UNION ALL SELECT 'silver.sensor_latest_status', COUNT(*) FROM silver.sensor_latest_status
UNION ALL SELECT 'smart_building.gold_building_telemetry_rollups', COUNT(*) FROM smart_building.gold_building_telemetry_rollups
UNION ALL SELECT 'smart_building.gold_bacnet_telemetry_rollups', COUNT(*) FROM smart_building.gold_bacnet_telemetry_rollups;
"@ | docker exec -i cde-datamart-db psql -U cdeadmin -d cde_datamart
```
**Expected baseline counts:** `ontology.brick_entity_mapping = 13`, `kg.nodes = 30`, `kg.edges = 48`, `raw.power_events >= 2`, `silver.fact_power_events >= 2`, `silver.sensor_latest_status = 1`, `gold_building_telemetry_rollups >= 2`, `gold_bacnet_telemetry_rollups >= 4`.

### B. Inspect Optergy BACnet Brick Mappings & Gold Rollups
```powershell
# All 12 Optergy BACnet points mapped to Brick classes & URIs
docker exec cde-datamart-db psql -U cdeadmin -d cde_datamart -c "SELECT sensor_id, bacnet_object_id, subsystem, primary_point_class, brick_equipment_uri FROM ontology.brick_entity_mapping WHERE school_id = 'OPTERGY-SDC' ORDER BY sensor_id;"

# Optergy BACnet Brick-enriched Gold rollups
docker exec cde-datamart-db psql -U cdeadmin -d cde_datamart -c "SELECT granularity, sensor_id, brick_point_class, avg_value, latest_display_text, alarm_count, latest_severity FROM smart_building.gold_bacnet_telemetry_rollups ORDER BY granularity, sensor_id;"
```

---

## 5. MinIO Medallion Lakehouse Verification (`http://localhost:9001`)

Login to MinIO Console (`cdeadmin` / `cdepassword123`):
- **Bronze (`lake-raw`):** Raw unmodified `.json.gz` (intentionally no Brick yet):
  - `building/power/dt=2026-11-30/*.json.gz`
  - `bacnet/telemetry/dt=.../*.json.gz`
- **Silver (`lake-curated`):** Brick starts here:
  - `building/dim_brick_entities.parquet` (13 Brick sensor mappings)
  - `building/power/events/dt=2026-11-30/events.parquet`
- **Gold (`lake-publish`):** Brick-enriched Gold Parquet:
  - `building_datamart/granularity=HOURLY/school_id=SCH042/rollups.parquet`
  - `building_datamart/subsystem=bacnet/granularity=HOURLY/site_code=OPTERGY-SDC/rollups.parquet`

### Inspect Brick Columns Inside MinIO Parquet Files Directly
Since `.parquet` files are binary, run these commands to read them live from MinIO (`cde-minio:9000`) and print their Brick columns:

```powershell
# 1. Silver Brick Dimension Table (13 sensors: SCH042 + 12 Optergy BACnet)
docker exec cde-building-api uv run python -c "from etl.lake_io import LakeIO; lake = LakeIO(minio_enabled=True, endpoint='http://cde-minio:9000'); print(lake.read_parquet('lake-curated', 'building/dim_brick_entities.parquet').select(['school_id','sensor_id','subsystem','brick_equipment_class','primary_point_class','brick_equipment_uri']))"

# 2. Gold Optergy BACnet Rollups (brick:Air_Temperature_Sensor, brick:Water_Alarm & URIs)
docker exec cde-building-api uv run python -c "from etl.lake_io import LakeIO; lake = LakeIO(minio_enabled=True, endpoint='http://cde-minio:9000'); print(lake.read_parquet('lake-publish', 'building_datamart/subsystem=bacnet/granularity=HOURLY/site_code=OPTERGY-SDC/rollups.parquet').select(['sensor_id','brick_point_class','brick_point_uri','avg_value','alarm_count','latest_severity']))"

# 3. Gold SCH042 Power Rollups (brick:Breaker_Panel, URIs & downtime_seconds)
docker exec cde-building-api uv run python -c "from etl.lake_io import LakeIO; lake = LakeIO(minio_enabled=True, endpoint='http://cde-minio:9000'); print(lake.read_parquet('lake-publish', 'building_datamart/granularity=HOURLY/school_id=SCH042/rollups.parquet').select(['sensor_id','brick_class','brick_equipment_uri','total_events','downtime_seconds']))"
```

---

## 6. Live Redis Streams & Mosquitto MQTT Verification

### A. Check Hot-Path Redis Streams (DB 2 on `kong-redis`)
```powershell
docker exec kong-redis redis-cli -n 2 XLEN cde:building:power:enriched
docker exec kong-redis redis-cli -n 2 XRANGE cde:building:power:enriched - + COUNT 2
```

### B. Publish a Live Simulated CloudEvent via Mosquitto MQTT
```powershell
$mqttPayload = '{"specversion":"1.0","id":"evt-mqtt-0001","source":"//iot-platform/schools/SCH042","type":"sg.cde.power.alert.raised.v1","subject":"SENSOR-DB1-017","time":"2026-12-02T07:00:00Z","datacontenttype":"application/json","data":{"sensor_id":"SENSOR-DB1-017","school_id":"SCH042","power_status":"OFF","alert_type":"POWER_LOSS","severity":"HIGH","measurements":{"voltage_v":0.0},"simulated":true}}'

docker exec cde-mosquitto mosquitto_pub -h localhost -p 1883 -u school-power-pub -P "PowerPub!2026" -q 1 -t "schools/SCH042/power/SENSOR-DB1-017/events" -m $mqttPayload

# Verify it routed to the isolated simulated Redis stream and persisted in Postgres with is_simulated=true
docker exec kong-redis redis-cli -n 2 XLEN cde:building:power:simulated
docker exec cde-datamart-db psql -U cdeadmin -d cde_datamart -c "SELECT event_id, sensor_id, alert_type, is_simulated FROM silver.fact_power_events ORDER BY received_at DESC LIMIT 5;"
```

---

## 7. Grafana BI Dashboard Verification (`http://localhost:3000`)

Open **`http://localhost:3000/d/cde-smart-building-datamart`** (`admin` / `cdepassword123`) and verify all 4 sections:

1. **Top KPI Bar (6 cards):**
   - **Brick-Mapped Sensors:** `13`
   - **Knowledge Graph Nodes:** `30`
   - **Power Loss Events (Live):** `1`
   - **Total Power Downtime:** `420 s` (red threshold)
   - **Optergy BACnet Alarms:** `1` (red threshold after Step 3)
   - **Quarantined Sensors (DLQ):** `0` (green)
2. **Power Monitoring Section (`SCH042`):**
   - Live Electrical Panel Status shows `DB-2A` / `SENSOR-DB1-017` (`ON` green, `230.4 V`, `brick:Breaker_Panel`).
   - Gold Power Datamart Rollups shows `HOURLY` & `DAILY` rows (`downtime_seconds = 420`, `avg_voltage_v = 115.2`).
   - Voltage Telemetry graph and Power Event History table populated.
3. **Optergy P864 BACnet Section (`OPTERGY-SDC`):**
   - Optergy Gold Rollups table shows `AI-101` (`brick:Air_Temperature_Sensor`, `NORMAL`) and `BI-1` (`brick:Water_Alarm`, red `ALARM`).
   - Horizontal bar chart breaks down all 13 sensors by Brick Ontology class (`Alarm`, `Air_Temperature_Sensor`, `Relative_Humidity_Sensor`, `Power_Alarm`, `Air_Quality_Sensor`, `Motion_Sensor`, `Water_Alarm`).
4. **Brick Ontology Registry & Knowledge Graph Section:**
   - Registry table lists all 13 sensors (`SCH042` + `OPTERGY-SDC`) with `bacnet_object_id` and Brick classes.
   - Knowledge Graph table lists `FEEDS`, `LOCATED_IN`, `HAS_PART`, and `HAS_MEASUREMENT` relationships across both sites.
