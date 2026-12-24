"""Comprehensive automated test suite for the CDE Building Vertical pipeline."""

from __future__ import annotations

import csv
import gzip
import json
import time
from pathlib import Path

import httpx
import pytest

from etl.bronze_to_silver import run_bronze_to_silver
from etl.silver_to_gold import (
    build_nested_building_summary,
    compute_gold_rollups_from_records,
    run_silver_to_gold,
)
from scripts.sync_brick_mapping import (
    export_mappings_to_parquet,
    extract_brick_mappings,
    extract_kg_nodes_and_edges,
)
from scripts.validate_brick import validate_brick_ttl
from src.api import create_app
from src.config import Settings
from src.security import (
    WebhookVerificationError,
    compute_signature,
    sign_webhook_payload,
    verify_webhook_signature,
)
from src.storage import MemoryStore

BASE_DIR = Path(__file__).resolve().parents[1]
TTL_PATH = BASE_DIR / "ontology" / "building_schema.ttl"
TEST_SECRET = "whsec_Y2RlLWxvY2FsLWRldi13ZWJob29rLXNlY3JldC0yMDI2"


def _make_power_event(
    *,
    event_id: str,
    event_time: str,
    power_status: str,
    alert_type: str,
    voltage_v: float,
    sensor_id: str = "SENSOR-DB1-017",
    school_id: str = "SCH042",
    simulated: bool = False,
) -> dict:
    return {
        "specversion": "1.0",
        "id": event_id,
        "source": f"//iot-platform/schools/{school_id}",
        "type": "sg.cde.power.alert.raised.v1" if alert_type == "POWER_LOSS" else "sg.cde.power.status.changed.v1",
        "subject": sensor_id,
        "time": event_time,
        "datacontenttype": "application/json",
        "data": {
            "sensor_id": sensor_id,
            "school_id": school_id,
            "power_status": power_status,
            "alert_type": alert_type,
            "severity": "HIGH" if alert_type == "POWER_LOSS" else "INFO",
            "location": {
                "building": "Block A",
                "level": "2",
                "room": "Electrical Room 2-01",
                "panel": "DB-2A",
            },
            "measurements": {"voltage_v": voltage_v},
            "simulated": simulated,
        },
    }


@pytest.fixture()
def test_app(tmp_path: Path):
    cfg = Settings(
        storage_backend="memory",
        webhook_secret=TEST_SECRET,
        webhook_tolerance_seconds=300,
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(TTL_PATH),
    )
    store = MemoryStore(ttl_path=TTL_PATH)
    return create_app(settings=cfg, store=store)


# -----------------------------------------------------------------------------
# 1. Brick Ontology Validation & SPARQL Sync
# -----------------------------------------------------------------------------

def test_brick_ttl_passes_shacl_and_class_validation() -> None:
    report = validate_brick_ttl(TTL_PATH)
    assert report.valid, (
        f"Brick validation failed: unknown={report.unknown_brick_classes}, "
        f"disjoint={report.disjoint_violations}, shacl={report.shacl_report_text}, "
        f"brickschema={report.brickschema_report_text}"
    )
    assert "Breaker_Panel" in report.brick_classes_checked
    assert "Power_Alarm" in report.brick_classes_checked
    assert "Status" in report.brick_classes_checked
    assert "Voltage_Sensor" in report.brick_classes_checked
    assert report.disjoint_violations == []


def test_brick_validator_catches_disjoint_point_violation(tmp_path: Path) -> None:
    bad_ttl = tmp_path / "bad_disjoint.ttl"
    bad_ttl.write_text(
        """
        @prefix brick: <https://brickschema.org/schema/Brick#> .
        <urn:test:bad_point> a brick:Power_Alarm, brick:Status .
        """,
        encoding="utf-8",
    )
    report = validate_brick_ttl(bad_ttl)
    assert not report.valid
    assert len(report.disjoint_violations) == 1


def test_sparql_extracts_brick_mapping_and_kg() -> None:
    mappings = extract_brick_mappings(TTL_PATH)
    assert len(mappings) == 1
    m = mappings[0]
    assert m["school_id"] == "SCH042"
    assert m["sensor_id"] == "SENSOR-DB1-017"
    assert m["building_name"] == "Block A"
    assert m["level"] == "2"
    assert m["room_name"] == "Electrical Room 2-01"
    assert m["panel_name"] == "DB-2A"
    assert m["brick_building_uri"] == "urn:brick:site:SCH042:building:Block_A"
    assert m["brick_room_uri"] == "urn:brick:site:SCH042:room:Electrical_Room_2-01"
    assert m["brick_equipment_uri"] == "urn:brick:site:SCH042:equip:DB-2A"
    assert m["brick_equipment_class"] == "brick:Breaker_Panel"
    assert m["alarm_point_uri"].endswith("SENSOR-DB1-017_Power_Alarm")
    assert m["status_point_uri"].endswith("SENSOR-DB1-017_Status")
    assert m["voltage_point_uri"].endswith("SENSOR-DB1-017_Voltage")

    nodes, edges = extract_kg_nodes_and_edges(TTL_PATH)
    assert len(nodes) >= 10
    feeds_edges = [(e["source_id"], e["target_id"]) for e in edges if e["relation_type"] == "FEEDS"]
    assert ("urn:brick:site:SCH042:equip:MSB-A", "urn:brick:site:SCH042:equip:DB-2A") in feeds_edges
    assert ("urn:brick:site:SCH042:equip:DB-2A", "urn:brick:site:SCH042:equip:UPS-2A") in feeds_edges


