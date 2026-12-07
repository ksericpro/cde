# CDE Building Vertical — Data Organization, Ontology & API Architecture

> **Purpose:** Define how Building Management System (BMS / MEP) data — starting with **Power Monitoring** and expanding to **HVAC, Environmental/BACnet, Lighting, and Water** — is modeled, ingested, stored, and exposed through APIs within the Common Data Environment (CDE), aligned with Brick Schema, CloudEvents 1.0, the **CDE Ontology & Knowledge Graph (`ontology` / `kg`)**, and the existing CDE stack (`Kong`, `Mosquitto`, `MinIO`, `PostgreSQL`, `Redis`, `i-MOPS`, `VIZZIO Digital Twin`).

![Common Data Environment (CDE) — Unified Multi-Vertical, Brick Ontology & Medallion Lakehouse Architecture](../../presentation/2.%20CDE%20Unified%20Multi-Vertical%20Brick%20Ontology%20Architecture.png)

---

## 1. Platform Verticals & Cross-Vertical Intelligence

CDE organizes operational domains into **Verticals** backed by a shared **Medallion Lakehouse**, **Ontology (`ontology`)**, and **Knowledge Graph (`kg`)**:

| Vertical | Subsystems / Sources | Semantic Standard | Gold Schema (`cde-datamart-db`) | MinIO Publish Path |
| :--- | :--- | :--- | :--- | :--- |
| **Security** *(Production)* | VA Cameras (SICC/DORS), Proscalar Access & Fire, i-MOPS Incidents | CDE Canonical Entities (`Spatial`, `Asset`, `Incident`, `Task`) in `kg` | `mart_security.*` | `s3://lake-publish/mart_security/` |
| **Building** *(This Architecture)* | **Power / Electrical** *(Phase 1)*, BACnet Environmental (MITEC), HVAC, Lighting, Water | **Brick Schema** (`Site → Building → Floor → Room → Equipment → Points`) in `ontology` & `kg` | `smart_building.*` | `s3://lake-publish/building_datamart/` |

### Cross-Vertical Value (`ontology`, `kg` & `dat-shift AI`)
Because **Building** and **Security** assets share the same `Spatial` (`Site / Building / Floor / Room`) and `Asset` dependency graph (`FEEDS`, `HAS_PART`, `LOCATED_IN`) inside the CDE Knowledge Graph (`kg`), a Building-vertical electrical event (e.g., `POWER_LOSS` on `Breaker_Panel DB-2A`) can be correlated as the upstream root cause when Security-vertical devices (PoE switches, CCTV cameras, access controllers) on that circuit go offline.

---

## 2. How BMS Data Is Organized (Raw OT vs. Semantic CDE Model)

### 2.1 Raw BMS / OT Hardware View (Controller-Centric)
Field BMS protocols (BACnet/IP, Modbus, Niagara, Optergy) organize data around **controllers and physical I/O wires**, not business meaning:

```text
BACnet / OT Gateway (e.g. zaarr-bacnet-gw-01)
 └── Field Controller (e.g. Optergy P864, device_id: 864077)
      ├── AI (Analog Input)      → Continuous readings (Temp, Humidity, Voltage, kW)
      ├── AO (Analog Output)     → Variable control outputs (Valve %, Fan Speed %)
      ├── BI (Binary Input)      → Dry contacts / ON-OFF states & alarms (Breaker Trip, Door Open)
      ├── BO (Binary Output)     → ON/OFF commands (Start/Stop Pump, Lighting Relay)
      └── AV / BV / MSV (Values) → Virtual setpoints, schedules, modes (OFF / AUTO / MANUAL)
```

Raw point names (e.g., `AI-101`, `BI-1`, `SENSOR-DB1-017`) are vendor-specific and lack spatial context or upstream/downstream dependency awareness.

### 2.2 Semantic Building Model in CDE (Brick Schema — 4 Layers)
CDE decouples raw vendor IDs from building semantics using **Brick Schema (`v1.4.x` / `v1.5.0`)**:

1. **Spatial Hierarchy (`brick:hasPart` / `brick:isPartOf`):**
   `brick:Site (SCH042)` → `brick:Building (Block A)` → `brick:Floor (Level 2)` → `brick:Room (Electrical Room 2-01)`
