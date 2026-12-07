# CDE Building Vertical — Brick Ontology, Knowledge Graph & Power Monitoring Pipeline

Implements the Building Vertical semantic layer (`ontology` + `kg`), Medallion Data Lakehouse (`raw` → `silver` → `smart_building`), Standard Webhooks CloudEvents 1.0 API, Polars/DuckDB ETL, Optergy P864 BACnet Brick enrichment, Proscalar Access Control & Fire Brick, SICC (`SOV @ 38ALT`) Video Analytics Brick + cross-vertical root-cause correlation, and Postman v2.1 test suite (24 requests).

![Common Data Environment (CDE) — Unified Multi-Vertical, Brick Ontology & Medallion Lakehouse Architecture](../presentation/2.%20CDE%20Unified%20Multi-Vertical%20Brick%20Ontology%20Architecture.png)

## Directory Structure

```text
building/
├── ontology/
│   ├── building_schema.ttl            # Brick Schema single source of truth (SCH042 Power)
│   ├── optergy_bacnet.ttl             # Phase 3A: MITEC Optergy P864 BACnet (12 points)
│   ├── proscalar_access_fire.ttl      # Phase 4: Proscalar Access & Fire (6 points + FEEDS edges)
│   ├── sicc_video_analytics.ttl       # Phase 5: SICC SOV @ 38ALT (18 cameras, 21 VA points + NVR/Power FEEDS)
│   └── brick_shacl_shapes.ttl         # Custom CDE SHACL validation constraints
├── scripts/
│   ├── validate_brick.py              # Brick built-in + CDE SHACL & disjointness validator
│   ├── sync_brick_mapping.py          # SPARQL sync -> Postgres (ontology, kg) + Silver Parquet
│   └── generate_samples.py            # Generates SCH042 seed JSONL + Gold JSON & CSV
├── db/
│   └── schema.sql                     # PostgreSQL DDL (ontology, kg, raw, silver, smart_building)
├── src/
│   ├── config.py                      # Environment configuration
│   ├── models.py                      # CloudEvents 1.0, BrickContext & Datamart Pydantic models
│   ├── security.py                    # Standard Webhooks HMAC-SHA256 raw-byte verifier
│   ├── storage.py                     # MemoryStore, PostgresStore, KG traversal & BronzeLakeWriter
│   ├── enrichment_worker.py           # <50ms Brick enrichment, Redis Streams & MQTT subscriber
│   └── api.py                         # FastAPI OpenAPI 3.1 service
├── etl/
│   ├── bronze_to_silver.py            # Polars deduplication, Brick join & quarantine routing
│   ├── silver_to_gold.py              # DuckDB/Polars hourly/daily rollups + cross-bucket downtime
│   ├── bacnet_to_smart_building.py    # Phase 3A: Optergy P864 BACnet -> Brick Gold rollups
│   ├── proscalar_to_smart_building.py # Phase 4: Proscalar Access/Fire -> Gold + Cross-Vertical KG Correlation
│   └── sicc_to_smart_building.py      # Phase 5: SICC SOV @ 38ALT VA -> Gold + Same-Zone & Power-to-CCTV Correlation
├── postman/
│   ├── CDE_Brick_Pipeline.postman_collection.json   # 24 requests (Power + BACnet + Proscalar + SICC VA)
│   ├── CDE_Local.postman_environment.json
│   └── CDE_Kong_Gateway.postman_environment.json
├── samples/
│   ├── seed_events_SCH042.jsonl
│   ├── gold_datamart_SCH042.json
│   └── gold_datamart_SCH042.csv
└── tests/
    └── test_pipeline.py               # Automated pytest suite
```

## Quickstart

```powershell
# 1. Install dependencies
uv sync --project building --extra dev --extra brick

# 2. Validate Brick ontology (.ttl) against Brick SHACL + CDE SHACL
uv run --project building python building/scripts/validate_brick.py

# 3. Sync Brick ontology to Silver Parquet (add --postgres with DATABASE_URL to sync Postgres)
uv run --project building python building/scripts/sync_brick_mapping.py

# 4. Run full automated test suite
uv run --project building pytest

# 5. Start FastAPI service locally (memory mode by default; set STORAGE_BACKEND=postgres in .env for DB)
uv run --project building uvicorn src.api:app --app-dir building --host 0.0.0.0 --port 8095 --reload
```