# -----------------------------------------------------------------------------
# 2. Standard Webhooks Security & Replay Protection
# -----------------------------------------------------------------------------

def test_standard_webhooks_signature_valid_rotated_tampered_and_expired() -> None:
    body = b'{"hello":"world"}'
    now = int(time.time())
    headers = sign_webhook_payload(TEST_SECRET, body, webhook_id="msg_1", webhook_timestamp=now)

    # Valid
    verify_webhook_signature(
        secret=TEST_SECRET,
        raw_body=body,
        webhook_id=headers["webhook-id"],
        webhook_timestamp=headers["webhook-timestamp"],
        webhook_signature=headers["webhook-signature"],
        now_epoch=now,
    )

    # Rotated multi-signature header
    rotated_sig = f"v1,invalidBase64Sig== {headers['webhook-signature']}"
    verify_webhook_signature(
        secret=TEST_SECRET,
        raw_body=body,
        webhook_id=headers["webhook-id"],
        webhook_timestamp=headers["webhook-timestamp"],
        webhook_signature=rotated_sig,
        now_epoch=now,
    )

    # Tampered body
    with pytest.raises(WebhookVerificationError):
        verify_webhook_signature(
            secret=TEST_SECRET,
            raw_body=b'{"hello":"tampered"}',
            webhook_id=headers["webhook-id"],
            webhook_timestamp=headers["webhook-timestamp"],
            webhook_signature=headers["webhook-signature"],
            now_epoch=now,
        )

    # Expired timestamp (> 300s)
    expired_ts = now - 600
    expired_sig = compute_signature(TEST_SECRET, "msg_old", str(expired_ts), body)
    with pytest.raises(WebhookVerificationError):
        verify_webhook_signature(
            secret=TEST_SECRET,
            raw_body=body,
            webhook_id="msg_old",
            webhook_timestamp=str(expired_ts),
            webhook_signature=expired_sig,
            now_epoch=now,
        )


# -----------------------------------------------------------------------------
# 3. End-to-End FastAPI Ingestion, Idempotency, Quarantine, Simulation & KG
# -----------------------------------------------------------------------------

async def _post_signed(client: httpx.AsyncClient, payload: dict, *, timestamp: int | None = None):
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = sign_webhook_payload(TEST_SECRET, raw_body, webhook_timestamp=timestamp)
    headers["Content-Type"] = "application/json"
    return await client.post("/v1/power-events", content=raw_body, headers=headers)


async def test_api_end_to_end_ingestion_dedup_quarantine_sim_and_gold(test_app) -> None:
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Reject unsigned / expired request
        ev_loss = _make_power_event(
            event_id="evt-sch042-0001",
            event_time="2026-11-30T06:30:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
        )
        bad_resp = await _post_signed(client, ev_loss, timestamp=int(time.time()) - 900)
        assert bad_resp.status_code == 401

        # 2. Ingest POWER_LOSS
        resp1 = await _post_signed(client, ev_loss)
        assert resp1.status_code == 200
        b1 = resp1.json()
        assert b1["status"] == "accepted"
        assert b1["deduplicated"] is False
        assert b1["brick_context"]["equipment_uri"] == "urn:brick:site:SCH042:equip:DB-2A"
        assert b1["enrichment_latency_ms"] < 50.0

        # 3. Ingest POWER_RESTORED (420 seconds later)
        ev_restored = _make_power_event(
            event_id="evt-sch042-0002",
            event_time="2026-11-30T06:37:00Z",
            power_status="ON",
            alert_type="POWER_RESTORED",
            voltage_v=230.4,
        )
        resp2 = await _post_signed(client, ev_restored)
        assert resp2.status_code == 200
        assert resp2.json()["status"] == "accepted"

        # 4. Idempotency check: replay same (source, id) with fresh signature -> 200 deduplicated
        resp_dup = await _post_signed(client, ev_loss)
        assert resp_dup.status_code == 200
        assert resp_dup.json()["status"] == "duplicate"
        assert resp_dup.json()["deduplicated"] is True

        # 5. Unmapped sensor -> quarantined, raw Bronze still persisted
        ev_unknown = _make_power_event(
            event_id="evt-unknown-0001",
            event_time="2026-11-30T06:40:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
            sensor_id="SENSOR-UNMAPPED-999",
        )
        resp_q = await _post_signed(client, ev_unknown)
        assert resp_q.status_code == 200
        assert resp_q.json()["status"] == "quarantined"
        assert resp_q.json()["quarantined"] is True
        assert test_app.state.store.has_raw_event("//iot-platform/schools/SCH042", "evt-unknown-0001")

        # 6. Simulated event -> isolated from live stream & production Gold rollups
        ev_sim = _make_power_event(
            event_id="evt-sim-0001",
            event_time="2026-11-30T06:45:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
            simulated=True,
        )
        resp_sim = await _post_signed(client, ev_sim)
        assert resp_sim.status_code == 200
        published = test_app.state.worker.published_hot_path
        live_streams = [s for s, _ in published if s == "cde:building:power:enriched"]
        sim_streams = [s for s, _ in published if s == "cde:building:power:simulated"]
        assert len(live_streams) == 2
        assert len(sim_streams) == 1

        # 7. Inventory & Sensor status endpoints
        inv = await client.get("/v1/sensors?school_id=SCH042")
        assert inv.status_code == 200
        assert inv.json()["count"] == 1

        st = await client.get("/v1/sensors/SENSOR-DB1-017/status")
        assert st.status_code == 200
        assert st.json()["brick_context"]["room_uri"] == "urn:brick:site:SCH042:room:Electrical_Room_2-01"

        # 8. Cursor-paginated historical events (filter simulated=false -> exactly 2 deduplicated events)
        p1 = await client.get("/v1/power-events?school_id=SCH042&simulated=false&limit=1")
        assert p1.status_code == 200
        assert p1.json()["count"] == 1
        assert p1.json()["next_cursor"] is not None

        p2 = await client.get(
            f"/v1/power-events?school_id=SCH042&simulated=false&limit=1&cursor={p1.json()['next_cursor']}"
        )
        assert p2.status_code == 200
        assert p2.json()["count"] == 1
        assert p2.json()["next_cursor"] is None

        # 9. Gold Datamart endpoint matches samples/gold_datamart_SCH042.json exactly
        gold_resp = await client.get("/v1/datamart/schools/SCH042/summary?building_id=Block_A&granularity=HOURLY")
        assert gold_resp.status_code == 200
        expected_sample = json.loads((BASE_DIR / "samples" / "gold_datamart_SCH042.json").read_text(encoding="utf-8"))
        assert gold_resp.json() == expected_sample

        # Building alias endpoint also resolves
        alias_resp = await client.get("/v1/datamart/buildings/Block_A/summary?granularity=HOURLY")
        assert alias_resp.status_code == 200
        assert alias_resp.json() == expected_sample

        # 10. Knowledge Graph (kg) multi-hop impact & root-cause traversal
        impact = await client.get("/v1/kg/assets/urn:brick:site:SCH042:equip:DB-2A/impact")
        assert impact.status_code == 200
        assert impact.json()["impacted_count"] == 1
        assert impact.json()["impacted_assets"][0]["label"] == "UPS-2A"

        root_cause = await client.get("/v1/kg/assets/urn:brick:site:SCH042:equip:DB-2A/root-cause")
        assert root_cause.status_code == 200
        assert root_cause.json()["upstream_count"] == 1
        assert root_cause.json()["upstream_assets"][0]["label"] == "MSB-A"