2. **Building Disciplines / Systems:**
   - **Electrical / Power:** Transformers, Main Switchboards (MSB), Breaker Panels (`DB-2A`), UPS, Meters, Generators
   - **HVAC:** Chillers, Cooling Towers, AHUs, FCUs, VAVs
   - **Lighting:** Lighting Panels, DALI Zones, Occupancy Sensors
   - **Plumbing / Water:** Booster Pumps, Tanks, Water Meters, Leak Detectors
   - **Environmental / Safety:** Temperature, Humidity, CO₂, Differential Pressure, Dry-Contact Alarms
3. **Equipment & Dependency Topology:**
   - Placement (`brick:hasLocation`): `DB-2A brick:hasLocation Electrical_Room_2-01`
   - Composition (`brick:hasPart`): `AHU-01 brick:hasPart Supply_Fan_01`
   - Flow / Supply (`brick:feeds`): `MSB-01 brick:feeds DB-2A` → `DB-2A brick:feeds PoE_Switch_L2`
4. **Disjoint Semantic Point Roles (`brick:isPointOf` + `ref:TimeseriesReference`):**
   Brick separates points into 6 disjoint classes (one RDF node cannot hold two disjoint point classes):
   - **Sensor:** Continuous measurement (`brick:Voltage_Sensor`, `brick:Temperature_Sensor`)
   - **Status:** Operational state (`brick:Status` → `ON`, `OFF`, `UNKNOWN`)
   - **Alarm:** Fault/alert condition (`brick:Power_Alarm`, `brick:High_Temperature_Alarm`)
   - **Setpoint:** Control target (`brick:Temperature_Setpoint`)
   - **Command:** Control action (`brick:Start_Stop_Command`)
   - **Parameter:** Configuration/threshold

External vendor IDs (`SENSOR-DB1-017`, `AI-101`) are bound to Brick points via `ref:hasExternalReference [ a ref:TimeseriesReference ; ref:hasTimeseriesId "<id>" ]`. **Vendors never need to understand Brick** — CDE resolves raw IDs into Brick context during ingestion and ETL.

### 2.3 Four Storage Patterns by Data Velocity

| Data Category | Examples | Update Pattern | CDE Storage Layer |
| :--- | :--- | :--- | :--- |
| **1. Static Asset & Spatial Metadata** | Buildings, floors, rooms, panels, sensor mappings | Rare (commissioning / renovation) | Brick `.ttl` → `ontology.brick_entity_mapping` + `kg.nodes`/`kg.edges` + `s3://lake-curated/building/dim_brick_entities.parquet` |
| **2. Continuous Time-Series (Trend Logs)** | Voltage, kW/kWh, temp, humidity (`AI` / `AV`) | Periodic (1–15 min polling/stream) | Bronze `.json.gz` → Silver `.parquet` + `silver.fact_*` / `silver.bacnet_sensor_history` |
| **3. Events & Alarms (COV — Change of Value)** | `POWER_LOSS`, `POWER_RESTORED`, `OVERLOAD`, `SENSOR_OFFLINE` | Instant / irregular push | CloudEvents over MQTT/Webhook → Hot Path (Redis Streams / i-MOPS / Twin) + `silver.fact_power_events` |
| **4. Analytical Rollups (Gold KPIs)** | Hourly/daily downtime, voltage stats, fault counts, energy KPIs | Scheduled hourly / daily ETL | `smart_building.*` (PostgreSQL) + `s3://lake-publish/building_datamart/` (Parquet / JSON / CSV) |

---

## 3. End-to-End Ingestion Architecture (Reusing Existing CDE Infrastructure)

Building data is onboarded in two phases: **Topology Sync** (static metadata) and **Live Telemetry/Event Ingestion** (runtime).

### 3.1 Static Topology Onboarding (Single Source of Truth)
1. Author or generate `building/ontology/building_schema.ttl` (from BIM/IFC, BMS point schedules, or commissioning sheets).
2. Run `scripts/validate_brick.py` to validate Brick classes, point disjointness, and SHACL shapes.
3. Run `scripts/sync_brick_mapping.py` (SPARQL extraction) to upsert `ontology.brick_entity_mapping` and `kg.nodes` / `kg.edges` in PostgreSQL, and export `dim_brick_entities.parquet` to MinIO.

### 3.2 Integration Bus Architecture & Runtime Ingestion Channels
At the CDE Integration Bus level (Tier 2), ingestion and distribution are cleanly separated into **three layers**:

