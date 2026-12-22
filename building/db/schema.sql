-- =============================================================================
-- CDE Building Vertical — Ontology, Knowledge Graph & Medallion Lakehouse DDL
-- Target Database: cde_datamart (cde-datamart-db :5433, PostgreSQL 16+)
--
-- Schemas:
--   1. ontology        : Versioned Brick ontology sensor-to-URI lookup mappings
--   2. kg              : Cross-vertical Knowledge Graph (nodes & edges)
--   3. raw             : Bronze immutable CloudEvents archive + idempotency/DLQ
--   4. silver          : Curated enriched power event history + latest state
--   5. smart_building  : Gold Building-vertical dimensional rollups (< 20ms)
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS ontology;
CREATE SCHEMA IF NOT EXISTS kg;
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS smart_building;

-- =============================================================================
-- 1. ONTOLOGY SCHEMA — Versioned Brick Entity Mapping
--    Populated via SPARQL from building/ontology/building_schema.ttl
-- =============================================================================

CREATE TABLE IF NOT EXISTS ontology.brick_entity_mapping (
    mapping_id            BIGSERIAL PRIMARY KEY,
    school_id             VARCHAR(64)  NOT NULL,
    sensor_id             VARCHAR(128) NOT NULL,
    ontology_version      VARCHAR(32)  NOT NULL DEFAULT '1.4.0',
    building_id           VARCHAR(128) NOT NULL,
    building_name         VARCHAR(160) NOT NULL,
    level                 VARCHAR(32)  NOT NULL,
    room_id               VARCHAR(128) NOT NULL,
    room_name             VARCHAR(160) NOT NULL,
    panel_name            VARCHAR(128) NOT NULL,
    brick_site_uri        TEXT         NOT NULL,
    brick_building_uri    TEXT         NOT NULL,
    brick_floor_uri       TEXT         NOT NULL,
    brick_room_uri        TEXT         NOT NULL,
    brick_equipment_uri   TEXT         NOT NULL,
    brick_equipment_class VARCHAR(128) NOT NULL,
    subsystem             VARCHAR(64)  NOT NULL DEFAULT 'power',
    bacnet_object_id      VARCHAR(64),
    primary_point_uri     TEXT,
    primary_point_class   VARCHAR(128),
    alarm_point_uri       TEXT,
    status_point_uri      TEXT,
    voltage_point_uri     TEXT,
    is_active             BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_brick_entity_mapping UNIQUE (school_id, sensor_id, ontology_version)
);

-- Safe idempotent upgrade for existing Phase 2 installations
ALTER TABLE ontology.brick_entity_mapping ADD COLUMN IF NOT EXISTS subsystem VARCHAR(64) NOT NULL DEFAULT 'power';
ALTER TABLE ontology.brick_entity_mapping ADD COLUMN IF NOT EXISTS bacnet_object_id VARCHAR(64);
ALTER TABLE ontology.brick_entity_mapping ADD COLUMN IF NOT EXISTS primary_point_uri TEXT;
ALTER TABLE ontology.brick_entity_mapping ADD COLUMN IF NOT EXISTS primary_point_class VARCHAR(128);

CREATE INDEX IF NOT EXISTS idx_ontology_mapping_active_lookup
    ON ontology.brick_entity_mapping (sensor_id, school_id)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_ontology_mapping_building
    ON ontology.brick_entity_mapping (school_id, building_id, brick_equipment_uri);

-- =============================================================================
-- 2. KG SCHEMA — Cross-Vertical Knowledge Graph (Zero Extra Containers)
--    Entity categories: Spatial, Asset, Telemetry, Incident, Task
--    Relations: HAS_PART, LOCATED_IN, FEEDS, IS_POINT_OF, HAS_MEASUREMENT,
--               AFFECTS_ASSET, ASSIGNED_TO
-- =============================================================================