# -----------------------------------------------------------------------------
# 4. Cold Path Lakehouse ETL & Cross-Hour Downtime Clamping
# -----------------------------------------------------------------------------

def test_cold_path_bronze_silver_gold_etl_and_cross_hour_downtime(tmp_path: Path) -> None:
    bronze_dir = tmp_path / "lake-raw" / "building" / "power" / "dt=2026-11-30"
    bronze_dir.mkdir(parents=True, exist_ok=True)

    # Write duplicate .json.gz + cross-hour outage + unmapped sensor
    ev_a = _make_power_event(
        event_id="evt-cross-1",
        event_time="2026-11-30T05:55:00Z",
        power_status="OFF",
        alert_type="POWER_LOSS",
        voltage_v=0.0,
    )
    ev_b = _make_power_event(
        event_id="evt-cross-2",
        event_time="2026-11-30T06:05:00Z",
        power_status="ON",
        alert_type="POWER_RESTORED",
        voltage_v=230.0,
    )
    ev_unmapped = _make_power_event(
        event_id="evt-unmapped-1",
        event_time="2026-11-30T06:10:00Z",
        power_status="OFF",
        alert_type="POWER_LOSS",
        voltage_v=0.0,
        sensor_id="SENSOR-BAD-001",
    )

    (bronze_dir / "batch1.json.gz").write_bytes(
        gzip.compress("\n".join([json.dumps(ev_a), json.dumps(ev_a), json.dumps(ev_b)]).encode("utf-8"))
    )
    (bronze_dir / "batch2.jsonl").write_text(json.dumps(ev_unmapped) + "\n", encoding="utf-8")

    dim_parquet = tmp_path / "dim_brick_entities.parquet"
    export_mappings_to_parquet(extract_brick_mappings(TTL_PATH), dim_parquet)

    silver_dir = tmp_path / "lake-curated" / "building" / "power"
    stats = run_bronze_to_silver(
        bronze_root=tmp_path / "lake-raw" / "building" / "power",
        dim_parquet_path=dim_parquet,
        silver_root=silver_dir,
    )
    assert stats == {
        "raw_read": 4,
        "deduplicated": 3,
        "curated_written": 2,
        "quarantined_written": 1,
    }

    gold_dir = tmp_path / "lake-publish" / "building_datamart"
    gold_rows = run_silver_to_gold(
        silver_events_dir=silver_dir / "events",
        gold_root=gold_dir,
    )

    hourly = {r["time_bucket"]: r for r in gold_rows if r["granularity"] == "HOURLY"}
    daily = {r["time_bucket"]: r for r in gold_rows if r["granularity"] == "DAILY"}

    # 05:55 -> 06:05 = 300s clamped into 05:00Z hour, 300s clamped into 06:00Z hour, 600s in daily bucket
    assert hourly["2026-11-30T05:00:00Z"]["downtime_seconds"] == 300
    assert hourly["2026-11-30T06:00:00Z"]["downtime_seconds"] == 300
    assert daily["2026-11-30T00:00:00Z"]["downtime_seconds"] == 600


