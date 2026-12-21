"""Automated tests for Niagara Power & Fire Monitoring (MoE Boys & Girls Schools) + Digital Twin."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from scripts.sync_brick_mapping import extract_brick_mappings, extract_kg_nodes_and_edges
from scripts.validate_brick import validate_brick_ttl
from src.api import create_app
from src.config import Settings
from src.hotpath_bridge import build_imops_incident_payload
from src.storage import MemoryStore

BASE_DIR = Path(__file__).resolve().parents[1]
ONTOLOGY_DIR = BASE_DIR / "ontology"
NIAGARA_TTL = ONTOLOGY_DIR / "niagara_moe_schools.ttl"


def _boys_payload(**overrides: str) -> dict:
    status_obj = {
        "Main_SCECO_Input_L1": "Phase Available",
        "Main_SCECO_Input_L2": "Phase Available",
        "Main_SCECO_Input_L3": "Phase Available",
        "UPS_Output_L1": "Phase Available",
        "UPS_Output_L2": "Phase Available",
        "UPS_Output_L3": "Phase Available",
        "Fire_Alarm_Status": "Normal",
        "Fire_Alarm_Panel_Power_Status": "Power Available",
    }
    status_obj.update(overrides)
    return {"Boys_School": {"System Status": status_obj}}


def _girls_payload(**overrides: str) -> dict:
    status_obj = {
        "Main_SCECO_Input_L1": "Phase Available",
        "Main_SCECO_Input_L2": "Phase Available",
        "Main_SCECO_Input_L3": "Phase Available",
        "UPS_Output_L1": "Phase Available",
        "UPS_Output_L2": "Phase Available",
        "UPS_Output_L3": "Phase Available",
        "Fire_Alarm_Status": "Normal",
        "Fire_Alarm_Panel_Power_Status": "Power Available",
    }
    status_obj.update(overrides)
    return {"Girls_School": {"System Status": status_obj}}


@pytest.fixture()
def niagara_app(tmp_path: Path):
    cfg = Settings(
        storage_backend="memory",
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        mqtt_publish_enabled=False,
        niagara_stale_threshold_seconds=60,
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(ONTOLOGY_DIR),
    )
    store = MemoryStore(ttl_path=ONTOLOGY_DIR)
    return create_app(settings=cfg, store=store)


def test_niagara_brick_ontology_passes_shacl_and_extracts_16_sensors() -> None:
    report = validate_brick_ttl(NIAGARA_TTL)
    assert report.valid, (
        f"Niagara Brick validation failed: unknown={report.unknown_brick_classes}, "
        f"disjoint={report.disjoint_violations}, shacl={report.shacl_report_text}, "
        f"brickschema={report.brickschema_report_text}"
    )

    mappings = extract_brick_mappings(NIAGARA_TTL)
    assert len(mappings) == 16
    boys = [m for m in mappings if m["school_id"] == "MOE_BOYS_SCHOOL"]
    girls = [m for m in mappings if m["school_id"] == "MOE_GIRLS_SCHOOL"]
    assert len(boys) == 8
    assert len(girls) == 8

    nodes, edges = extract_kg_nodes_and_edges(NIAGARA_TTL)
    assert len(nodes) >= 30
    feeds = {(e["source_id"], e["target_id"]) for e in edges if e["relation_type"] == "FEEDS"}
    assert (
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer",
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS",
    ) in feeds
    assert (
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS",
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:Fire_Alarm_Panel",
    ) in feeds


async def test_niagara_cov_dedup_fault_transitions_mqtt_and_dt_endpoints(niagara_app) -> None:
    transport = httpx.ASGITransport(app=niagara_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Initial healthy Boys School snapshot -> 8 COV initial events + retained MQTT + 8 event publishes
        r1 = await client.post("/v1/niagara/power-status", json=_boys_payload())
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["status"] == "accepted"
        assert len(b1["schools"]) == 1
        s1 = b1["schools"][0]
        assert s1["school_id"] == "MOE_BOYS_SCHOOL"
        assert s1["points_received"] == 8
        assert s1["state_changes_detected"] == 8
        assert s1["overall_status"] == "NORMAL"
        assert s1["power_mode"] == "MAINS"
        assert s1["fire_alarm_active"] is False
        assert "schools/MOE_BOYS_SCHOOL/power/status" in s1["mqtt_published_topics"]

        silver_count_after_first = len(niagara_app.state.store.silver_events)
        mqtt_count_after_first = len(niagara_app.state.niagara.mqtt.published_messages)
        assert silver_count_after_first == 8
        assert mqtt_count_after_first == 9  # 1 retained snapshot + 8 point events

        # Verify retained flag on status topic vs non-retained on event topic
        status_msgs = [
            m
            for m in niagara_app.state.niagara.mqtt.published_messages
            if m["topic"] == "schools/MOE_BOYS_SCHOOL/power/status"
        ]
        assert len(status_msgs) == 1
        assert status_msgs[0]["retain"] is True
        assert status_msgs[0]["qos"] == 1

        # 2. Repeat identical 10s snapshot -> 0 state changes, NO duplicate Silver rows, NO MQTT spam
        r2 = await client.post("/v1/niagara/power-status", json=_boys_payload())
        assert r2.status_code == 200
        s2 = r2.json()["schools"][0]
        assert s2["state_changes_detected"] == 0
        assert s2["changed_points"] == []
        assert s2["mqtt_published_topics"] == []
        assert len(niagara_app.state.store.silver_events) == silver_count_after_first
        assert len(niagara_app.state.niagara.mqtt.published_messages) == mqtt_count_after_first

        # 3. Utility Mains L1 phase loss while UPS stays up -> ON_UPS_BATTERY (WARNING)
        r3 = await client.post(
            "/v1/niagara/power-status",
            json=_boys_payload(Main_SCECO_Input_L1="Phase Failure"),
        )
        assert r3.status_code == 200
        s3 = r3.json()["schools"][0]
        assert s3["state_changes_detected"] == 1
        assert s3["changed_points"] == ["Main_SCECO_Input_L1"]
        assert s3["power_mode"] == "ON_UPS_BATTERY"
        assert s3["overall_status"] == "WARNING"
        assert len(niagara_app.state.store.silver_events) == 9
        assert s3["mqtt_published_topics"] == [
            "schools/MOE_BOYS_SCHOOL/power/status",
            "schools/MOE_BOYS_SCHOOL/power/MOE-BOYS-SCECO-L1/events",
        ]

        # 4. Fire Alarm triggers -> CRITICAL + fire_alarm_active=True + iMOPS hotpath payload generated
        r4 = await client.post(
            "/v1/niagara/power-status",
            json=_boys_payload(Main_SCECO_Input_L1="Phase Failure", Fire_Alarm_Status="Alarm"),
        )
        assert r4.status_code == 200
        s4 = r4.json()["schools"][0]
        assert s4["state_changes_detected"] == 1
        assert s4["changed_points"] == ["Fire_Alarm_Status"]
        assert s4["fire_alarm_active"] is True
        assert s4["overall_status"] == "CRITICAL"

        last_hotpath_stream, last_hotpath_env = niagara_app.state.worker.published_hot_path[-1]
        assert last_hotpath_stream == "cde:building:power:enriched"
        imops_payload = build_imops_incident_payload(last_hotpath_env)
        assert imops_payload is not None
        assert imops_payload["incident_type"] == "BUILDING_FIRE_ALARM"
        assert imops_payload["device_id"] == "MOE-BOYS-FACP-ALARM"

        # 5. Digital Twin REST snapshot reflects exact state & raw vendor strings
        dt_boys = await client.get("/v1/schools/MOE_BOYS_SCHOOL/power-status")
        assert dt_boys.status_code == 200
        dt_body = dt_boys.json()
        assert dt_body["overall_status"] == "CRITICAL"
        assert dt_body["power_mode"] == "ON_UPS_BATTERY"
        assert dt_body["fire_alarm_active"] is True
        assert dt_body["is_stale"] is False
        assert dt_body["points"]["Main_SCECO_Input_L1"]["status"] == "OFF"
        assert dt_body["points"]["Main_SCECO_Input_L1"]["raw"] == "Phase Failure"
        assert dt_body["points"]["Fire_Alarm_Status"]["status"] == "ALARM"
        assert dt_body["points"]["Fire_Alarm_Status"]["raw"] == "Alarm"
        assert dt_body["points"]["UPS_Output_L1"]["status"] == "ON"

        # 6. Ingest Girls School via per-school alias endpoint & check all-schools DT endpoint
        r_girls = await client.post("/v1/niagara/power-status/MOE_GIRLS_SCHOOL", json=_girls_payload())
        assert r_girls.status_code == 200
        assert r_girls.json()["schools"][0]["school_id"] == "MOE_GIRLS_SCHOOL"

        dt_all = await client.get("/v1/schools/power-status")
        assert dt_all.status_code == 200
        assert dt_all.json()["count"] == 2
        by_school = {s["school_id"]: s for s in dt_all.json()["schools"]}
        assert by_school["MOE_BOYS_SCHOOL"]["overall_status"] == "CRITICAL"
        assert by_school["MOE_GIRLS_SCHOOL"]["overall_status"] == "NORMAL"

        # 7. Recovery back to normal
        r5 = await client.post("/v1/niagara/power-status", json=_boys_payload())
        assert r5.status_code == 200
        s5 = r5.json()["schools"][0]
        assert s5["state_changes_detected"] == 2
        assert s5["overall_status"] == "NORMAL"
        assert s5["power_mode"] == "MAINS"
        assert s5["fire_alarm_active"] is False

        # 8. KG impact traversal from Boys School Main SCECO Incomer reaches Main UPS (hop 1) and Fire Alarm Panel (hop 2)
        kg_impact = await client.get(
            "/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_SCECO_Incomer/impact"
        )
        assert kg_impact.status_code == 200
        hops = {a["label"]: a["hop"] for a in kg_impact.json()["impacted_assets"]}
        assert hops["Main UPS (Boys School)"] == 1
        assert hops["Fire Alarm Panel (Boys School)"] == 2

        # 9. Invalid payloads & unknown schools return clean 422 / 404
        bad = await client.post("/v1/niagara/power-status", json={"Unknown_School": {}})
        assert bad.status_code == 422
        missing = await client.get("/v1/schools/NON_EXISTENT/power-status")
        assert missing.status_code == 404


async def test_niagara_staleness_watchdog_and_recovery(niagara_app) -> None:
    svc = niagara_app.state.niagara
    t0 = datetime(2026, 12, 16, 2, 0, 0, tzinfo=timezone.utc)

    await svc.ingest_payload(_boys_payload(), now=t0)
    assert svc.get_school_status("MOE_BOYS_SCHOOL", now=t0 + timedelta(seconds=10)).is_stale is False

    # 90 seconds pass with no heartbeat (> 60s threshold) -> watchdog flags stale & publishes retained OFFLINE
    t_stale = t0 + timedelta(seconds=90)
    newly_stale = await svc.check_stale_schools(now=t_stale)
    assert newly_stale == ["MOE_BOYS_SCHOOL"]

    stale_snap = svc.get_school_status("MOE_BOYS_SCHOOL", now=t_stale)
    assert stale_snap.is_stale is True
    assert stale_snap.overall_status == "OFFLINE"
    assert stale_snap.power_mode == "UNKNOWN"

    last_mqtt = svc.mqtt.published_messages[-1]
    assert last_mqtt["topic"] == "schools/MOE_BOYS_SCHOOL/power/status"
    assert last_mqtt["retain"] is True
    assert last_mqtt["payload"]["is_stale"] is True
    assert last_mqtt["payload"]["overall_status"] == "OFFLINE"

    # Niagara reconnects -> clears stale flag & publishes retained NORMAL snapshot
    t_recover = t0 + timedelta(seconds=100)
    rec = await svc.ingest_payload(_boys_payload(), now=t_recover)
    assert rec.schools[0].overall_status == "NORMAL"
    assert svc.get_school_status("MOE_BOYS_SCHOOL", now=t_recover).is_stale is False


async def test_niagara_case_insensitive_core_and_dynamic_extra_fields(niagara_app) -> None:
    transport = httpx.ASGITransport(app=niagara_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Mix case/space variations of core points + custom extra power & fire points
        payload = {
            "Boys_School": {
                "System Status": {
                    "main_sceco_input_l1": "Phase Available",
                    "Main SCECO Input L2": "Phase Available",
                    "Main-SCECO-Input-L3": "Phase Available",
                    "UPS_Output_L1": "Phase Available",
                    "UPS_Output_L2": "Phase Available",
                    "UPS_Output_L3": "Phase Available",
                    "Fire_Alarm_Status": "Normal",
                    "Fire_Alarm_Panel_Power_Status": "Power Available",
                    "Generator_Status": "Standby",
                    "MDB_Breaker_Status": "Normal",
                    "Smoke_Detector_L2": "Normal",
                }
            }
        }
        r1 = await client.post("/v1/niagara/power-status", json=payload)
        assert r1.status_code == 200
        s1 = r1.json()["schools"][0]
        assert s1["points_received"] == 11
        assert s1["state_changes_detected"] == 11
        assert s1["overall_status"] == "NORMAL"
        assert s1["power_mode"] == "MAINS"
        assert "schools/MOE_BOYS_SCHOOL/power/MOE-BOYS-EXT-GENERATOR-STATUS/events" in s1["mqtt_published_topics"]
        assert "schools/MOE_BOYS_SCHOOL/power/MOE-BOYS-EXT-MDB-BREAKER-STATUS/events" in s1["mqtt_published_topics"]
        assert "schools/MOE_BOYS_SCHOOL/power/MOE-BOYS-EXT-SMOKE-DETECTOR-L2/events" in s1["mqtt_published_topics"]

        # 2. Repeat identical snapshot -> COV deduplicates dynamic fields too (0 changes, 0 MQ publishes)
        r2 = await client.post("/v1/niagara/power-status", json=payload)
        assert r2.status_code == 200
        assert r2.json()["schools"][0]["state_changes_detected"] == 0
        assert r2.json()["schools"][0]["mqtt_published_topics"] == []

        # 3. Extra power point faults -> overall_status becomes WARNING and appears in REST & MQ
        payload["Boys_School"]["System Status"]["MDB_Breaker_Status"] = "Tripped"
        r3 = await client.post("/v1/niagara/power-status", json=payload)
        assert r3.status_code == 200
        s3 = r3.json()["schools"][0]
        assert s3["state_changes_detected"] == 1
        assert s3["changed_points"] == ["MDB_Breaker_Status"]
        assert s3["overall_status"] == "WARNING"

        snap = (await client.get("/v1/schools/MOE_BOYS_SCHOOL/power-status")).json()
        assert snap["overall_status"] == "WARNING"
        assert snap["points"]["Generator_Status"]["status"] == "ON"
        assert snap["points"]["Generator_Status"]["raw"] == "Standby"
        assert snap["points"]["Generator_Status"]["sensor_id"] == "MOE-BOYS-EXT-GENERATOR-STATUS"
        assert snap["points"]["MDB_Breaker_Status"]["status"] == "OFF"
        assert snap["points"]["MDB_Breaker_Status"]["raw"] == "Tripped"
        assert snap["points"]["Smoke_Detector_L2"]["status"] == "NORMAL"

        # 4. Extra fire/smoke point alarms -> fire_alarm_active=True & overall_status=CRITICAL
        payload["Boys_School"]["System Status"]["Smoke_Detector_L2"] = "Alarm"
        r4 = await client.post("/v1/niagara/power-status", json=payload)
        assert r4.status_code == 200
        s4 = r4.json()["schools"][0]
        assert s4["fire_alarm_active"] is True
        assert s4["overall_status"] == "CRITICAL"

        # 5. Staleness watchdog marks dynamic points OFFLINE alongside core 8 points
        svc = niagara_app.state.niagara
        future = datetime.now(timezone.utc) + timedelta(seconds=120)
        stale = await svc.check_stale_schools(now=future)
        assert stale == ["MOE_BOYS_SCHOOL"]
        stale_snap = svc.get_school_status("MOE_BOYS_SCHOOL", now=future)
        assert stale_snap.points["Generator_Status"].status == "UNKNOWN"
        assert stale_snap.points["MDB_Breaker_Status"].status == "UNKNOWN"
        assert stale_snap.points["Smoke_Detector_L2"].status == "UNKNOWN"