1. **Ingress Channels (Edge / Perimeter Adapters):** Transport adapters that decouple CDE from how each vendor transmits data — **MQTT** (`cde-mosquitto`), **Webhook & REST** (`kong-gateway` → FastAPI), and **Batch File Drops** (`cde-minio`).
2. **Canonical Normalization & Enrichment (Bus Contract):** Validates authentication/HMAC signatures, deduplicates on `(source, id)`, normalizes all payloads into **CloudEvents 1.0**, and enriches them with **CDE Ontology & Knowledge Graph** (`Brick` + `kg`) context.
3. **Internal Event Bus Backbone (Fan-Out):** **Redis Streams** (current CDE) — or **Kafka** at smart-park scale — distributes enriched events independently to **Hot Path** consumers (i-MOPS alerts, VIZZIO 3D Twin, `dat-shift AI`) and **Cold Path** storage (MinIO Bronze/Silver/Gold + PostgreSQL Data Marts).

All runtime channels feed a **single shared CloudEvents 1.0 handler** (`process_building_event()`), so the pipeline works seamlessly regardless of which transport a vendor confirms:

| Option | Existing CDE Component Reused | Protocol & Endpoint / Topic | Role |
| :--- | :--- | :--- | :--- |
| **A. MQTT (Preferred)** | `cde-mosquitto` (`:1883` TCP, `:9002` WS, Cloudflare WSS) + Cedalo UI (`:8089`) | Topic: `schools/{school_id}/power/{sensor_id}/events` (QoS 1, TLS, per-client ACL) | Primary real-time IoT streaming ingestion |
| **B. Webhook (Push)** | `kong-gateway` (`:8088` / `:8443`) + `kong-redis` WAF → FastAPI | `POST /v1/power-events` signed with Standard Webhooks HMAC-SHA256 | Vendor cloud push & Postman/API verification |
| **C. REST Pull** | `n8n` (`:5678`) or poller / downstream clients → FastAPI | `GET /v1/power-events`, `GET /v1/sensors`, `GET /v1/sensors/{id}/status` | Historical backfill, replay & inventory sync |
| **D. Batch File (Fallback)** | `cde-minio` (`:9000` / `:9001`) | `.jsonl` / `.json.gz` dropped to `s3://lake-raw/building/power/` | Fallback for offline sites or bulk backfills |

### 3.3 End-to-End Flow

```text
[Building Sensors / BMS Gateways / Vendor IoT Platforms]
       │
       ├──► Option A: MQTT (cde-mosquitto :1883 / WSS) ───────────────┐
       ├──► Option B: Webhook (Kong :8088/:8443 → POST /v1/power-events)┤
       └──► Option D: Batch (.jsonl → MinIO s3://lake-raw/building/) ───┼──► [Cold ETL]
                                                                        ▼
                                         [1. Verify, Validate & Deduplicate]
                                         • Kong: TLS, WAF, Rate Limit, API Key / OAuth2
                                         • FastAPI: Standard Webhooks HMAC on raw bytes (±300s replay check)
                                         • Pydantic: CloudEvents 1.0 + alert_type enum + simulated flag
                                         • Idempotency: UNIQUE (source, event_id) → 200 OK if duplicate
                                                                        │
                                                                        ▼
                                         [2. Bronze Persistence (Immutable Raw)]
                                         • MinIO: s3://lake-raw/building/power/dt=YYYY-MM-DD/*.json.gz
                                         • Postgres: raw.power_events (JSONB + is_quarantined flag)
                                         (Unmapped sensors are quarantined — raw data is never dropped)
                                                                        │
                                                                        ▼
                                         [3. In-Flight Brick Enrichment (< 50ms)]
                                         • Resolve (school_id, sensor_id) via Memory/Redis cache
                                           backed by ontology.brick_entity_mapping
                                         • Wrap raw CloudEvent intact + brick_context metadata
                                                                        │
                   ┌────────────────────────────────────────────────────┴────────────────────────────────────────────────────┐
                   ▼ (Hot Path — Real-Time)                                                                                  ▼ (Cold Path — Medallion Lakehouse)
   [4a. Operational State & Alert Streams]                                                                   [4b. DuckDB / Polars Batch ETL]
   • Upsert silver.sensor_latest_status                                                                      • bronze_to_silver.py → s3://lake-curated/building/power/
   • Insert silver.fact_power_events                                                                         • silver_to_gold.py   → s3://lake-publish/building_datamart/
   • Publish Redis Streams (cde:building:power:enriched)                                                       + upsert PG smart_building.gold_building_telemetry_rollups
     → i-MOPS Alerts & VIZZIO 3D Twin                                                                          → FastAPI Datamart API & Grafana Dashboards
     (isolated to demo channel when simulated: true)                                                           (segmented/excluded by is_simulated flag)
```