def test_sample_artifacts_and_postman_collection_integrity() -> None:
    sample_json_path = BASE_DIR / "samples" / "gold_datamart_SCH042.json"
    sample_csv_path = BASE_DIR / "samples" / "gold_datamart_SCH042.csv"
    assert sample_json_path.exists()
    assert sample_csv_path.exists()

    sample_json = json.loads(sample_json_path.read_text(encoding="utf-8"))
    with sample_csv_path.open("r", encoding="utf-8") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert len(csv_rows) == 1
    assert csv_rows[0]["school_id"] == sample_json["school_id"]
    assert int(csv_rows[0]["downtime_seconds"]) == 420
    assert float(csv_rows[0]["avg_voltage_v"]) == 115.2

    # Validate Postman v2.1 collection & both Local + Kong environments
    coll = json.loads((BASE_DIR / "postman" / "CDE_Brick_Pipeline.postman_collection.json").read_text(encoding="utf-8"))
    env_local = json.loads((BASE_DIR / "postman" / "CDE_Local.postman_environment.json").read_text(encoding="utf-8"))
    env_kong = json.loads((BASE_DIR / "postman" / "CDE_Kong_Gateway.postman_environment.json").read_text(encoding="utf-8"))
    assert coll["info"]["schema"].endswith("/v2.1.0/collection.json")
    assert len(coll["item"]) == 24
    power_post_items = [
        i
        for i in coll["item"]
        if i["request"]["method"] == "POST" and "power-events" in i["request"]["url"]["raw"]
    ]
    assert len(power_post_items) == 4
    for item in power_post_items:
        prereq = [e for e in item["event"] if e["listen"] == "prerequest"]
        assert len(prereq) == 1
        script_text = "\n".join(prereq[0]["script"]["exec"])
        assert "pm.variables.replaceIn" in script_text
        assert "HmacSHA256" in script_text
    assert {"base_url", "api_key", "webhook_secret", "school_id", "building_id", "sensor_id"}.issubset(
        {v["key"] for v in env_local["values"]}
    )
    kong_map = {v["key"]: v["value"] for v in env_kong["values"]}
    assert kong_map["base_url"] == "http://localhost:8088"
    assert kong_map["api_key"] == "cde-building-power-key-2026"


async def test_phase2_etl_endpoint_and_imops_hotpath_bridge(test_app) -> None:
    from src.hotpath_bridge import build_imops_incident_payload

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        ev1 = _make_power_event(
            event_id="evt-p2-1",
            event_time="2026-11-30T06:30:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
        )
        ev2 = _make_power_event(
            event_id="evt-p2-2",
            event_time="2026-11-30T06:37:00Z",
            power_status="ON",
            alert_type="POWER_RESTORED",
            voltage_v=230.4,
        )
        assert (await _post_signed(client, ev1)).status_code == 200
        assert (await _post_signed(client, ev2)).status_code == 200

        # Auto-refreshed Gold rollups should already be populated in store
        assert len(test_app.state.store.gold_rollups) >= 2

        # On-demand Medallion Lakehouse ETL endpoint
        etl_resp = await client.post("/v1/etl/run")
        assert etl_resp.status_code == 200
        etl_body = etl_resp.json()
        assert etl_body["status"] == "completed"
        assert etl_body["bronze_to_silver"]["curated_written"] == 2
        assert etl_body["gold_rollups_written"] >= 2

    # Verify i-MOPS bridge translation (live POWER_LOSS -> incident; simulated & POWER_RESTORED -> None)
    published = test_app.state.worker.published_hot_path
    loss_payload = build_imops_incident_payload(published[0][1])
    assert loss_payload is not None
    assert loss_payload["incident_type"] == "BUILDING_POWER_LOSS"
    assert loss_payload["site_name"] == "SCH042"
    assert loss_payload["device_name"] == "DB-2A"

    restored_payload = build_imops_incident_payload(published[1][1])
    assert restored_payload is None

    sim_envelope = {
        "event": _make_power_event(
            event_id="evt-sim-bridge",
            event_time="2026-11-30T06:45:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
            simulated=True,
        ),
        "brick_context": published[0][1]["brick_context"],
    }
    assert build_imops_incident_payload(sim_envelope) is None


