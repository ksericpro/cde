# Objective

> **Status: Implemented & Live-Verified** under [`building/`](file:///c:/Projects/cde/building/README.md) (including Phase 2 Docker/Kong/Mosquitto wiring, MITEC Optergy P864 BACnet Brick onboarding, and Grafana dashboard `cde-smart-building-datamart`). See **[building/VERIFICATION_GUIDE.md](file:///c:/Projects/cde/building/VERIFICATION_GUIDE.md)** to verify all layers end-to-end.

Implement the **Building Vertical** Brick Ontology semantic layer, Medallion Datamart integration, and Postman API test suite (starting with the **Power Monitoring** subsystem) for our Common Data Environment (CDE), aligned with [Building_Vertical_Data_and_API_Architecture.md](file:///c:/Projects/cde/docs/Data%20Ontology/Building_Vertical_Data_and_API_Architecture.md), `Power_Monitoring_Integration_API_Spec_v0.1.pdf`, and the existing CDE infrastructure (`cde-datamart-db`, MinIO, Kong, and Mosquitto).

All new deliverables should be encapsulated under a dedicated top-level module directory (`building/`) to match the repository layout (`apigw/`, `datamart/`, `MQ/`, `n8n/`, `portal/`, `grafana/`, `elk/`).

# System Architecture & Tech Stack Context

- **Inbound Contract:** Vendor-agnostic **CloudEvents 1.0** JSON envelopes (`specversion`, `id`, `source`, `type`, `subject`, `time`, `datacontenttype`, `data`) arriving via:
  - **MQTT (Preferred Streaming):** Topic `schools/{school_id}/power/{sensor_id}/events` (QoS 1, TLS, per-client ACLs on `cde-mosquitto`).
  - **REST / Webhook:** `POST /v1/power-events` behind Kong API Gateway.
  - **Event Data Contract:** Validates full `alert_type` enum (`POWER_LOSS`, `POWER_RESTORED`, `OVERVOLTAGE`, `UNDERVOLTAGE`, `OVERLOAD`, `SENSOR_OFFLINE`), `power_status` (`ON`, `OFF`, `UNKNOWN`), RFC 3339 UTC timestamps, and `simulated` boolean flag (critical demo-safety gate so simulated events are never mistaken for live electrical alarms).
- **Security:** **Standard Webhooks** HMAC-SHA256 signature verification (`webhook-id`, `webhook-timestamp`, `webhook-signature`):
  - Secret format: `whsec_<base64_key>` (base64-decoded before HMAC).
  - Signed payload: exact raw request bytes `${webhook-id}.${webhook-timestamp}.${raw_body}`.
  - Signature header: `v1,<base64_hmac_sha256>` (supports space-delimited rotated signatures).
  - Replay protection window (`|now - webhook-timestamp| <= 300s`) and event-level idempotency via `(source, id)`.
- **Semantic Layer (`ontology` & `kg`):** **Brick Schema** (pinned release `v1.4.x` / `v1.5.0`, namespace `https://brickschema.org/schema/Brick#` + external reference namespace `ref:` `https://brickschema.org/schema/Brick/ref#`). The `.ttl` graph is the **single source of truth**, validated with `brickschema` / `rdflib` and exported via SPARQL into PostgreSQL (`ontology.brick_entity_mapping` + `kg.nodes` / `kg.edges`) and Silver dimension Parquet for fast in-flight and batch resolution.
- **Hot Path (Real-Time):** MQTT consumer (`aiomqtt` / `paho-mqtt`) and Redis Streams publisher (using a dedicated Redis DB/instance isolated from `kong-redis` WAF) for sub-second alerts to i-MOPS and live spatial updates to VIZZIO Digital Twin.
- **Cold Path (Lakehouse & Datamart):** MinIO object storage (`s3://lake-raw/building/power/` Bronze `.json.gz`/`.jsonl` → `s3://lake-curated/building/power/` Silver `.parquet` → `s3://lake-publish/building_datamart/` Gold `.parquet`) transformed via DuckDB / Polars, with Gold rollups synced to PostgreSQL (`cde-datamart-db :5433`, schemas `ontology`, `kg`, `raw`, `silver`, `smart_building`) and served via FastAPI (auto-generating **OpenAPI 3.1**).

# Deliverables & Implementation Tasks

## 1. Brick Ontology Model, Validation & Sync (`building/ontology/` & `scripts/`)

- **`ontology/building_schema.ttl`:** Define a valid, SHACL-compliant Brick Schema Turtle (`.ttl`) template modeling our sample school (`SCH042`) using proper Brick spatial/equipment relationships:
  - `brick:Site`: `SCH042` (`urn:brick:site:SCH042`)
  - `brick:Building`: `Block A` (`urn:brick:site:SCH042:building:Block_A`) linked via `brick:hasPart` from Site
  - `brick:Floor`: `Level 2` (`urn:brick:site:SCH042:floor:Level_2`) linked via `brick:hasPart` from Building
  - `brick:Room`: `Electrical Room 2-01` (`urn:brick:site:SCH042:room:Electrical_Room_2-01`) linked via `brick:hasPart` from Floor
  - `brick:Breaker_Panel`: `DB-2A` (`urn:brick:site:SCH042:equip:DB-2A`) linked to `Electrical Room 2-01` via `brick:hasLocation`
  - **Disjoint Monitoring Points** (each modeled as a distinct RDF node linked to `DB-2A` via `brick:isPointOf` to satisfy Brick's disjoint Point class constraints):
    - `brick:Power_Alarm` (electrical alert events)
    - `brick:Status` (`ON`, `OFF`, `UNKNOWN`)
    - `brick:Voltage_Sensor` (`voltage_v` measurements)
  - **External Sensor Reference Mapping:** Link `SENSOR-DB1-017` using `ref:hasExternalReference [ a ref:TimeseriesReference ; ref:hasTimeseriesId "SENSOR-DB1-017" ]` (with point-role/field metadata).
- **`scripts/validate_brick.py`:** Python validation script using `brickschema` / `rdflib` (against the pinned Brick release) to verify class names, point disjointness, SHACL shapes, and graph integrity.
- **`scripts/sync_brick_mapping.py`:** SPARQL extractor that reads `ontology/building_schema.ttl`, upserts the flattened dimensional hierarchy into `ontology.brick_entity_mapping` (PostgreSQL), syncs nodes/edges into `kg.nodes` & `kg.edges` (PostgreSQL Knowledge Graph — zero extra containers), and exports `s3://lake-curated/building/dim_brick_entities.parquet` (MinIO), keeping `.ttl` as the single source of truth.

## 2. Ontology, Knowledge Graph & Medallion PostgreSQL DDL (`building/db/schema.sql`)

Create PostgreSQL DDL aligned with `cde-datamart-db` schemas (`ontology`, `kg`, `raw`, `silver`, `smart_building`):

1. **`ontology.brick_entity_mapping`:** Versioned semantic lookup table keyed by `(school_id, sensor_id, ontology_version)` storing Brick hierarchy URIs (`brick_site_uri`, `brick_building_uri`, `brick_floor_uri`, `brick_room_uri`, `brick_equipment_uri`, `brick_equipment_class`), distinct point URIs (`alarm_point_uri`, `status_point_uri`, `voltage_point_uri`), human-readable labels (`building_name`, `level`, `room_name`, `panel_name`), and `is_active`.
2. **`kg.nodes` & `kg.edges`:** Lightweight PostgreSQL Knowledge Graph (`node_id`, `entity_category` [`Spatial`/`Asset`/`Telemetry`/`Incident`/`Task`], `entity_type`, `label`, `properties JSONB`; edges `source_id`, `relation_type` [`HAS_PART`, `LOCATED_IN`, `FEEDS`, `HAS_MEASUREMENT`, `AFFECTS_ASSET`, `ASSIGNED_TO`], `target_id`) indexed for fast `WITH RECURSIVE` multi-hop impact & root-cause traversals (zero extra containers).
3. **`raw.power_events`:** Immutable Bronze event archive storing `source`, `event_id` (`UNIQUE (source, event_id)` for idempotency), `webhook_id`, `received_at`, `s3_object_key`, `raw_payload` (`JSONB`), `is_simulated` (`BOOLEAN`), `is_quarantined` (`BOOLEAN`), and `quarantine_reason` (for unmapped sensors / DLQ without dropping raw persistence).
4. **`silver.fact_power_events`:** Curated, enriched historical event table indexed on `(school_id, event_time DESC, event_id)` for keyset/cursor pagination (`GET /v1/power-events`), storing `sensor_id`, `power_status`, `alert_type`, `severity`, `voltage_v`, `is_simulated`, and resolved Brick URIs.
5. **`silver.sensor_latest_status`:** Upserted current-state table keyed by `sensor_id` for O(1) lookups (`GET /v1/sensors/{sensor_id}/status` and `GET /v1/sensors`), tracking latest `power_status`, `alert_type`, `voltage_v`, `last_event_time`, `last_heartbeat_at`, `is_simulated`, and resolved Brick context.
6. **`smart_building.gold_building_telemetry_rollups`:** Dimensional datamart table indexed for sub-20ms queries, keyed by `(school_id, building_id, brick_equipment_uri, sensor_id, time_bucket, granularity, is_simulated)` with pivoted rollup columns (`level`, `room_name`, `brick_room_uri`, `panel_name`, `brick_class`, `total_events`, `power_loss_count`, `power_restored_count`, `avg_voltage_v`, `min_voltage_v`, `latest_power_status`, `downtime_seconds`).

## 3. In-Flight Semantic Enrichment, Hot-Path Worker & FastAPI Service (`building/src/`)

- **`src/security.py`:** Standard Webhooks HMAC-SHA256 verifier operating strictly on raw HTTP request bytes, supporting `whsec_` base64 secret decoding, `v1,<sig>` verification, and ±300s timestamp replay rejection (`401 Unauthorized`).
- **`src/enrichment_worker.py`:** Modular, non-blocking async Python enrichment service that:
  - Validates CloudEvents 1.0 payloads (including full `alert_type` enum and `data.simulated`).
  - Resolves `(school_id, data.sensor_id)` against an in-memory/Redis cache backed by `ontology.brick_entity_mapping` (`< 50ms` lookup latency, with automatic fallback to in-memory + PostgreSQL if Redis is unavailable).
  - Keeps the raw CloudEvent envelope 100% CloudEvents 1.0 compliant (no non-standard underscore/object top-level attributes) by wrapping it in an enriched internal structure: `{"event": <raw_cloudevent>, "brick_context": {"site_uri", "building_uri", "floor_uri", "room_uri", "equipment_uri", "equipment_class", "points": {"alarm_uri", "status_uri", "voltage_uri"}}}`.
  - Handles unmapped sensors gracefully by persisting Bronze (`s3://lake-raw/building/power/` + `raw.power_events`) with `is_quarantined = true` instead of dropping events.
  - Provides a configurable MQTT subscriber (`schools/{school_id}/power/{sensor_id}/events`) and Redis Streams publisher (`cde:building:power:enriched`) for real-time Hot Path alerts to i-MOPS and VIZZIO Digital Twin (routing `simulated: true` events to a demo stream/flag so production alarms are never triggered).
- **`src/api.py`:** FastAPI service exposing OpenAPI 3.1 docs plus Ingestion and Datamart Serving endpoints:
  - `POST /v1/power-events`: Verifies Standard Webhooks signature on raw body, enforces `(source, id)` idempotency (returns `200 OK` with `{"status": "duplicate", "deduplicated": true}` on duplicate delivery), archives Bronze, enriches via `enrichment_worker`, and persists Silver/latest status.
  - `GET /v1/sensors`: Lists sensors with their Brick location/equipment mappings and current status.
  - `GET /v1/sensors/{sensor_id}/status`: Returns latest power status enriched with `brick_context`.
  - `GET /v1/power-events`: Queries historical events (`school_id`, `from`, `to`, `simulated`, `limit`, `cursor`).
  - `GET /v1/datamart/schools/{school_id}/summary`: Queries `smart_building.gold_building_telemetry_rollups` (with optional `building_id`, `granularity=HOURLY|DAILY`, `include_simulated=false`) to return aggregated building/room/panel metrics. *(Also expose `/v1/datamart/buildings/{building_id}/summary` alias if needed for building-scoped callers.)*
  - `GET /v1/kg/assets/{asset_uri}/impact` & `GET /v1/kg/assets/{asset_uri}/root-cause`: Recursive SQL graph traversals over `kg.nodes` / `kg.edges` for downstream blast radius and upstream root-cause tracing.

## 4. Cold Path Lakehouse Transformation (`building/etl/`)

- **`etl/bronze_to_silver.py`:** Polars/DuckDB ETL script that reads Bronze `.json.gz` files from `s3://lake-raw/building/power/`, deduplicates on `(source, id)`, filters quarantined/malformed records into a quarantine partition, joins with the exported Brick dimensional Parquet (`s3://lake-curated/building/dim_brick_entities.parquet`), and writes partitioned Silver Parquet files (`s3://lake-curated/building/power/events/dt=YYYY-MM-DD/`).
- **`etl/silver_to_gold.py`:** Polars/DuckDB ETL script that reads Silver Parquet telemetry from MinIO, computes `HOURLY` and `DAILY` rollups partitioned by `is_simulated`, building, floor, and equipment type (including accurate `downtime_seconds` calculation across `POWER_LOSS` → `POWER_RESTORED` pairs with boundary clamping when an outage spans across hour/day buckets), writes partitioned Gold Parquet files (`s3://lake-publish/building_datamart/`), and upserts the results into PostgreSQL `smart_building.gold_building_telemetry_rollups`.

## 5. Postman Collection & Environment (`building/postman/`)

Generate an importable **Postman Collection v2.1** (`postman/CDE_Brick_Pipeline.postman_collection.json`) and **Environment** (`postman/CDE_Local.postman_environment.json`) covering:

- **Pre-request Signing Script:** Resolves any `{{variables}}` first via `pm.variables.replaceIn(...)` (or constructs the exact raw JSON body string in the script) so HMAC-SHA256 is computed over the exact transmitted wire bytes `${webhook-id}.${webhook-timestamp}.${raw_body}` using the base64-decoded `whsec_` secret, setting `webhook-id`, `webhook-timestamp`, and `webhook-signature: v1,<base64>`.
- **Requests & Automated Test Assertions:**
  1. **Ingest Power Loss Event (`POST /v1/power-events`)**: Sample `SCH042` / `SENSOR-DB1-017` event at `2026-11-30T06:30:00Z` (`power_status: "OFF"`, `alert_type: "POWER_LOSS"`, `voltage_v: 0.0`, `simulated: false`).
  2. **Ingest Power Restored Event (`POST /v1/power-events`)**: Sample recovery event at `2026-11-30T06:37:00Z` (420 seconds later; `power_status: "ON"`, `alert_type: "POWER_RESTORED"`, `voltage_v: 230.4`, `simulated: false`).
  3. **Idempotency Check (`POST /v1/power-events`)**: Re-sending the same `(source, id)` with a fresh valid signature returns `200 OK` (`deduplicated: true`) without double-counting in Silver or Gold.
  4. **Replay / Signature Rejection Check (`POST /v1/power-events`)**: Sending an expired `webhook-timestamp` (>300s old) or invalid signature returns `401 Unauthorized`.
  5. **List Sensor Inventory (`GET /v1/sensors`)**.
  6. **Query Sensor Brick Context (`GET /v1/sensors/SENSOR-DB1-017/status`)**.
  7. **Query Historical Power Events (`GET /v1/power-events?school_id=SCH042&limit=10`)**.
  8. **Query School/Building Gold Datamart (`GET /v1/datamart/schools/SCH042/summary?building_id=Block_A&granularity=HOURLY`)**.

## 6. Sample Building Seed Data, Gold Datamart Output & Tests (`building/samples/` & `tests/test_pipeline.py`)

- Generate seed mappings directly from `ontology/building_schema.ttl` for `SCH042` (`Block A`, `Level 2`, `Electrical Room 2-01`, `DB-2A`, `SENSOR-DB1-017`) and produce sample Gold Datamart artifacts:
  - **`samples/gold_datamart_SCH042.json`** matching this exact structure:
    ```json
    {
      "school_id": "SCH042",
      "building_name": "Block A",
      "brick_building_uri": "urn:brick:site:SCH042:building:Block_A",
      "time_bucket": "2026-11-30T06:00:00Z",
      "granularity": "HOURLY",
      "is_simulated": false,
      "metrics_by_equipment": [
        {
          "level": "2",
          "room_name": "Electrical Room 2-01",
          "brick_room_uri": "urn:brick:site:SCH042:room:Electrical_Room_2-01",
          "panel_name": "DB-2A",
          "brick_equipment_uri": "urn:brick:site:SCH042:equip:DB-2A",
          "brick_class": "brick:Breaker_Panel",
          "sensor_id": "SENSOR-DB1-017",
          "total_events": 2,
          "power_loss_count": 1,
          "power_restored_count": 1,
          "avg_voltage_v": 115.2,
          "min_voltage_v": 0.0,
          "latest_power_status": "ON",
          "downtime_seconds": 420
        }
      ]
    }
    ```
  - **`samples/gold_datamart_SCH042.csv`**: Flattened representation (one row per `metrics_by_equipment` entry with `school_id`, `building_name`, `brick_building_uri`, `time_bucket`, `granularity`, and `is_simulated` repeated on each row).
- **`tests/test_pipeline.py`:** Automated pytest suite covering:
  1. Brick `.ttl` SHACL & class validation + SPARQL-to-relational mapping extraction.
  2. Standard Webhooks HMAC-SHA256 verification (valid, tampered signature, expired timestamp >300s).
  3. Event deduplication on `(source, id)` and unmapped sensor quarantine (`is_quarantined = true`).
  4. `simulated: true` isolation from production rollups and live alert streams.
  5. End-to-end Bronze → Silver → Gold Polars/DuckDB ETL, including cross-hour `downtime_seconds` clamping and exact match against `samples/gold_datamart_SCH042.json` and `.csv`.