CREATE TABLE IF NOT EXISTS kg.nodes (
    node_id         TEXT         PRIMARY KEY,
    entity_category VARCHAR(32)  NOT NULL CHECK (
        entity_category IN ('Spatial', 'Asset', 'Telemetry', 'Incident', 'Task')
    ),
    entity_type     VARCHAR(128) NOT NULL,
    label           VARCHAR(255) NOT NULL,
    properties      JSONB        NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_kg_nodes_category_type
    ON kg.nodes (entity_category, entity_type);

CREATE INDEX IF NOT EXISTS idx_kg_nodes_properties_gin
    ON kg.nodes USING GIN (properties);

CREATE TABLE IF NOT EXISTS kg.edges (
    source_id     TEXT        NOT NULL REFERENCES kg.nodes(node_id) ON DELETE CASCADE,
    relation_type VARCHAR(64) NOT NULL,
    target_id     TEXT        NOT NULL REFERENCES kg.nodes(node_id) ON DELETE CASCADE,
    properties    JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (source_id, relation_type, target_id)
);

CREATE INDEX IF NOT EXISTS idx_kg_edges_source_rel
    ON kg.edges (source_id, relation_type);

CREATE INDEX IF NOT EXISTS idx_kg_edges_target_rel
    ON kg.edges (target_id, relation_type);

-- =============================================================================
-- 3. RAW SCHEMA (BRONZE) — Immutable CloudEvents Archive, Idempotency & DLQ
-- =============================================================================

CREATE TABLE IF NOT EXISTS raw.power_events (
    raw_id            BIGSERIAL    PRIMARY KEY,
    source            VARCHAR(255) NOT NULL,
    event_id          VARCHAR(128) NOT NULL,
    webhook_id        VARCHAR(128),
    specversion       VARCHAR(16)  NOT NULL DEFAULT '1.0',
    event_type        VARCHAR(128) NOT NULL,
    subject           VARCHAR(128),
    event_time        TIMESTAMPTZ  NOT NULL,
    received_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    s3_object_key     TEXT,
    raw_payload       JSONB        NOT NULL,
    is_simulated      BOOLEAN      NOT NULL DEFAULT FALSE,
    is_quarantined    BOOLEAN      NOT NULL DEFAULT FALSE,
    quarantine_reason TEXT,
    CONSTRAINT uq_raw_power_events_source_event_id UNIQUE (source, event_id)
);

CREATE INDEX IF NOT EXISTS idx_raw_power_events_received
    ON raw.power_events (received_at DESC);

CREATE INDEX IF NOT EXISTS idx_raw_power_events_quarantined
    ON raw.power_events (received_at DESC)
    WHERE is_quarantined = TRUE;

-- =============================================================================
-- 4. SILVER SCHEMA (CURATED) — Enriched Event History & O(1) Latest Status
-- =============================================================================

CREATE TABLE IF NOT EXISTS silver.fact_power_events (
    event_pk              BIGSERIAL    PRIMARY KEY,
    source                VARCHAR(255) NOT NULL,
    event_id              VARCHAR(128) NOT NULL,
    school_id             VARCHAR(64)  NOT NULL,
    sensor_id             VARCHAR(128) NOT NULL,
    event_time            TIMESTAMPTZ  NOT NULL,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    event_type            VARCHAR(128) NOT NULL,
    power_status          VARCHAR(16)  NOT NULL CHECK (power_status IN ('ON', 'OFF', 'UNKNOWN')),
    alert_type            VARCHAR(32)  NOT NULL CHECK (
        alert_type IN (
            'POWER_LOSS', 'POWER_RESTORED', 'OVERVOLTAGE',
            'UNDERVOLTAGE', 'OVERLOAD', 'SENSOR_OFFLINE',
            'FIRE_ALARM', 'FIRE_NORMAL'
        )
    ),
    severity              VARCHAR(16)  NOT NULL DEFAULT 'INFO',
    voltage_v             DOUBLE PRECISION,
    vendor_raw_value      TEXT,
    is_simulated          BOOLEAN      NOT NULL DEFAULT FALSE,
    building_id           VARCHAR(128),
    building_name         VARCHAR(160),
    level                 VARCHAR(32),
    room_id               VARCHAR(128),
    room_name             VARCHAR(160),
    panel_name            VARCHAR(128),
    brick_site_uri        TEXT,
    brick_building_uri    TEXT,
    brick_floor_uri       TEXT,
    brick_room_uri        TEXT,
    brick_equipment_uri   TEXT,
    brick_equipment_class VARCHAR(128),
    alarm_point_uri       TEXT,
    status_point_uri      TEXT,
    voltage_point_uri     TEXT,
    ontology_version      VARCHAR(32),
    CONSTRAINT uq_silver_fact_power_events_source_id UNIQUE (source, event_id)
);

-- Optimized for cursor pagination: GET /v1/power-events?school_id=&from=&to=&limit=&cursor=
CREATE INDEX IF NOT EXISTS idx_silver_power_events_cursor
    ON silver.fact_power_events (school_id, event_time DESC, event_id DESC);

CREATE INDEX IF NOT EXISTS idx_silver_power_events_sensor_time
    ON silver.fact_power_events (sensor_id, event_time DESC);

CREATE TABLE IF NOT EXISTS silver.sensor_latest_status (
    sensor_id             VARCHAR(128) PRIMARY KEY,
    school_id             VARCHAR(64)  NOT NULL,
    last_event_id         VARCHAR(128) NOT NULL,
    last_source           VARCHAR(255) NOT NULL,
    power_status          VARCHAR(16)  NOT NULL CHECK (power_status IN ('ON', 'OFF', 'UNKNOWN')),
    alert_type            VARCHAR(32)  NOT NULL,
    severity              VARCHAR(16)  NOT NULL DEFAULT 'INFO',
    voltage_v             DOUBLE PRECISION,
    vendor_raw_value      TEXT,
    is_simulated          BOOLEAN      NOT NULL DEFAULT FALSE,
    last_event_time       TIMESTAMPTZ  NOT NULL,
    last_heartbeat_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    building_id           VARCHAR(128),
    building_name         VARCHAR(160),
    level                 VARCHAR(32),
    room_id               VARCHAR(128),
    room_name             VARCHAR(160),
    panel_name            VARCHAR(128),
    brick_site_uri        TEXT,
    brick_building_uri    TEXT,
    brick_floor_uri       TEXT,
    brick_room_uri        TEXT,
    brick_equipment_uri   TEXT,
    brick_equipment_class VARCHAR(128),
    alarm_point_uri       TEXT,
    status_point_uri      TEXT,
    voltage_point_uri     TEXT,
    ontology_version      VARCHAR(32),
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_silver_sensor_latest_school
    ON silver.sensor_latest_status (school_id, building_id);

-- Idempotent Niagara schema upgrades for existing databases
ALTER TABLE silver.fact_power_events ADD COLUMN IF NOT EXISTS vendor_raw_value TEXT;
ALTER TABLE silver.sensor_latest_status ADD COLUMN IF NOT EXISTS vendor_raw_value TEXT;
ALTER TABLE silver.fact_power_events DROP CONSTRAINT IF EXISTS fact_power_events_alert_type_check;
ALTER TABLE silver.fact_power_events ADD CONSTRAINT fact_power_events_alert_type_check CHECK (
    alert_type IN (
        'POWER_LOSS', 'POWER_RESTORED', 'OVERVOLTAGE',
        'UNDERVOLTAGE', 'OVERLOAD', 'SENSOR_OFFLINE',
        'FIRE_ALARM', 'FIRE_NORMAL'
    )
);

-- =============================================================================
-- 5. SMART_BUILDING SCHEMA (GOLD) — Pre-Aggregated Sub-20ms Building Datamart
--    Grain: (school_id, building_id, brick_equipment_uri, sensor_id,
--            time_bucket, granularity, is_simulated)
-- =============================================================================

CREATE TABLE IF NOT EXISTS smart_building.gold_building_telemetry_rollups (
    school_id            VARCHAR(64)  NOT NULL,
    building_id          VARCHAR(128) NOT NULL,
    building_name        VARCHAR(160) NOT NULL,
    brick_building_uri   TEXT         NOT NULL,
    level                VARCHAR(32)  NOT NULL,
    room_id              VARCHAR(128) NOT NULL,
    room_name            VARCHAR(160) NOT NULL,
    brick_room_uri       TEXT         NOT NULL,
    panel_name           VARCHAR(128) NOT NULL,
    brick_equipment_uri  TEXT         NOT NULL,
    brick_class          VARCHAR(128) NOT NULL,
    sensor_id            VARCHAR(128) NOT NULL,
    time_bucket          TIMESTAMPTZ  NOT NULL,
    granularity          VARCHAR(16)  NOT NULL CHECK (granularity IN ('HOURLY', 'DAILY')),
    is_simulated         BOOLEAN      NOT NULL DEFAULT FALSE,
    total_events         INTEGER      NOT NULL DEFAULT 0,
    power_loss_count     INTEGER      NOT NULL DEFAULT 0,
    power_restored_count INTEGER      NOT NULL DEFAULT 0,
    avg_voltage_v        DOUBLE PRECISION,
    min_voltage_v        DOUBLE PRECISION,
    latest_power_status  VARCHAR(16)  NOT NULL CHECK (latest_power_status IN ('ON', 'OFF', 'UNKNOWN')),
    downtime_seconds     INTEGER      NOT NULL DEFAULT 0,
    computed_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (
        school_id,
        building_id,
        brick_equipment_uri,
        sensor_id,
        time_bucket,
        granularity,
        is_simulated
    )
);

CREATE INDEX IF NOT EXISTS idx_gold_building_rollups_summary
    ON smart_building.gold_building_telemetry_rollups (
        school_id, building_id, granularity, is_simulated, time_bucket DESC
    );

CREATE INDEX IF NOT EXISTS idx_gold_building_rollups_equipment
    ON smart_building.gold_building_telemetry_rollups (brick_equipment_uri, time_bucket DESC);

-- =============================================================================
-- 6. SMART_BUILDING BACNET ROLLUPS (GOLD) — Brick-Enriched Optergy P864 Telemetry
--    Reads untouched silver.bacnet_sensor_history + ontology.brick_entity_mapping
--    without changing Optergy's inbound /api/v1/bacnet/telemetry API!
-- =============================================================================

CREATE TABLE IF NOT EXISTS smart_building.gold_bacnet_telemetry_rollups (
    site_code            VARCHAR(64)  NOT NULL,
    site_name            VARCHAR(160) NOT NULL,
    building_id          VARCHAR(128) NOT NULL,
    building_name        VARCHAR(160) NOT NULL,
    brick_building_uri   TEXT         NOT NULL,
    level                VARCHAR(32)  NOT NULL,
    room_name            VARCHAR(160) NOT NULL,
    brick_room_uri       TEXT         NOT NULL,
    equipment_name       VARCHAR(160) NOT NULL,
    brick_equipment_uri  TEXT         NOT NULL,
    brick_equipment_class VARCHAR(128) NOT NULL,
    brick_point_uri      TEXT         NOT NULL,
    brick_point_class    VARCHAR(128) NOT NULL,
    subsystem            VARCHAR(64)  NOT NULL,
    bacnet_object_id     VARCHAR(64),
    sensor_id            VARCHAR(64)  NOT NULL,
    sensor_name          VARCHAR(160),
    metric               VARCHAR(100),
    unit                 VARCHAR(32),
    time_bucket          TIMESTAMPTZ  NOT NULL,
    granularity          VARCHAR(16)  NOT NULL CHECK (granularity IN ('HOURLY', 'DAILY')),
    reading_count        INTEGER      NOT NULL DEFAULT 0,
    avg_value            DOUBLE PRECISION,
    min_value            DOUBLE PRECISION,
    max_value            DOUBLE PRECISION,
    latest_value         DOUBLE PRECISION,
    latest_display_text  VARCHAR(120),
    latest_severity      VARCHAR(32)  NOT NULL DEFAULT 'normal',
    alarm_count          INTEGER      NOT NULL DEFAULT 0,
    triggered_count      INTEGER      NOT NULL DEFAULT 0,
    computed_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (
        site_code,
        brick_point_uri,
        sensor_id,
        time_bucket,
        granularity
    )
);

CREATE INDEX IF NOT EXISTS idx_gold_bacnet_rollups_summary
    ON smart_building.gold_bacnet_telemetry_rollups (site_code, granularity, time_bucket DESC);

CREATE INDEX IF NOT EXISTS idx_gold_bacnet_rollups_point_class
    ON smart_building.gold_bacnet_telemetry_rollups (brick_point_class, time_bucket DESC);

-- =============================================================================
-- 7. PHASE 4: PROSCALAR ACCESS CONTROL & FIRE (RAW, SILVER, GOLD)
--    + CROSS-VERTICAL ROOT-CAUSE CORRELATIONS (Building Power -> Security)
-- =============================================================================

CREATE TABLE IF NOT EXISTS raw.proscalar_events (
    raw_id            BIGSERIAL    PRIMARY KEY,
    event_id          VARCHAR(128) NOT NULL UNIQUE,
    webhook_type      VARCHAR(64)  NOT NULL DEFAULT 'event.publish',
    event_code        VARCHAR(32)  NOT NULL,
    event_source_name VARCHAR(160),
    event_point_name  VARCHAR(160),
    event_time        TIMESTAMPTZ  NOT NULL,
    received_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    s3_object_key     TEXT,
    raw_payload       JSONB        NOT NULL,
    is_quarantined    BOOLEAN      NOT NULL DEFAULT FALSE,
    quarantine_reason TEXT
);

CREATE TABLE IF NOT EXISTS silver.fact_proscalar_events (
    event_pk              BIGSERIAL    PRIMARY KEY,
    event_id              VARCHAR(128) NOT NULL UNIQUE,
    school_id             VARCHAR(64)  NOT NULL,
    sensor_id             VARCHAR(160) NOT NULL,
    event_source_name     VARCHAR(160),
    event_code            VARCHAR(32)  NOT NULL,
    event_category        VARCHAR(32)  NOT NULL,
    severity              VARCHAR(16)  NOT NULL DEFAULT 'high',
    state                 VARCHAR(24)  NOT NULL DEFAULT 'ACTIVE',
    message               TEXT,
    event_time            TIMESTAMPTZ  NOT NULL,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    building_id           VARCHAR(128),
    building_name         VARCHAR(160),
    level                 VARCHAR(32),
    room_name             VARCHAR(160),
    equipment_name        VARCHAR(160),
    brick_building_uri    TEXT,
    brick_room_uri        TEXT,
    brick_equipment_uri   TEXT,
    brick_equipment_class VARCHAR(128),
    brick_point_uri       TEXT,
    brick_point_class     VARCHAR(128),
    subsystem             VARCHAR(64)
);

CREATE INDEX IF NOT EXISTS idx_silver_proscalar_time
    ON silver.fact_proscalar_events (school_id, event_time DESC);

CREATE INDEX IF NOT EXISTS idx_silver_proscalar_equip
    ON silver.fact_proscalar_events (brick_equipment_uri, event_time DESC);

CREATE TABLE IF NOT EXISTS smart_building.gold_proscalar_telemetry_rollups (
    school_id               VARCHAR(64)  NOT NULL,
    building_name           VARCHAR(160) NOT NULL,
    brick_building_uri      TEXT         NOT NULL,
    level                   VARCHAR(32)  NOT NULL,
    room_name               VARCHAR(160) NOT NULL,
    brick_room_uri          TEXT         NOT NULL,
    equipment_name          VARCHAR(160) NOT NULL,
    brick_equipment_uri     TEXT         NOT NULL,
    brick_equipment_class   VARCHAR(128) NOT NULL,
    brick_point_uri         TEXT         NOT NULL,
    brick_point_class       VARCHAR(128) NOT NULL,
    subsystem               VARCHAR(64)  NOT NULL,
    sensor_id               VARCHAR(160) NOT NULL,
    time_bucket             TIMESTAMPTZ  NOT NULL,
    granularity             VARCHAR(16)  NOT NULL CHECK (granularity IN ('HOURLY', 'DAILY')),
    total_events            INTEGER      NOT NULL DEFAULT 0,
    active_alarm_count      INTEGER      NOT NULL DEFAULT 0,
    door_forced_count       INTEGER      NOT NULL DEFAULT 0,
    tamper_count            INTEGER      NOT NULL DEFAULT 0,
    fire_alarm_count        INTEGER      NOT NULL DEFAULT 0,
    power_fail_count        INTEGER      NOT NULL DEFAULT 0,
    emergency_release_count INTEGER      NOT NULL DEFAULT 0,
    latest_event_code       VARCHAR(32),
    latest_state            VARCHAR(24),
    latest_severity         VARCHAR(16),
    computed_at             TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, brick_point_uri, sensor_id, time_bucket, granularity)
);

CREATE TABLE IF NOT EXISTS smart_building.gold_cross_vertical_correlations (
    correlation_id         VARCHAR(128) PRIMARY KEY,
    root_cause_event_id    VARCHAR(128) NOT NULL,
    root_cause_vertical    VARCHAR(32)  NOT NULL DEFAULT 'building_power',
    root_cause_asset_uri   TEXT         NOT NULL,
    root_cause_asset_label VARCHAR(160) NOT NULL,
    root_cause_alert_type  VARCHAR(64)  NOT NULL,
    root_cause_time        TIMESTAMPTZ  NOT NULL,
    symptom_event_id       VARCHAR(128) NOT NULL,
    symptom_vertical       VARCHAR(32)  NOT NULL DEFAULT 'proscalar_security',
    symptom_asset_uri      TEXT         NOT NULL,
    symptom_asset_label    VARCHAR(160) NOT NULL,
    symptom_event_code     VARCHAR(32)  NOT NULL,
    symptom_message        TEXT,
    symptom_time           TIMESTAMPTZ  NOT NULL,
    hop_distance           INTEGER      NOT NULL,
    kg_path                JSONB        NOT NULL DEFAULT '[]'::jsonb,
    time_delta_seconds     INTEGER      NOT NULL,
    confidence             VARCHAR(16)  NOT NULL CHECK (confidence IN ('HIGH', 'MEDIUM', 'LOW')),
    explanation            TEXT         NOT NULL,
    computed_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gold_correlations_time
    ON smart_building.gold_cross_vertical_correlations (root_cause_time DESC, confidence);

-- =============================================================================
-- 8. PHASE 5: SICC VIDEO ANALYTICS (SOV @ 38ALT — RAW, SILVER, GOLD)
--    Zero changes to existing SICC Kong VA -> iMOPS -> Vizzio Digital Twin!
-- =============================================================================

CREATE TABLE IF NOT EXISTS raw.sicc_va_events (
    raw_id            BIGSERIAL    PRIMARY KEY,
    event_id          VARCHAR(128) NOT NULL UNIQUE,
    site_name         VARCHAR(128) NOT NULL,
    incident_type     VARCHAR(64)  NOT NULL,
    device_name       VARCHAR(160),
    camera_name       VARCHAR(160),
    webhook_id        VARCHAR(160),
    mode              VARCHAR(32)  NOT NULL DEFAULT 'incident',
    event_time        TIMESTAMPTZ  NOT NULL,
    received_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    s3_object_key     TEXT,
    raw_payload       JSONB        NOT NULL,
    is_quarantined    BOOLEAN      NOT NULL DEFAULT FALSE,
    quarantine_reason TEXT
);

CREATE TABLE IF NOT EXISTS silver.fact_sicc_va_events (
    event_pk              BIGSERIAL    PRIMARY KEY,
    event_id              VARCHAR(128) NOT NULL UNIQUE,
    site_code             VARCHAR(64)  NOT NULL,
    site_name             VARCHAR(128) NOT NULL,
    sensor_id             VARCHAR(160) NOT NULL,
    camera_name           VARCHAR(160) NOT NULL,
    device_name           VARCHAR(160),
    incident_type         VARCHAR(64)  NOT NULL,
    event_category        VARCHAR(32)  NOT NULL,
    severity              VARCHAR(16)  NOT NULL DEFAULT 'medium',
    mode                  VARCHAR(32)  NOT NULL DEFAULT 'incident',
    event_time            TIMESTAMPTZ  NOT NULL,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    building_id           VARCHAR(128),
    building_name         VARCHAR(160),
    level                 VARCHAR(32),
    room_name             VARCHAR(160),
    equipment_name        VARCHAR(160),
    brick_building_uri    TEXT,
    brick_room_uri        TEXT,
    brick_equipment_uri   TEXT,
    brick_equipment_class VARCHAR(128),
    brick_point_uri       TEXT,
    brick_point_class     VARCHAR(128),
    subsystem             VARCHAR(64)
);

CREATE INDEX IF NOT EXISTS idx_silver_sicc_va_time
    ON silver.fact_sicc_va_events (site_code, event_time DESC);

CREATE INDEX IF NOT EXISTS idx_silver_sicc_va_room
    ON silver.fact_sicc_va_events (brick_room_uri, event_time DESC);

CREATE TABLE IF NOT EXISTS smart_building.gold_sicc_va_rollups (
    site_code             VARCHAR(64)  NOT NULL,
    site_name             VARCHAR(128) NOT NULL,
    building_name         VARCHAR(160) NOT NULL,
    brick_building_uri    TEXT         NOT NULL,
    level                 VARCHAR(32)  NOT NULL,
    room_name             VARCHAR(160) NOT NULL,
    brick_room_uri        TEXT         NOT NULL,
    camera_name           VARCHAR(160) NOT NULL,
    brick_equipment_uri   TEXT         NOT NULL,
    brick_equipment_class VARCHAR(128) NOT NULL,
    brick_point_uri       TEXT         NOT NULL,
    brick_point_class     VARCHAR(128) NOT NULL,
    subsystem             VARCHAR(64)  NOT NULL,
    sensor_id             VARCHAR(160) NOT NULL,
    time_bucket           TIMESTAMPTZ  NOT NULL,
    granularity           VARCHAR(16)  NOT NULL CHECK (granularity IN ('HOURLY', 'DAILY')),
    total_events          INTEGER      NOT NULL DEFAULT 0,
    fire_count            INTEGER      NOT NULL DEFAULT 0,
    smoking_count         INTEGER      NOT NULL DEFAULT 0,
    intrusion_count       INTEGER      NOT NULL DEFAULT 0,
    crowding_count        INTEGER      NOT NULL DEFAULT 0,
    loitering_count       INTEGER      NOT NULL DEFAULT 0,
    illegal_parking_count INTEGER      NOT NULL DEFAULT 0,
    latest_incident_type  VARCHAR(64),
    latest_severity       VARCHAR(16),
    computed_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (site_code, brick_point_uri, sensor_id, time_bucket, granularity)
);

CREATE INDEX IF NOT EXISTS idx_gold_sicc_va_summary
    ON smart_building.gold_sicc_va_rollups (site_code, granularity, time_bucket DESC);

-- =============================================================================
-- 9. HIKCENTRAL PRO (HIKVISION) ACCESS CONTROL — RAW, SILVER & GOLD
-- =============================================================================

CREATE TABLE IF NOT EXISTS raw.hikvision_events (
    raw_id            BIGSERIAL    PRIMARY KEY,
    event_id          VARCHAR(128) NOT NULL UNIQUE,
    method            VARCHAR(64)  NOT NULL DEFAULT 'OnEventNotify',
    ability           VARCHAR(64)  NOT NULL DEFAULT 'event_acs',
    src_index         VARCHAR(64),
    src_type          VARCHAR(64),
    src_name          VARCHAR(160),
    event_type        INTEGER      NOT NULL,
    is_history        BOOLEAN      NOT NULL DEFAULT FALSE,
    is_simulated      BOOLEAN      NOT NULL DEFAULT FALSE,
    send_time         TIMESTAMPTZ,
    happen_time       TIMESTAMPTZ  NOT NULL,
    received_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    s3_object_key     TEXT,
    raw_payload       JSONB        NOT NULL,
    is_quarantined    BOOLEAN      NOT NULL DEFAULT FALSE,
    quarantine_reason TEXT
);

CREATE INDEX IF NOT EXISTS idx_raw_hikvision_events_received
    ON raw.hikvision_events (received_at DESC);

CREATE TABLE IF NOT EXISTS silver.fact_hikvision_events (
    event_pk              BIGSERIAL    PRIMARY KEY,
    event_id              VARCHAR(128) NOT NULL UNIQUE,
    school_id             VARCHAR(64)  NOT NULL,
    door_id               VARCHAR(128) NOT NULL,
    door_name             VARCHAR(160) NOT NULL,
    reader_index          VARCHAR(64),
    reader_name           VARCHAR(160),
    event_type            INTEGER      NOT NULL,
    event_name            VARCHAR(128) NOT NULL,
    event_category        VARCHAR(32)  NOT NULL,
    severity              VARCHAR(16)  NOT NULL DEFAULT 'INFO',
    door_state            VARCHAR(32)  NOT NULL DEFAULT 'NORMAL',
    person_id             VARCHAR(64),
    person_code           VARCHAR(64),
    person_type           VARCHAR(16),
    card_no_masked        VARCHAR(32),
    check_in_out_type     INTEGER,
    pic_uri               TEXT,
    is_history            BOOLEAN      NOT NULL DEFAULT FALSE,
    is_simulated          BOOLEAN      NOT NULL DEFAULT FALSE,
    happen_time           TIMESTAMPTZ  NOT NULL,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    building_id           VARCHAR(128),
    building_name         VARCHAR(160),
    level                 VARCHAR(32),
    room_name             VARCHAR(160),
    brick_building_uri    TEXT,
    brick_room_uri        TEXT,
    brick_equipment_uri   TEXT,
    brick_equipment_class VARCHAR(128),
    brick_point_uri       TEXT,
    brick_point_class     VARCHAR(128),
    subsystem             VARCHAR(64)  NOT NULL DEFAULT 'hikvision_access'
);

CREATE INDEX IF NOT EXISTS idx_silver_hikvision_events_school_time
    ON silver.fact_hikvision_events (school_id, happen_time DESC);

CREATE INDEX IF NOT EXISTS idx_silver_hikvision_events_door_time
    ON silver.fact_hikvision_events (door_id, happen_time DESC);

CREATE TABLE IF NOT EXISTS silver.door_latest_status (
    door_id               VARCHAR(128) PRIMARY KEY,
    school_id             VARCHAR(64)  NOT NULL,
    door_name             VARCHAR(160) NOT NULL,
    last_event_id         VARCHAR(128) NOT NULL,
    last_event_type       INTEGER      NOT NULL,
    last_event_name       VARCHAR(128) NOT NULL,
    event_category        VARCHAR(32)  NOT NULL,
    door_state            VARCHAR(32)  NOT NULL,
    severity              VARCHAR(16)  NOT NULL DEFAULT 'INFO',
    last_person_code      VARCHAR(64),
    last_reader_name      VARCHAR(160),
    is_simulated          BOOLEAN      NOT NULL DEFAULT FALSE,
    last_event_time       TIMESTAMPTZ  NOT NULL,
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    building_id           VARCHAR(128),
    building_name         VARCHAR(160),
    level                 VARCHAR(32),
    room_name             VARCHAR(160),
    brick_building_uri    TEXT,
    brick_room_uri        TEXT,
    brick_equipment_uri   TEXT,
    brick_equipment_class VARCHAR(128)
);

CREATE INDEX IF NOT EXISTS idx_silver_door_latest_school
    ON silver.door_latest_status (school_id, door_id);

CREATE TABLE IF NOT EXISTS smart_building.gold_hikvision_access_rollups (
    school_id          VARCHAR(64)  NOT NULL,
    door_id            VARCHAR(128) NOT NULL,
    door_name          VARCHAR(160) NOT NULL,
    brick_equipment_uri TEXT,
    time_bucket        TIMESTAMPTZ  NOT NULL,
    granularity        VARCHAR(16)  NOT NULL CHECK (granularity IN ('HOURLY', 'DAILY')),
    is_simulated       BOOLEAN      NOT NULL DEFAULT FALSE,
    total_events       INTEGER      NOT NULL DEFAULT 0,
    granted_count      INTEGER      NOT NULL DEFAULT 0,
    denied_count       INTEGER      NOT NULL DEFAULT 0,
    forced_open_count  INTEGER      NOT NULL DEFAULT 0,
    tailgating_count   INTEGER      NOT NULL DEFAULT 0,
    door_alarm_count   INTEGER      NOT NULL DEFAULT 0,
    latest_door_state  VARCHAR(32)  NOT NULL DEFAULT 'NORMAL',
    latest_event_type  INTEGER,
    latest_severity    VARCHAR(16)  NOT NULL DEFAULT 'INFO',
    computed_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, door_id, time_bucket, granularity, is_simulated)
);

CREATE INDEX IF NOT EXISTS idx_gold_hikvision_summary
    ON smart_building.gold_hikvision_access_rollups (school_id, granularity, is_simulated, time_bucket DESC);

-- =============================================================================
-- 10. NIAGARA ALARM LIFECYCLE (RAW + SILVER CORRELATED BY UUID & DEVICE)
-- =============================================================================

CREATE TABLE IF NOT EXISTS raw.niagara_alarm_events (
    raw_id           BIGSERIAL    PRIMARY KEY,
    alarm_uuid       VARCHAR(128) NOT NULL,
    school_id        VARCHAR(64)  NOT NULL,
    sensor_id        VARCHAR(128) NOT NULL,
    source_name      VARCHAR(160) NOT NULL,
    source_state     VARCHAR(32)  NOT NULL,
    alarm_severity   VARCHAR(32)  NOT NULL DEFAULT 'Critical',
    alarm_message    TEXT         NOT NULL,
    alarm_timestamp  TIMESTAMPTZ  NOT NULL,
    normal_time_raw  VARCHAR(64)  NOT NULL DEFAULT '',
    normal_time      TIMESTAMPTZ,
    ack_state        VARCHAR(32)  NOT NULL DEFAULT 'Unacked',
    ack_required     BOOLEAN      NOT NULL DEFAULT TRUE,
    ack_time         TIMESTAMPTZ,
    is_simulated     BOOLEAN      NOT NULL DEFAULT FALSE,
    s3_object_key    TEXT,
    raw_payload      JSONB        NOT NULL,
    received_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_raw_niagara_alarm_transition UNIQUE (alarm_uuid, source_state, normal_time_raw, ack_state)
);

CREATE INDEX IF NOT EXISTS idx_raw_niagara_alarms_uuid
    ON raw.niagara_alarm_events (alarm_uuid, received_at DESC);

CREATE TABLE IF NOT EXISTS silver.niagara_alarms (
    alarm_uuid          VARCHAR(128) PRIMARY KEY,
    school_id           VARCHAR(64)  NOT NULL,
    school_name         VARCHAR(128) NOT NULL,
    sensor_id           VARCHAR(128) NOT NULL,
    subsystem           VARCHAR(64)  NOT NULL DEFAULT 'niagara_power',
    source_name         VARCHAR(160) NOT NULL,
    lifecycle_status    VARCHAR(16)  NOT NULL CHECK (lifecycle_status IN ('ACTIVE', 'CLEARED')),
    source_state        VARCHAR(32)  NOT NULL,
    alarm_severity      VARCHAR(32)  NOT NULL DEFAULT 'Critical',
    alarm_message       TEXT         NOT NULL,
    raised_message      TEXT,
    cleared_message     TEXT,
    raised_time         TIMESTAMPTZ  NOT NULL,
    normal_time         TIMESTAMPTZ,
    duration_seconds    DOUBLE PRECISION,
    ack_state           VARCHAR(32)  NOT NULL DEFAULT 'Unacked',
    ack_required        BOOLEAN      NOT NULL DEFAULT TRUE,
    ack_time            TIMESTAMPTZ,
    brick_equipment_uri TEXT,
    brick_point_uri     TEXT,
    is_simulated        BOOLEAN      NOT NULL DEFAULT FALSE,
    transition_count    INTEGER      NOT NULL DEFAULT 1,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_silver_niagara_alarms_school_time
    ON silver.niagara_alarms (school_id, lifecycle_status, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_silver_niagara_alarms_sensor
    ON silver.niagara_alarms (school_id, sensor_id, updated_at DESC);

-- =============================================================================
-- 11. NAVORI DIGITAL SIGNAGE (FLEET-WIDE, SCHOOL-AGNOSTIC)
-- =============================================================================

CREATE TABLE IF NOT EXISTS raw.signage_snapshots (
    raw_id         BIGSERIAL    PRIMARY KEY,
    sync_type      VARCHAR(32)  NOT NULL,
    s3_object_key  TEXT,
    raw_payload    JSONB        NOT NULL,
    received_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS silver.signage_players_latest (
    player_id           INTEGER      PRIMARY KEY,
    name                VARCHAR(200) NOT NULL,
    serial_number       VARCHAR(160),
    group_id            INTEGER,
    group_name          VARCHAR(160),
    plan                VARCHAR(64),
    active              BOOLEAN      NOT NULL DEFAULT FALSE,
    connectivity_status VARCHAR(32)  NOT NULL DEFAULT 'OFFLINE',
    last_contact_at     TIMESTAMPTZ,
    alert_count         INTEGER      NOT NULL DEFAULT 0,
    current_playlist    VARCHAR(255),
    supports_trigger    BOOLEAN      NOT NULL DEFAULT FALSE,
    latitude            DOUBLE PRECISION,
    longitude           DOUBLE PRECISION,
    has_coordinates     BOOLEAN      NOT NULL DEFAULT FALSE,
    raw_payload         JSONB,
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_silver_signage_players_group
    ON silver.signage_players_latest (group_id, player_id);

CREATE TABLE IF NOT EXISTS silver.signage_playlists (
    playlist_id     INTEGER      PRIMARY KEY,
    group_id        INTEGER,
    name            VARCHAR(255) NOT NULL,
    color           VARCHAR(32),
    priority_option VARCHAR(64),
    mute            BOOLEAN      NOT NULL DEFAULT TRUE,
    raw_payload     JSONB,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_silver_signage_playlists_group
    ON silver.signage_playlists (group_id, playlist_id);

CREATE TABLE IF NOT EXISTS silver.signage_events (
    event_pk        BIGSERIAL    PRIMARY KEY,
    event_id        VARCHAR(128) NOT NULL UNIQUE,
    player_id       INTEGER      NOT NULL,
    player_name     VARCHAR(200),
    group_id        INTEGER,
    event_type      VARCHAR(64)  NOT NULL,
    severity        VARCHAR(16)  NOT NULL DEFAULT 'INFO',
    message         TEXT         NOT NULL,
    details         JSONB,
    event_time      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_silver_signage_events_time
    ON silver.signage_events (event_time DESC, player_id);

CREATE TABLE IF NOT EXISTS silver.signage_alert_acks (
    player_id          INTEGER      PRIMARY KEY,
    acked_by           VARCHAR(128) NOT NULL,
    note               TEXT,
    acked_alert_count  INTEGER      NOT NULL DEFAULT 0,
    acked_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS silver.signage_player_metadata (
    player_id          INTEGER      PRIMARY KEY,
    screen_code        VARCHAR(64),
    floor              VARCHAR(32),
    location           VARCHAR(160),
    zone               VARCHAR(160),
    hardware_label     VARCHAR(160),
    nearest_camera_id  VARCHAR(64),
    plan_x             DOUBLE PRECISION,
    plan_y             DOUBLE PRECISION,
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS silver.signage_playlist_previews (
    playlist_id        INTEGER      PRIMARY KEY,
    object_key         TEXT         NOT NULL,
    content_type       VARCHAR(64)  NOT NULL DEFAULT 'image/png',
    file_size_bytes    INTEGER      NOT NULL DEFAULT 0,
    caption            VARCHAR(255),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