async def test_optergy_p864_brick_ontology_kg_and_smart_building_etl(tmp_path: Path) -> None:
    optergy_ttl = BASE_DIR / "ontology" / "optergy_bacnet.ttl"
    report = validate_brick_ttl(optergy_ttl)
    assert report.valid, f"Optergy Brick validation failed: {report.shacl_report_text} / {report.brickschema_report_text}"

    # Multi-ontology directory sync loads SCH042 Power (1) + OPTERGY-SDC (12) + Proscalar (6) + SICC SOV_38ALT (22) + Niagara MoE (16) + Hikvision MoE (4) = 61 sensors
    all_mappings = extract_brick_mappings(BASE_DIR / "ontology")
    assert len(all_mappings) == 61
    optergy_mappings = [m for m in all_mappings if m["school_id"] == "OPTERGY-SDC"]
    assert len(optergy_mappings) == 12

    ai101 = next(m for m in optergy_mappings if m["sensor_id"] == "AI-101")
    assert ai101["primary_point_class"] == "brick:Air_Temperature_Sensor"
    assert ai101["bacnet_object_id"] == "analog-input:101"
    assert ai101["subsystem"] == "bacnet_environmental"

    bi1 = next(m for m in optergy_mappings if m["sensor_id"] == "BI-1")
    assert bi1["primary_point_class"] == "brick:Water_Alarm"
    assert bi1["subsystem"] == "bacnet_safety_security"

    # Spin up app seeded from the full ontology/ directory
    cfg = Settings(
        storage_backend="memory",
        webhook_secret=TEST_SECRET,
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(BASE_DIR / "ontology"),
    )
    store = MemoryStore(ttl_path=BASE_DIR / "ontology")
    # Simulate untouched readings from silver.bacnet_sensor_history (same shape as Optergy fixture)
    store.bacnet_readings = [
        {
            "site_name": "Malaysia International Trade and Exhibition Centre",
            "sensor_id": "AI-101",
            "sensor_name": "BW-INT-M (WIRELESS AIR TOUCH DISPLAY)",
            "metric": "Temperature",
            "value": 23.4,
            "unit": "°C",
            "display_text": "23.4 °C",
            "severity": "normal",
            "is_triggered": False,
            "is_alarm": False,
            "updated_at": "2026-12-02T06:10:00Z",
        },
        {
            "site_name": "Malaysia International Trade and Exhibition Centre",
            "sensor_id": "AI-101",
            "sensor_name": "BW-INT-M (WIRELESS AIR TOUCH DISPLAY)",
            "metric": "Temperature",
            "value": 24.6,
            "unit": "°C",
            "display_text": "24.6 °C",
            "severity": "normal",
            "is_triggered": False,
            "is_alarm": False,
            "updated_at": "2026-12-02T06:20:00Z",
        },
        {
            "site_name": "Malaysia International Trade and Exhibition Centre",
            "sensor_id": "BI-1",
            "sensor_name": "WD3 (WATER LEAK)",
            "metric": "Water detected",
            "value": 1,
            "unit": "",
            "display_text": "Water Detected",
            "severity": "alarm",
            "is_triggered": True,
            "is_alarm": True,
            "updated_at": "2026-12-02T06:25:00Z",
        },
    ]
    app = create_app(settings=cfg, store=store)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Inventory filters by site & subsystem
        s_all = await client.get("/v1/sensors?school_id=OPTERGY-SDC")
        assert s_all.status_code == 200
        assert s_all.json()["count"] == 12

        s_env = await client.get("/v1/sensors?school_id=OPTERGY-SDC&subsystem=bacnet_environmental")
        assert s_env.status_code == 200
        assert s_env.json()["count"] == 5

        # 2. KG impact traversal from Optergy P864 controller finds all 3 downstream sensor banks
        kg_resp = await client.get("/v1/kg/assets/urn:brick:site:OPTERGY-SDC:equip:P864-864077/impact")
        assert kg_resp.status_code == 200
        assert kg_resp.json()["impacted_count"] == 3

        # 3. Trigger BACnet -> Brick -> smart_building Gold ETL
        etl_resp = await client.post("/v1/etl/run-bacnet")
        assert etl_resp.status_code == 200
        assert etl_resp.json()["gold_rollups_written"] == 4  # 2 sensors x (HOURLY + DAILY)

        # 4. Query Brick-enriched Optergy BACnet Gold Datamart summary
        summary = await client.get("/v1/datamart/bacnet/OPTERGY-SDC/summary?granularity=HOURLY")
        assert summary.status_code == 200
        body = summary.json()
        assert body["site_code"] == "OPTERGY-SDC"
        assert body["sensor_count"] == 2
        by_id = {p["sensor_id"]: p for p in body["metrics_by_point"]}
        assert by_id["AI-101"]["brick_point_class"] == "brick:Air_Temperature_Sensor"
        assert by_id["AI-101"]["avg_value"] == 24.0
        assert by_id["BI-1"]["brick_point_class"] == "brick:Water_Alarm"
        assert by_id["BI-1"]["alarm_count"] == 1


def test_grafana_smart_building_dashboard_json_integrity() -> None:
    dash_path = (
        BASE_DIR.parent
        / "grafana"
        / "provisioning"
        / "dashboards"
        / "definitions"
        / "datamart"
        / "cde-smart-building-datamart.json"
    )
    assert dash_path.exists()
    dash = json.loads(dash_path.read_text(encoding="utf-8"))
    assert dash["uid"] == "cde-smart-building-datamart"
    data_panels = [p for p in dash["panels"] if p["type"] != "row"]
    assert len(data_panels) == 18
    sql_blobs = []
    for p in data_panels:
        assert p["datasource"]["uid"] == "CDESecurityDataMart"
        for t in p["targets"]:
            assert t["datasource"]["uid"] == "CDESecurityDataMart"
            sql_blobs.append(t["rawSql"])
    combined_sql = "\n".join(sql_blobs)
    for required_table in (
        "ontology.brick_entity_mapping",
        "kg.nodes",
        "kg.edges",
        "raw.power_events",
        "silver.sensor_latest_status",
        "silver.fact_power_events",
        "smart_building.gold_building_telemetry_rollups",
        "smart_building.gold_bacnet_telemetry_rollups",
        "smart_building.gold_proscalar_telemetry_rollups",
        "smart_building.gold_sicc_va_rollups",
        "smart_building.gold_cross_vertical_correlations",
    ):
        assert required_table in combined_sql