---

## 4. Data Organization Blueprint

### 4.1 MinIO Object Storage (`cde-minio :9000`)
```text
s3://lake-raw/                                         # ZONE 1: BRONZE (Immutable Raw)
├── imops/dt=YYYY-MM-DD/*.json.gz                      #   Security vertical (existing)
├── bacnet/telemetry/dt=YYYY-MM-DD/*.json.gz           #   MITEC BACnet (existing)
└── building/
    └── power/dt=YYYY-MM-DD/*.json.gz (or *.jsonl)     #   Building vertical — Power

s3://lake-curated/                                     # ZONE 2: SILVER (Cleaned Parquet)
├── security/dt=YYYY-MM-DD/*.json                      #   Security vertical (existing)
└── building/
    ├── dim_brick_entities.parquet                     #   Exported from Brick .ttl via SPARQL
    └── power/
        ├── events/dt=YYYY-MM-DD/*.parquet             #   Deduplicated, Brick-enriched events
        └── quarantine/dt=YYYY-MM-DD/*.parquet         #   Unmapped sensor DLQ

s3://lake-publish/                                     # ZONE 3: GOLD (Published Marts)
├── mart_security/*.json & *.csv                       #   Security vertical (existing)
└── building_datamart/                                 #   Building vertical (Power + future MEP)
    └── granularity=HOURLY|DAILY/school_id=.../*.parquet
```

### 4.2 PostgreSQL Medallion, Ontology & Knowledge Graph Schemas (`cde-datamart-db :5433`, DB `cde_datamart`)

To keep infrastructure lightweight (**zero extra containers**), both the **Ontology (`ontology`)** lookup tables and the **Knowledge Graph (`kg`)** live directly inside the existing PostgreSQL 16 instance (traversed via `WITH RECURSIVE` CTEs, with an optional future upgrade path to Apache AGE or Neo4j at smart-park scale):

| Schema | Tables (Building Vertical, Ontology & KG) | Purpose |
| :--- | :--- | :--- |
| **`ontology`** | `ontology.brick_entity_mapping` | Versioned semantic mapping from vendor `(school_id, sensor_id)` to Brick hierarchy URIs (`Site`, `Building`, `Floor`, `Room`, `Equipment`) and disjoint point URIs (`alarm`, `status`, `voltage`). |
| **`kg`** | `kg.nodes`<br>`kg.edges` | Cross-vertical Knowledge Graph (`Spatial`, `Asset`, `Telemetry`, `Incident`, `Task` nodes + `HAS_PART`, `LOCATED_IN`, `FEEDS`, `HAS_MEASUREMENT`, `AFFECTS_ASSET`, `ASSIGNED_TO` edges) synced from Brick `.ttl` and `silver.*` for multi-hop root-cause & blast-radius queries. |
| **`raw`** | `raw.power_events` | Immutable raw CloudEvents JSONB, `(source, event_id)` unique constraint for idempotency, `is_simulated`, `is_quarantined`, Bronze S3 key. |
| **`silver`** | `silver.fact_power_events`<br>`silver.sensor_latest_status` | Indexed historical events for cursor queries, and O(1) latest sensor status + heartbeat tracking. |
| **`smart_building`** | `smart_building.gold_building_telemetry_rollups`<br>`smart_building.gold_bacnet_telemetry_rollups` | Sub-20ms Building-vertical Gold datamarts: Power rollups (`downtime_seconds`, voltage stats, event counts) and Brick-enriched Optergy P864 BACnet rollups (`avg`/`min`/`max` values, alarm counts, Brick point classes). |

*(Existing MITEC BACnet tables in `silver.bacnet_*` and `mart_security.dm_bacnet_sensors` stay 100% untouched for backward compatibility while feeding into `smart_building.gold_bacnet_telemetry_rollups` via `ontology.brick_entity_mapping`.)*

### 4.3 Repository Module Layout
Encapsulate the Building vertical service cleanly alongside existing top-level services (`apigw/`, `datamart/`, `MQ/`, `n8n/`, `portal/`, `grafana/`, `elk/`):