## Phase 2 — Live Docker, PostgreSQL, MinIO, Kong & Mosquitto Deployment

Run from `c:\Projects\cde` in PowerShell:

```powershell
# 1. Deploy cde-building-api (:8095) on cde-network wired to Postgres (:5433), MinIO (:9000) & Redis (:6380/2)
.\building\scripts\deploy_building.ps1

# 2. Provision Kong Gateway (:8088 -> cde-building-api:8095, X-API-Key: cde-building-power-key-2026)
.\apigw\scripts\setup_building_power.ps1

# 3. Provision Mosquitto Dynamic Security ACLs (schools/+/power/+/events) & enable live MQTT consumer
.\MQ\scripts\setup_building_power_acl.ps1
.\building\scripts\deploy_building.ps1 -EnableMqtt
```

Then import `building/postman/CDE_Kong_Gateway.postman_environment.json` into Postman, select **CDE Building Vertical — Kong Gateway (:8088)**, and run all 24 requests (Power, Optergy BACnet, Proscalar Access/Fire & SICC Video Analytics) through Kong into live PostgreSQL + MinIO + Redis!

## Implementation Status & Roadmap

- ✅ **Phase 1 — Core & Power Monitoring:** Brick `.ttl` + SHACL, `ontology`/`kg`/`raw`/`silver`/`smart_building` DDL, FastAPI + Standard Webhooks + Polars/DuckDB ETL.
- ✅ **Phase 2 — Live Infrastructure & Grafana BI:** Docker `cde-building-api` (`:8095`), Kong Gateway (`/v1/*`), Mosquitto Dynamic Security ACLs, Redis Streams bridge, Grafana dashboard (`cde-smart-building-datamart`).
- ✅ **Phase 3A — Optergy P864 BACnet Brick Onboarding:** `optergy_bacnet.ttl` (12 MITEC points) + `etl/bacnet_to_smart_building.py` + `smart_building.gold_bacnet_telemetry_rollups`.
- ✅ **Phase 4 — Proscalar Access Control & Fire Brick + Cross-Vertical Correlation:** `proscalar_access_fire.ttl` (6 Proscalar points + `DB-2A FEEDS` edges), `etl/proscalar_to_smart_building.py`, `GET /v1/kg/correlations`, Postman #15–#19, Grafana Panels 15–16.
- ✅ **Phase 5 — SICC Video Analytics (VA) Brick & KG Onboarding:** `sicc_video_analytics.ttl` (18 `brick:Surveillance_Camera` units, all 21 SOV 38ALT VA points + `SOV-DB-L1 -> SOV-NVR-01 -> 18 Cameras` topology; **41 sensors / 113 KG nodes / 181 KG edges total**), `etl/sicc_to_smart_building.py`, `POST /v1/sicc/events`, `GET /v1/datamart/sicc/SOV_38ALT/summary`, Kong `/v1/sicc` route, Postman #20–#24, Grafana Panels 17–18 (`12/12` pytest passing).
- 🔜 **Phase 3B — Additional BMS Disciplines *(On-Demand)*:** HVAC, Water, and Lighting `.ttl` models under `building/ontology/` as vendor hardware becomes available.

## Full End-to-End Verification Runbook

See **[VERIFICATION_GUIDE.md](file:///c:/Projects/cde/building/VERIFICATION_GUIDE.md)** for the complete step-by-step verification checklist across Brick SHACL, Kong/Postman (24 requests), Optergy BACnet, Proscalar & SICC VA → Brick ETL, PostgreSQL (`ontology`, `kg`, `raw`, `silver`, `smart_building`), MinIO Parquet inspection, Redis Streams, Mosquitto MQTT, and Grafana (`:3000/d/cde-smart-building-datamart`).