async def test_phase4_proscalar_brick_and_cross_vertical_correlation(tmp_path: Path) -> None:
    proscalar_ttl = BASE_DIR / "ontology" / "proscalar_access_fire.ttl"
    report = validate_brick_ttl(proscalar_ttl)
    assert report.valid, f"Proscalar Brick validation failed: {report.shacl_report_text} / {report.brickschema_report_text}"

    cfg = Settings(
        storage_backend="memory",
        webhook_secret=TEST_SECRET,
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(BASE_DIR / "ontology"),
    )
    store = MemoryStore(ttl_path=BASE_DIR / "ontology")
    app = create_app(settings=cfg, store=store)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Verify cross-vertical multi-hop KG traversal (DB-2A -> Proscalar controllers -> CV485 reader)
        impact = await client.get("/v1/kg/assets/urn:brick:site:SCH042:equip:DB-2A/impact")
        assert impact.status_code == 200
        impact_labels = {a["label"]: a["hop"] for a in impact.json()["impacted_assets"]}
        assert impact_labels["UPS-2A"] == 1
        assert impact_labels["OT-CTR-MAIN GATE"] == 1
        assert impact_labels["OT-CTR-DOOR 1"] == 1
        assert impact_labels["CV485 (Controller 178)"] == 2

        root_cause = await client.get("/v1/kg/assets/urn:brick:site:SCH042:equip:PROSCALAR-178-CV485/root-cause")
        assert root_cause.status_code == 200
        upstream_labels = {a["label"]: a["hop"] for a in root_cause.json()["upstream_assets"]}
        assert upstream_labels["OT-CTR-MAIN GATE"] == 1
        assert upstream_labels["DB-2A"] == 2
        assert upstream_labels["MSB-A"] == 3

        # 2. Ingest Building POWER_LOSS on DB-2A at 06:30:00Z
        ev_loss = _make_power_event(
            event_id="evt-p4-loss-01",
            event_time="2026-11-30T06:30:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
        )
        assert (await _post_signed(client, ev_loss)).status_code == 200

        # 3. Ingest native Proscalar code 1000 (AC Power Failure) 12s later on OT-CTR-MAIN GATE (hop 1)
        p_1000 = {
            "type": "event.publish",
            "timestamp": "2026-11-30T06:30:15Z",
            "data": {
                "id": "proscalar-1000-01",
                "eventTimestamp": "2026-11-30T06:30:12Z",
                "eventCode": "1000",
                "eventSourceName": "OT-CTR-MAIN GATE",
                "eventPointName": "Main Enclosure Power",
                "message": "Controller AC Power Failure ACTIVE.",
            },
        }
        r1 = await client.post("/v1/proscalar/events", json=p_1000)
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["status"] == "accepted"
        assert b1["brick_context"]["equipment_class"] == "brick:Access_Control_Equipment"
        assert b1["brick_context"]["point_class"] == "brick:Power_Alarm"
        assert b1["correlations_detected"] == 1
        assert b1["root_cause_correlations"][0]["confidence"] == "HIGH"
        assert b1["root_cause_correlations"][0]["hop_distance"] == 1

        # 4. Duplicate Proscalar event returns 200 deduplicated
        r1_dup = await client.post("/v1/proscalar/events", json=p_1000)
        assert r1_dup.status_code == 200
        assert r1_dup.json()["deduplicated"] is True

        # 5. Ingest native Proscalar code 4001 (Reader Tamper on CV485, hop 2) + code 12008 (Fire Group)
        p_4001 = {
            "type": "event.publish",
            "timestamp": "2026-11-30T06:30:20Z",
            "data": {
                "id": "proscalar-4001-01",
                "eventTimestamp": "2026-11-30T06:30:18Z",
                "eventCode": "4001",
                "eventSourceName": "178",
                "eventPointName": "CV485",
                "message": "Logical Reader Tamper ACTIVE.",
            },
        }
        r2 = await client.post("/v1/proscalar/events", json=p_4001)
        assert r2.status_code == 200
        assert r2.json()["brick_context"]["equipment_class"] == "brick:Access_Reader"
        assert r2.json()["root_cause_correlations"][0]["hop_distance"] == 2
        assert r2.json()["root_cause_correlations"][0]["confidence"] == "HIGH"

        p_fire = {
            "type": "alarm.publish",
            "timestamp": "2026-11-30T06:32:00Z",
            "data": {
                "alarmGroupId": "proscalar-fire-01",
                "groupEventCode": "12008",
                "name": "FIRE SIGNAL ALARM GROUP",
                "msg": "Alarm Monitoring Group Alarm. Alarm Zone OT-OPEN AREA",
                "eventSourceName": "OT-CTR-DOOR 1",
                "eventTimestamp": "2026-11-30T06:31:58Z",
            },
        }
        r3 = await client.post("/v1/proscalar/events", json=p_fire)
        assert r3.status_code == 200
        assert r3.json()["brick_context"]["equipment_class"] == "brick:Fire_Alarm_Control_Panel"
        assert r3.json()["brick_context"]["point_class"] == "brick:Fire_Alarm"

        # 6. Query Cross-Vertical KG Correlations endpoint
        corr_resp = await client.get("/v1/kg/correlations?confidence=HIGH")
        assert corr_resp.status_code == 200
        assert corr_resp.json()["count"] == 2

        # 7. Query Proscalar Brick Gold Datamart summary
        summary = await client.get("/v1/datamart/proscalar/SCH042/summary?granularity=HOURLY")
        assert summary.status_code == 200
        s_body = summary.json()
        assert s_body["point_count"] == 3
        by_pt = {p["sensor_id"]: p for p in s_body["metrics_by_point"]}
        assert by_pt["Main Enclosure Power"]["power_fail_count"] == 1
        assert by_pt["CV485"]["tamper_count"] == 1
        assert by_pt["FIRE SIGNAL ALARM GROUP"]["fire_alarm_count"] == 1