```text
building/
├── ontology/          # building_schema.ttl (Brick single source of truth)
├── scripts/           # validate_brick.py, sync_brick_mapping.py
├── db/                # schema.sql (ontology, kg, raw, silver, smart_building DDL)
├── src/               # security.py, enrichment_worker.py, api.py
├── etl/               # bronze_to_silver.py, silver_to_gold.py
├── postman/           # CDE_Brick_Pipeline.postman_collection.json & Local environment
├── samples/           # gold_datamart_SCH042.json & gold_datamart_SCH042.csv
└── tests/             # test_pipeline.py
```

---

## 5. API Organization Blueprint (Kong + FastAPI OpenAPI 3.1)

### 5.1 Perimeter vs. Application Responsibility
- **Kong API Gateway (`:8088` / `:8443`):** TLS termination, WAF burst protection (`kong-redis`), rate limiting, perimeter auth (API Key / OAuth2 / mTLS), access logging. **Must pass request bodies unmodified** so Standard Webhooks HMAC verification succeeds.
- **FastAPI Service (`building/src/api.py`):** OpenAPI 3.1 contract, Standard Webhooks raw-body HMAC verification & replay protection, CloudEvents validation, Brick enrichment, and Gold datamart serving.

### 5.2 Endpoint Catalog (Aligned with `Power_Monitoring_Integration_API_Spec_v0.1.pdf`)

| Category | Method & Path | Purpose |
| :--- | :--- | :--- |
| **Ingestion (Write)** | `POST /v1/power-events` | Ingest signed CloudEvents 1.0 power event; idempotent on `(source, id)` (`200 OK` deduplicated); `401` on invalid/expired signature. |
| **Inventory & Live State** | `GET /v1/sensors` | List registered building sensors with their Brick spatial/equipment hierarchy and latest status. |
| **Inventory & Live State** | `GET /v1/sensors/{sensor_id}/status` | Get latest status, voltage, alert state, and `brick_context` for one sensor. |
| **Historical Telemetry** | `GET /v1/power-events` | Cursor-paginated event history (`school_id`, `from`, `to`, `simulated`, `limit`, `cursor`). |
| **Gold Datamart (Power)** | `GET /v1/datamart/schools/{school_id}/summary` | Aggregated Building/Room/Panel power metrics from `smart_building.gold_building_telemetry_rollups` (`building_id`, `granularity=HOURLY\|DAILY`, `include_simulated=false`). *(Alias: `GET /v1/datamart/buildings/{building_id}/summary`)* |
| **Gold Datamart (BACnet)** | `GET /v1/datamart/bacnet/{site_code}/summary` | Brick-enriched Optergy P864 BACnet environmental & safety rollups from `smart_building.gold_bacnet_telemetry_rollups` (`granularity=HOURLY\|DAILY`). |
| **Proscalar Ingestion & Gold** | `POST /v1/proscalar/events`<br>`GET /v1/datamart/proscalar/{school_id}/summary` | Additive Brick-enriched Proscalar Access Control & Fire event ingestion (`raw.proscalar_events` / `silver.fact_proscalar_events`) and Gold rollups (`smart_building.gold_proscalar_telemetry_rollups`). |
| **SICC VA Ingestion & Gold** | `POST /v1/sicc/events`<br>`GET /v1/datamart/sicc/{site_code}/summary` | Additive Brick-enriched SICC (`SOV @ 38ALT`) Video Analytics ingestion (`raw.sicc_va_events` / `silver.fact_sicc_va_events`) and Gold rollups (`smart_building.gold_sicc_va_rollups`). |
| **Lakehouse ETL Triggers** | `POST /v1/etl/run`<br>`POST /v1/etl/run-bacnet`<br>`POST /v1/etl/run-proscalar`<br>`POST /v1/etl/run-sicc` | On-demand Medallion ETL (Power, Optergy BACnet, Proscalar, and SICC VA Brick→Gold + Cross-Vertical Correlation) writing to PostgreSQL & MinIO Parquet. |
| **Knowledge Graph (`kg`)** | `GET /v1/kg/assets/{uri}/impact`<br>`GET /v1/kg/assets/{uri}/root-cause`<br>`GET /v1/kg/correlations` | Multi-hop downstream blast-radius (`FEEDS*`), upstream root-cause traversal over `kg.nodes` / `kg.edges`, and persisted cross-vertical fault correlations (`smart_building.gold_cross_vertical_correlations`). |

