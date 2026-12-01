# CDE Building Vertical — Phase 1 Checkpoint & Verification Guide

> **Date:** 2026-12-01  
> **Status:** Phase 1 Complete & Verified (`7/7` pytest tests passing, Brick SHACL valid, Gold JSON/CSV & Postman v2.1 generated)  
> **Module Root:** `c:\Projects\cde\building`

---

## 1. Quick Verification Checklist (5 Minutes)

Run all commands from `c:\Projects\cde` in PowerShell.

### Step A — Validate Brick Ontology & SHACL Shapes
```powershell
uv run --project building python building/scripts/validate_brick.py
```
**Expected output:**
- `Triples parsed: 53`
- `Brick classes used (9): Breaker_Panel, Building, Electrical_Equipment, Floor, Power_Alarm, Room, Site, Status, Voltage_Sensor`
- `[OK] Brick built-in SHACL validation passed.`
- `[OK] CDE custom SHACL validation passed.`
- `RESULT: VALID`

### Step B — Verify SPARQL Extraction (Ontology Mapping + KG + Parquet)
```powershell
uv run --project building python building/scripts/sync_brick_mapping.py
```
**Expected output:**
- `Extracted 1 sensor mapping(s), 10 KG node(s), 14 KG edge(s).`
- `Exported Brick dimension Parquet: ...\building\.lake\lake-curated\building\dim_brick_entities.parquet`

### Step C — Regenerate & Verify End-to-End Medallion ETL Samples (Bronze → Silver → Gold)
```powershell
uv run --project building python building/scripts/generate_samples.py
```
**Expected outputs:**
- `Bronze->Silver stats: {'raw_read': 2, 'deduplicated': 2, 'curated_written': 2, 'quarantined_written': 0}`
- `building/samples/gold_datamart_SCH042.json` (`total_events: 2`, `power_loss_count: 1`, `power_restored_count: 1`, `avg_voltage_v: 115.2`, `min_voltage_v: 0.0`, `latest_power_status: "ON"`, `downtime_seconds: 420`)
- `building/samples/gold_datamart_SCH042.csv` (1 flattened row matching the JSON)

### Step D — Run Full Automated Pytest Suite
```powershell
uv run --project building pytest -v
```
**Expected output:** `7 passed` covering:
1. Brick `.ttl` built-in SHACL + CDE custom SHACL validation
2. Disjoint Brick point violation detection (negative test)
3. SPARQL extraction for `ontology.brick_entity_mapping` and `kg.nodes` / `kg.edges`
4. Standard Webhooks HMAC-SHA256 verification (valid, rotated key, tampered body, expired timestamp > 300s)
5. Full FastAPI E2E (signed ingest, `(source, id)` deduplication, unmapped sensor quarantine + Bronze archival, `simulated: true` stream & Gold isolation, cursor pagination, Gold Datamart match, and KG impact/root-cause traversal)
6. Cold Path Bronze → Silver → Gold Polars/DuckDB ETL with cross-hour `downtime_seconds` boundary clamping
7. Sample artifacts + Postman v2.1 collection structural integrity

---

## 2. Live API & Postman Verification

### Step 1 — Start the FastAPI Server (Zero-Dependency Memory Mode)
```powershell
uv run --project building uvicorn src.api:app --app-dir building --host 0.0.0.0 --port 8095 --reload
```
- **Health check:** `http://localhost:8095/health`
- **Interactive OpenAPI 3.1 Swagger UI:** `http://localhost:8095/docs`

### Step 2 — Import & Run in Postman
1. Import **Collection:** `building/postman/CDE_Brick_Pipeline.postman_collection.json`
2. Import **Environment:** `building/postman/CDE_Local.postman_environment.json`
3. Select environment **CDE Building Vertical — Local** in Postman.
4. Click **Run Collection** (executes all 10 requests in sequence):
   - **#1 & #2 (`POST /v1/power-events`):** Signs payload dynamically in Pre-request Script → ingests `POWER_LOSS` (`06:30:00Z`, `0.0V`) and `POWER_RESTORED` (`06:37:00Z`, `230.4V`).
   - **#3 (`POST /v1/power-events`):** Replays same `(source, id)` with fresh signature → returns `200 OK` (`deduplicated: true`).
   - **#4 (`POST /v1/power-events`):** Sends expired timestamp (> 300s) → returns `401 Unauthorized`.
   - **#5 (`GET /v1/sensors`):** Lists `SENSOR-DB1-017` mapped from Brick `.ttl`.
   - **#6 (`GET /v1/sensors/SENSOR-DB1-017/status`):** Returns `ON`, `230.4V`, and full `brick_context`.
   - **#7 (`GET /v1/power-events?school_id=SCH042&limit=10`):** Returns 2 deduplicated events.
   - **#8 (`GET /v1/datamart/schools/SCH042/summary?building_id=Block_A&granularity=HOURLY`):** Matches `samples/gold_datamart_SCH042.json` (`downtime_seconds: 420`).
   - **#9 (`GET /v1/kg/assets/urn:brick:site:SCH042:equip:DB-2A/impact`):** Returns downstream `UPS-2A`.
   - **#10 (`GET /v1/kg/assets/urn:brick:site:SCH042:equip:DB-2A/root-cause`):** Returns upstream `MSB-A`.

---

## 3. Optional — Test Against Live PostgreSQL (`cde-datamart-db :5433`)

```powershell
# 1. Apply 5-schema DDL (ontology, kg, raw, silver, smart_building)
psql "postgresql://cdeadmin:cdepassword123@localhost:5433/cde_datamart" -f building/db/schema.sql

# 2. Sync Brick .ttl -> ontology.brick_entity_mapping & kg.nodes/kg.edges
$env:DATABASE_URL="postgresql://cdeadmin:cdepassword123@localhost:5433/cde_datamart"
uv run --project building python building/scripts/sync_brick_mapping.py --postgres

# 3. Copy .env.example -> .env (STORAGE_BACKEND=postgres) and start uvicorn
Copy-Item building\.env.example building\.env
uv run --project building uvicorn src.api:app --app-dir building --host 0.0.0.0 --port 8095
```

---

## 4. Where We Resume Tomorrow (Phase 2)

1. Containerize `building/` (`Dockerfile` + `docker-compose.yml` attached to `cde-network`).
2. Provision Kong API Gateway service/routes (`apigw/scripts/setup_building_power.sh`) with raw-body passthrough for HMAC verification.
3. Provision Cedalo / Mosquitto MQTT credentials & ACLs (`MQ/scripts/setup_building_power_acl.sh`) for `schools/+/power/+/events`, and test live MQTT publish → `enrichment_worker`.
4. Connect Redis Streams hot-path bridge (`cde:building:power:enriched`) → i-MOPS incident API & VIZZIO 3D Twin, plus Grafana dashboard on `smart_building.*`.