async def test_phase5_sicc_video_analytics_brick_and_correlations(tmp_path: Path) -> None:
    sicc_ttl = BASE_DIR / "ontology" / "sicc_video_analytics.ttl"
    report = validate_brick_ttl(sicc_ttl)
    assert report.valid, f"SICC Brick validation failed: {report.shacl_report_text} / {report.brickschema_report_text}"
    assert "Surveillance_Camera" in report.brick_classes_checked
    assert "Smoke_Detection_Alarm" in report.brick_classes_checked
    assert "Occupancy_Status" in report.brick_classes_checked
    assert "Network_Video_Recorder" in report.brick_classes_checked

    sicc_mappings = extract_brick_mappings(sicc_ttl)
    va_mappings = [m for m in sicc_mappings if str(m["subsystem"]).startswith("sicc_va")]
    assert len(va_mappings) == 21
    assert len(sicc_mappings) == 22  # 21 VA points + 1 SOV-DB-L1 power point

    cfg = Settings(
        storage_backend="memory",
        webhook_secret=TEST_SECRET,
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(BASE_DIR / "ontology"),
    )
    store = MemoryStore(ttl_path=BASE_DIR / "ontology")
    app = create_app(settings=cfg, store=store)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Verify multi-hop Power -> NVR -> 18 Surveillance Cameras KG traversal (19 assets)
        impact = await client.get("/v1/kg/assets/urn:brick:site:SOV_38ALT:equip:SOV-DB-L1/impact")
        assert impact.status_code == 200
        assert impact.json()["impacted_count"] == 19
        by_label = {a["label"]: a["hop"] for a in impact.json()["impacted_assets"]}
        assert by_label["SOV 38ALT NVR & PoE Switch 01"] == 1
        assert by_label["SOV 38ALT Main Gate"] == 2
        assert by_label["SOV 38ALT L4 ICC 01"] == 2

        root_cause = await client.get("/v1/kg/assets/urn:brick:site:SOV_38ALT:equip:CAM-Main_Gate/root-cause")
        assert root_cause.status_code == 200
        upstream = {a["label"]: a["hop"] for a in root_cause.json()["upstream_assets"]}
        assert upstream["SOV 38ALT NVR & PoE Switch 01"] == 1
        assert upstream["SOV-DB-L1"] == 2

        # 2. Ingest native SICC VA SMOKING at Main Gate
        ev_smoke = {
            "event_id": "sicc-test-smoke-01",
            "site": "SOV @ 38ALT",
            "deviceName": "SOV 38ALT Main Gate VA SMOKING",
            "incidentType": "SMOKING",
            "timestamp": 1796020200,
            "mode": "incident",
            "metadata": {
                "source": "vizzio_va",
                "webhook": "smoking_sov_38alt_main_gate",
                "associatedCamera": "SOV 38ALT Main Gate",
            },
        }
        r1 = await client.post("/v1/sicc/events", json=ev_smoke)
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["status"] == "accepted"
        assert b1["site_code"] == "SOV_38ALT"
        assert b1["brick_context"]["equipment_class"] == "brick:Surveillance_Camera"
        assert b1["brick_context"]["point_class"] == "brick:Smoke_Detection_Alarm"

        # Duplicate idempotency
        r1_dup = await client.post("/v1/sicc/events", json=ev_smoke)
        assert r1_dup.status_code == 200
        assert r1_dup.json()["deduplicated"] is True

        # 3. Ingest native SICC VA FIRE at Main Gate 45s later -> same-zone HIGH escalation correlation
        ev_fire = {
            "event_id": "sicc-test-fire-01",
            "site": "SOV @ 38ALT",
            "deviceName": "SOV 38ALT Main Gate VA FIRE",
            "incidentType": "FIRE",
            "timestamp": 1796020245,
            "mode": "incident",
            "metadata": {
                "source": "vizzio_va",
                "webhook": "fire_sov_38alt_main_gate",
                "associatedCamera": "SOV 38ALT Main Gate",
            },
        }
        r2 = await client.post("/v1/sicc/events", json=ev_fire)
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["status"] == "accepted"
        assert b2["brick_context"]["point_class"] == "brick:Fire_Alarm"
        assert b2["correlations_detected"] >= 1
        assert b2["root_cause_correlations"][0]["confidence"] == "HIGH"
        assert b2["root_cause_correlations"][0]["root_cause_alert_type"] == "SMOKING"

        # 4. Ingest L4 ICC 01 CROWDING (Occupancy_Status) & unmapped webhook (quarantined)
        ev_crowd = {
            "event_id": "sicc-test-crowd-01",
            "site": "SOV @ 38ALT",
            "deviceName": "SOV 38ALT L4 ICC 01 VA CROWDING",
            "incidentType": "CROWDING",
            "timestamp": 1796020290,
            "mode": "incident",
            "metadata": {
                "source": "vizzio_va",
                "webhook": "crowding_sov_38alt_l4_icc_1",
                "associatedCamera": "SOV 38ALT L4 ICC 01",
            },
        }
        r3 = await client.post("/v1/sicc/events", json=ev_crowd)
        assert r3.status_code == 200
        assert r3.json()["brick_context"]["point_class"] == "brick:Occupancy_Status"

        ev_unknown = {
            "event_id": "sicc-test-unknown-01",
            "site": "SOV @ 38ALT",
            "deviceName": "UNMAPPED CAMERA",
            "incidentType": "LOITERING",
            "timestamp": 1796020300,
            "metadata": {"webhook": "loitering_unknown_cam_99"},
        }
        rq = await client.post("/v1/sicc/events", json=ev_unknown)
        assert rq.status_code == 200
        assert rq.json()["status"] == "quarantined"

        # 5. Power Loss on SOV-DB-L1 -> CAMERA_OFFLINE on Main Gate (2-hop FEEDS* correlation)
        ev_pwr = _make_power_event(
            event_id="evt-sov-db-loss-01",
            event_time="2026-11-30T06:35:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
            sensor_id="SENSOR-SOV-DB-L1",
            school_id="SOV_38ALT",
        )
        assert (await _post_signed(client, ev_pwr)).status_code == 200

        ev_offline = {
            "event_id": "sicc-test-offline-01",
            "site": "SOV @ 38ALT",
            "deviceName": "SOV 38ALT Main Gate CAMERA OFFLINE",
            "incidentType": "CAMERA_OFFLINE",
            "timestamp": "2026-11-30T06:35:20Z",
            "mode": "incident",
            "metadata": {
                "source": "vizzio_va",
                "associatedCamera": "SOV 38ALT Main Gate",
            },
        }
        r_off = await client.post("/v1/sicc/events", json=ev_offline)
        assert r_off.status_code == 200
        off_corrs = [
            c for c in r_off.json()["root_cause_correlations"] if c["root_cause_vertical"] == "building_power"
        ]
        assert len(off_corrs) == 1
        assert off_corrs[0]["hop_distance"] == 2
        assert off_corrs[0]["confidence"] == "HIGH"

        # 6. Trigger SICC ETL & Query SICC Brick Gold Datamart summary
        etl_resp = await client.post("/v1/etl/run-sicc")
        assert etl_resp.status_code == 200
        assert etl_resp.json()["gold_rollups_written"] >= 6

        summary = await client.get("/v1/datamart/sicc/SOV_38ALT/summary?granularity=HOURLY")
        assert summary.status_code == 200
        s_body = summary.json()
        assert s_body["site_code"] == "SOV_38ALT"
        assert s_body["point_count"] >= 3
        by_pt = {p["sensor_id"]: p for p in s_body["metrics_by_point"]}
        assert by_pt["smoking_sov_38alt_main_gate"]["smoking_count"] == 1
        assert by_pt["fire_sov_38alt_main_gate"]["fire_count"] == 1
        assert by_pt["crowding_sov_38alt_l4_icc_1"]["crowding_count"] == 1


