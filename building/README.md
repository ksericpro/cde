# CDE Building Vertical — Brick Ontology, Knowledge Graph & Power Monitoring Pipeline

Implements the Building Vertical semantic layer (`ontology` + `kg`), Medallion Data Lakehouse (`raw` → `silver` → `smart_building`), Standard Webhooks CloudEvents 1.0 API, Polars/DuckDB ETL, and Postman v2.1 test suite.

## Directory Structure

```text
building/
├── ontology/
│   ├── building_schema.ttl            # Brick Schema single source of truth (SCH042)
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
│   └── silver_to_gold.py              # DuckDB/Polars hourly/daily rollups + cross-bucket downtime
├── postman/
│   ├── CDE_Brick_Pipeline.postman_collection.json
│   └── CDE_Local.postman_environment.json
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

## Applying PostgreSQL DDL (`cde-datamart-db :5433`)

```powershell
psql "postgresql://cdeadmin:cdepassword123@localhost:5433/cde_datamart" -f building/db/schema.sql
$env:DATABASE_URL="postgresql://cdeadmin:cdepassword123@localhost:5433/cde_datamart"
uv run --project building python building/scripts/sync_brick_mapping.py --postgres
```