### 5.3 Future Building Subsystems Pattern
As additional Building subsystems are onboarded (HVAC, Water, Lighting, BACnet), they follow the exact same convention without redesigning the core ontology or datamart:
- **MQTT Topics:** `schools/{school_id}/{subsystem}/{sensor_id}/events` (e.g., `power`, `hvac`, `water`, `env`)
- **Webhook / REST:** `/v1/{subsystem}-events` (or unified `/v1/building/events` with CloudEvents `type` routing)
- **Ontology & KG:** Same `ontology.brick_entity_mapping` table, `kg.nodes`/`kg.edges`, and `building/ontology/*.ttl` models
- **Gold Datamart:** Same `smart_building.*` schema & `/v1/datamart/*` endpoints

---

## 6. Phased Implementation Plan & Status

> Full end-to-end verification runbook: **[building/VERIFICATION_GUIDE.md](file:///c:/Projects/cde/building/VERIFICATION_GUIDE.md)** (`12/12` pytest tests passing; 24 Postman requests across Power, Optergy BACnet, Proscalar Access/Fire & SICC Video Analytics).

1. **Phase 1 — Building Vertical Core & Power Monitoring *(Implemented & Verified)*:**
   - Brick `.ttl` ontology (`building_schema.ttl`), SHACL validator, SPARQL-to-Postgres (`ontology` & `kg`) and Parquet sync.
   - Medallion, Ontology & KG PostgreSQL DDL (`ontology`, `kg`, `raw`, `silver`, `smart_building`).
   - FastAPI ingestion/serving API + Standard Webhooks security + in-flight enrichment worker.
   - Polars/DuckDB `bronze_to_silver` + `silver_to_gold` ETL, sample `SCH042` Gold JSON/CSV, Postman v2.1 collection, and pytest suite.
2. **Phase 2 — Live Infrastructure Wiring & Grafana BI *(Implemented & Verified)*:**
   - Containerized `cde-building-api` (`:8095`) on `cde-network` connected to live `cde-datamart-db`, `cde-minio`, `kong-redis` (DB 2), and `cde-mosquitto`.
   - Provisioned Kong Gateway routes (`apigw/scripts/setup_building_power.ps1` / `.sh`), Cedalo/Mosquitto Dynamic Security ACLs (`MQ/scripts/setup_building_power_acl.ps1` / `.sh`), and Redis Streams → i-MOPS bridge (`src/hotpath_bridge.py`).
   - Auto-provisioned **CDE Smart Building Data Mart** Grafana dashboard (`grafana/provisioning/dashboards/definitions/datamart/cde-smart-building-datamart.json`, `http://localhost:3000/d/cde-smart-building-datamart`).
3. **Phase 3A — Optergy P864 BACnet Brick Onboarding *(Implemented & Verified)*:**
   - Onboarded MITEC Optergy P864 BACnet controller (`device_id: 864077`, all 12 points `AI-101..AI-202`, `AV-27126`, `BI-1..BI-7`) via `building/ontology/optergy_bacnet.ttl` + `etl/bacnet_to_smart_building.py` with zero changes to Optergy's inbound API.
   - Architecture visual: `presentation/5. Optergy P864 BACnet to Brick Lakehouse Pipeline.png`
4. **Phase 4 — Proscalar Access Control & Fire Brick/KG Onboarding & Cross-Vertical Correlation *(Implemented & Verified — 11/11 Tests, Postman #15–#19)*:**
   - **Zero-Disruption Integration:** Existing Proscalar webhook (`POST /api/proscalar/webhook` → Kong WAF → n8n → iMOPS → `mart_security.*`) and TPI door census poll remain 100% unchanged.
   - **Brick & KG Modeling (`building/ontology/proscalar_access_fire.ttl`):** Modeled `OT-CTR-MAIN GATE` (`brick:Access_Control_Equipment`), `CV485 (Controller 178)` (`brick:Access_Reader`), `OT-CTR-DOOR 1` (`brick:Fire_Alarm_Control_Panel`), and 6 Proscalar points (`OT-MAIN GATE`, `Main Enclosure Power` `1000`, `EMERGENCY DOOR RELEASE BUTTON` `5014`, `CV485` `4001/4000`, `FIRE SIGNAL ALARM GROUP` `12008`, `PANIC ALARM ZONE`) with cross-vertical `DB-2A FEEDS OT-CTR-MAIN GATE -> CV485` and `DB-2A FEEDS OT-CTR-DOOR 1` edges in `kg` (expanding the unified KG to 19 sensors, 43 nodes, 71 edges).
   - **Medallion ETL & Cross-Vertical Root-Cause Correlation (`etl/proscalar_to_smart_building.py`, `POST /v1/proscalar/events`, `POST /v1/etl/run-proscalar`, `GET /v1/datamart/proscalar/{school_id}/summary`, `GET /v1/kg/correlations`, Grafana Panels 15 & 16):** Persists `raw.proscalar_events`, `silver.fact_proscalar_events`, `smart_building.gold_proscalar_telemetry_rollups`, and `smart_building.gold_cross_vertical_correlations`, correlating Building `POWER_LOSS` on `DB-2A` with downstream Proscalar `1000` (AC Power Fail, hop 1) and `4001` (Reader Tamper, hop 2) at `HIGH` confidence.

   ![Proscalar Access Control & Fire — Brick Ontology & Cross-Vertical Root-Cause Pipeline](../../presentation/4.%20Proscalar%20Brick%20Ontology%20%26%20Cross-Vertical%20Pipeline.png)
5. **Phase 5 — SICC Video Analytics (VA) Brick & KG Onboarding *(Implemented & Verified — 12/12 Tests, Postman #20–#24)*:**
   - **Zero-Disruption Integration:** Existing SICC VA camera triggers (`GET/POST /va/sov-38alt-*` → Kong Lua Translator → iMOPS `/api/incidents/monitor` → Vizzio 3D Digital Twin WebSocket `/socket.io`) remain 100% unchanged; Brick enrichment runs as an additive pipeline (`POST /v1/sicc/events` → `raw.sicc_va_events` → `silver.fact_sicc_va_events` → `smart_building.gold_sicc_va_rollups` + MinIO `s3://lake-publish/building_datamart/subsystem=sicc_va/`).
   - **Brick & KG Modeling (`building/ontology/sicc_video_analytics.ttl`):** Modeled the full **SOV @ 38ALT** spatial hierarchy (`brick:Site` → `brick:Building` → `L1`–`L6` `brick:Floor` / `brick:Rooftop` / `brick:Outdoor_Area` → `brick:Lobby`, `brick:Hallway`, `brick:Room`, `brick:Parking_Space`, `brick:Entrance`), 18 `brick:Surveillance_Camera` units, all **21 VA detection points** (`FIRE` → `brick:Fire_Alarm`, `SMOKING` → `brick:Smoke_Detection_Alarm`, `CROWDING` → `brick:Occupancy_Status`, `INTRUSION` → `brick:Emergency_Alarm`, `LOITERING` & `ILLEGAL_PARKING` → `brick:Alarm`), and `SOV-DB-L1` (`brick:Breaker_Panel`) → `SOV-NVR-01` (`brick:Network_Video_Recorder`) → 18 cameras `FEEDS` topology (expanding the unified KG to **41 sensors, 113 nodes, 181 edges**).
   - **Cross-Vertical Verification, Blast-Radius & Grafana BI (`etl/sicc_to_smart_building.py`, `POST /v1/sicc/events`, `POST /v1/etl/run-sicc`, `GET /v1/datamart/sicc/SOV_38ALT/summary`, Kong `/v1/sicc` route, Grafana Panels 17 & 18):** Detects same-zone `SMOKING` → `FIRE` and `INTRUSION` + `FIRE`/`SMOKING` escalations at `HIGH` confidence, correlates 2-hop `SOV-DB-L1 POWER_LOSS` → `SOV-NVR-01` → Camera `CAMERA_OFFLINE`, and traverses 19 downstream assets from `SOV-DB-L1`.

   ![SICC Video Analytics — Brick Ontology, Knowledge Graph & Digital Twin Pipeline](../../presentation/3.%20SICC%20Brick%20Ontology%20KG%20%26%20Digital%20Twin%20Pipeline.png)
6. **Phase 3B — Additional BMS Disciplines *(On-Demand — Future Hardware)*:**
   - Add HVAC (chillers/AHUs/VAVs), Water meters, and Lighting `.ttl` models under `building/ontology/` feeding `smart_building.*` as new sites/vendors are onboarded (auto-discovered by the existing multi-ontology loader with zero code changes).