async def test_cr2_direct_structured_audit_emission_from_building_api(tmp_path: Path) -> None:
    cfg = Settings(
        storage_backend="memory",
        webhook_secret=TEST_SECRET,
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        cr2_audit_enabled=False,
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(BASE_DIR / "ontology"),
    )
    store = MemoryStore(ttl_path=BASE_DIR / "ontology")
    app = create_app(settings=cfg, store=store)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Expired HMAC -> error audit with real X-Forwarded-For & Kong X-Consumer-Username
        ev_loss = _make_power_event(
            event_id="evt-cr2-audit-01",
            event_time="2026-12-09T06:30:00Z",
            power_status="OFF",
            alert_type="POWER_LOSS",
            voltage_v=0.0,
        )
        raw_body = json.dumps(ev_loss, separators=(",", ":")).encode("utf-8")
        expired_headers = sign_webhook_payload(TEST_SECRET, raw_body, webhook_timestamp=int(time.time()) - 900)
        expired_headers.update(
            {
                "Content-Type": "application/json",
                "X-Forwarded-For": "203.0.113.55, 10.0.0.1",
                "X-Consumer-Username": "cde-building-power-client",
            }
        )
        r_bad = await client.post("/v1/power-events", content=raw_body, headers=expired_headers)
        assert r_bad.status_code == 401

        # 2. Valid POWER_LOSS -> alert_sent audit
        ok_headers = sign_webhook_payload(TEST_SECRET, raw_body)
        ok_headers.update(
            {
                "Content-Type": "application/json",
                "X-Forwarded-For": "203.0.113.55",
                "X-Consumer-Username": "cde-building-power-client",
            }
        )
        r_ok = await client.post("/v1/power-events", content=raw_body, headers=ok_headers)
        assert r_ok.status_code == 200

        # 3. KG impact query -> data_access audit
        r_kg = await client.get(
            "/v1/kg/assets/urn:brick:site:SCH042:equip:DB-2A/impact",
            headers={"X-Forwarded-For": "198.51.100.77", "X-Consumer-Username": "ops.engineer.02"},
        )
        assert r_kg.status_code == 200

    emitted = list(app.state.cr2_audit.recent_events)
    assert len(emitted) == 3

    e_hmac, e_alert, e_kg = emitted
    assert e_hmac["component"] == "building-api"
    assert e_hmac["log_type"] == "error"
    assert e_hmac["result"] == "failure"
    assert e_hmac["reason"] == "invalid_or_expired_hmac_signature"
    assert e_hmac["source_ip"] == "203.0.113.55"
    assert e_hmac["user"] == "cde-building-power-client"

    assert e_alert["log_type"] == "alert_sent"
    assert e_alert["result"] == "success"
    assert e_alert["source_ip"] == "203.0.113.55"

    assert e_kg["log_type"] == "data_access"
    assert e_kg["user"] == "ops.engineer.02"
    assert e_kg["source_ip"] == "198.51.100.77"
    assert "whsec_" not in json.dumps(emitted)
