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


async def test_niagara_combined_concatenated_payload_and_uuid_alarm_correlation(niagara_app) -> None:
    """Verify exact verbatim payloads from MOE_BoysSchool_JSON.docx & MOE_GirlsSchool_JSON.docx."""
    transport = httpx.ASGITransport(app=niagara_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Format 2: Confirmed Niagara alarm strings ("Phase Loss", "In Fire", "Power Loss")
        r_alarm_rt = await client.post(
            "/v1/niagara/power-status",
            json={
                "Boys_School": {
                    "System Status": {
                        "Main_SCECO_Input_L1": "Phase Loss",
                        "Main_SCECO_Input_L2": "Phase Loss",
                        "Main_SCECO_Input_L3": "Phase Loss",
                        "UPS_Output_L1": "Phase Loss",
                        "UPS_Output_L2": "Phase Loss",
                        "UPS_Output_L3": "Phase Loss",
                        "Fire_Alarm_Status": "In Fire",
                        "Fire_Alarm_Panel_Power_Status": "Power Loss",
                    }
                }
            },
        )
        assert r_alarm_rt.status_code == 200
        s_rt = r_alarm_rt.json()["schools"][0]
        assert s_rt["overall_status"] == "CRITICAL"
        assert s_rt["power_mode"] == "POWER_OUTAGE"
        assert s_rt["fire_alarm_active"] is True

        # 2. Format 4 (Combined concatenated `{RealTime}{Alarm}`): Offnormal alarm raised
        combined_raised = (
            '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available",'
            '"Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available",'
            '"UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available",'
            '"Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Loss"}}}'
            '{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890",'
            '"source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power is in Loss!",'
            '"alarm Severity":"Critical","source State":"Offnormal","normal Time":"","ack State":"Unacked",'
            '"ack Required":true,"ack Time":""}'
        )
        r_raised = await client.post(
            "/v1/niagara/power-status",
            content=combined_raised,
            headers={"Content-Type": "application/json"},
        )
        assert r_raised.status_code == 200
        b_raised = r_raised.json()
        assert len(b_raised["schools"]) == 1
        assert b_raised["schools"][0]["school_id"] == "MOE_BOYS_SCHOOL"
        assert b_raised["schools"][0]["overall_status"] == "CRITICAL"
        assert len(b_raised["alarms"]) == 1
        al1 = b_raised["alarms"][0]
        assert al1["uuid"] == "c43e8914-07b4-4f3b-962c-c12680402890"
        assert al1["school_id"] == "MOE_BOYS_SCHOOL"
        assert al1["sensor_id"] == "MOE-BOYS-FACP-POWER"
        assert al1["lifecycle_status"] == "ACTIVE"
        assert al1["source_state"] == "Offnormal"
        assert al1["raised_message"] == "Fire Alarm Panel Power is in Loss!"
        assert al1["cleared_message"] is None
        assert al1["normal_time"] is None
        assert al1["timestamp"] == "2026-12-13T18:05:04.648Z"
        assert al1["mqtt_published_topics"] == ["schools/MOE_BOYS_SCHOOL/power/alarms"]

        # Verify school state snapshot links the active alarm to the exact device/point
        snap1 = (await client.get("/v1/schools/MOE_BOYS_SCHOOL/power-status")).json()
        assert snap1["active_alarm_count"] == 1
        facp_pt = snap1["points"]["Fire_Alarm_Panel_Power_Status"]
        assert facp_pt["status"] == "OFF"
        assert facp_pt["active_alarm_uuid"] == "c43e8914-07b4-4f3b-962c-c12680402890"
        assert facp_pt["active_alarm_message"] == "Fire Alarm Panel Power is in Loss!"

        # Retry of exact same Offnormal alarm is deduplicated (does not spam MQ alarms)
        r_dup = await client.post(
            "/v1/niagara/power-status",
            content=combined_raised,
            headers={"Content-Type": "application/json"},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["alarms"][0]["deduplicated"] is True
        assert r_dup.json()["alarms"][0]["mqtt_published_topics"] == []

        # 3. Format 4 (Combined concatenated `{RealTime}{Alarm}`): Back to Normal with SAME uuid
        combined_normal = (
            '{"Boys_School":{"System Status":{"Main_SCECO_Input_L1":"Phase Available",'
            '"Main_SCECO_Input_L2":"Phase Available","Main_SCECO_Input_L3":"Phase Available",'
            '"UPS_Output_L1":"Phase Available","UPS_Output_L2":"Phase Available","UPS_Output_L3":"Phase Available",'
            '"Fire_Alarm_Status":"Normal","Fire_Alarm_Panel_Power_Status":"Power Available"}}}'
            '{"timestamp":"2026-12-13 21:05:04.648+0300","uuid":"c43e8914-07b4-4f3b-962c-c12680402890",'
            '"source Name":"Fire_Alarm_Panel_Power_Status","alarm Message":"Fire Alarm Panel Power Back To Normal",'
            '"alarm Severity":"Critical","source State":"Normal","normal Time":"2026-12-13 21:12:02.320+0300",'
            '"ack State":"Unacked","ack Required":true,"ack Time":""}'
        )
        r_norm = await client.post(
            "/v1/niagara/power-status",
            content=combined_normal,
            headers={"Content-Type": "application/json"},
        )
        assert r_norm.status_code == 200
        b_norm = r_norm.json()
        assert b_norm["schools"][0]["overall_status"] == "NORMAL"
        al2 = b_norm["alarms"][0]
        assert al2["deduplicated"] is False
        assert al2["uuid"] == "c43e8914-07b4-4f3b-962c-c12680402890"
        assert al2["sensor_id"] == "MOE-BOYS-FACP-POWER"
        assert al2["lifecycle_status"] == "CLEARED"
        assert al2["source_state"] == "Normal"
        assert al2["raised_message"] == "Fire Alarm Panel Power is in Loss!"
        assert al2["cleared_message"] == "Fire Alarm Panel Power Back To Normal"
        assert al2["normal_time"] == "2026-12-13T18:12:02.320Z"
        assert al2["duration_seconds"] == pytest.approx(417.67, abs=0.01)
        assert al2["transition_count"] == 2
        assert al2["mqtt_published_topics"] == ["schools/MOE_BOYS_SCHOOL/power/alarms"]

        # Reconcile via GET /v1/niagara/alarms -> ONLY 1 correlated row for that uuid (not 2!)
        rec_alarms = (await client.get("/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL")).json()
        assert rec_alarms["count"] == 1
        assert rec_alarms["active_count"] == 0
        assert rec_alarms["alarms"][0]["uuid"] == "c43e8914-07b4-4f3b-962c-c12680402890"
        assert rec_alarms["alarms"][0]["raised_message"] == "Fire Alarm Panel Power is in Loss!"
        assert rec_alarms["alarms"][0]["cleared_message"] == "Fire Alarm Panel Power Back To Normal"

        # School snapshot now has 0 active alarms
        snap2 = (await client.get("/v1/schools/MOE_BOYS_SCHOOL/power-status")).json()
        assert snap2["active_alarm_count"] == 0
        assert snap2["points"]["Fire_Alarm_Panel_Power_Status"]["active_alarm_uuid"] is None

        # 4. Format 3 (Standalone Alarm): requires per-school URL or header (ambiguous single URL -> 422)
        standalone_alarm = {
            "timestamp": "2026-12-13 21:34:06.895+0300",
            "uuid": "a8589845-b293-41fb-97b3-ed6a09b551b4",
            "source Name": "Fire_Alarm_Panel_Power_Status",
            "alarm Message": "Fire Alarm Panel Power is in Loss!",
            "alarm Severity": "Critical",
            "source State": "Offnormal",
            "normal Time": "",
            "ack State": "Unacked",
            "ack Required": True,
            "ack Time": "",
        }
        r_ambig = await client.post("/v1/niagara/power-status", json=standalone_alarm)
        assert r_ambig.status_code == 422

        # Posted to per-school URL (/MOE_GIRLS_SCHOOL) -> succeeds & synchronizes Girls School point status!
        r_girls_al = await client.post("/v1/niagara/power-status/MOE_GIRLS_SCHOOL", json=standalone_alarm)
        assert r_girls_al.status_code == 200
        g_al = r_girls_al.json()["alarms"][0]
        assert g_al["school_id"] == "MOE_GIRLS_SCHOOL"
        assert g_al["sensor_id"] == "MOE-GIRLS-FACP-POWER"
        assert g_al["lifecycle_status"] == "ACTIVE"

        g_snap = (await client.get("/v1/schools/MOE_GIRLS_SCHOOL/power-status")).json()
        assert g_snap["active_alarm_count"] == 1
        assert g_snap["points"]["Fire_Alarm_Panel_Power_Status"]["status"] == "OFF"
        assert g_snap["points"]["Fire_Alarm_Panel_Power_Status"]["active_alarm_uuid"] == "a8589845-b293-41fb-97b3-ed6a09b551b4"

        # Verify MQ received schools/MOE_BOYS_SCHOOL/power/alarms & schools/MOE_GIRLS_SCHOOL/power/alarms
        mq_alarm_topics = [
            m["topic"] for m in niagara_app.state.niagara.mqtt.published_messages if m["topic"].endswith("/power/alarms")
        ]
        assert mq_alarm_topics == [
            "schools/MOE_BOYS_SCHOOL/power/alarms",
            "schools/MOE_BOYS_SCHOOL/power/alarms",
            "schools/MOE_GIRLS_SCHOOL/power/alarms",
        ]


async def test_niagara_d15_panels_status_changes_open_sources_and_ack_workflows(niagara_app) -> None:
    transport = httpx.ASGITransport(app=niagara_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Push full fault state (Mains L1-L3 Phase Loss, UPS L1-L3 Phase Loss, Fire In Fire, FACP Power Loss)
        r_rt = await client.post(
            "/v1/niagara/power-status",
            json={
                "Boys_School": {
                    "System Status": {
                        "Main_SCECO_Input_L1": "Phase Loss",
                        "Main_SCECO_Input_L2": "Phase Loss",
                        "Main_SCECO_Input_L3": "Phase Loss",
                        "UPS_Output_L1": "Phase Loss",
                        "UPS_Output_L2": "Phase Loss",
                        "UPS_Output_L3": "Phase Loss",
                        "Fire_Alarm_Status": "In Fire",
                        "Fire_Alarm_Panel_Power_Status": "Power Loss",
                    }
                }
            },
        )
        assert r_rt.status_code == 200

        # Verify D15.1.2 / D15.2.3 / D15.3.3 panels, data_room, and recent_status_changes
        snap = (await client.get("/v1/schools/MOE_BOYS_SCHOOL/power-status")).json()
        assert snap["data_room"]["sensor_code"] == "PMS01"
        assert snap["data_room"]["location"] == "GF electrical and server room"
        assert snap["panels"]["mains"]["summary"] == "Phase Loss L1, L2, L3"
        assert snap["panels"]["ups_output"]["summary"] == "Phase Loss L1, L2, L3"
        assert snap["panels"]["fire_alarm_panel"]["summary"] == "In Fire"
        assert snap["panels"]["fire_alarm_panel"]["points"][0]["since"] is not None
        assert len(snap["recent_status_changes"]) == 8
        assert any("Mains (SCECO) L1: Phase Loss" in c["summary"] for c in snap["recent_status_changes"])

        # 2. Push 4 distinct alarms covering D15.2 (mains), D15.3 (ups), D15.4 (fire), D15.5 (facp power)
        alarms_to_send = [
            ("uuid-mains-l1", "Main_SCECO_Input_L1", "Main SCECO L1 Phase Loss", "Critical"),
            ("uuid-ups-l1", "UPS_Output_L1", "UPS Output L1 Phase Loss", "Critical"),
            ("uuid-fire-1", "Fire_Alarm_Status", "Fire Alarm Panel In Fire", "Critical"),
            ("uuid-facp-pwr", "Fire_Alarm_Panel_Power_Status", "Fire Alarm Panel Power Loss", "Critical"),
        ]
        for uid, src, msg, sev in alarms_to_send:
            resp = await client.post(
                "/v1/niagara/power-status/MOE_BOYS_SCHOOL",
                json={
                    "timestamp": "2026-12-20 20:30:07.000+0300",
                    "uuid": uid,
                    "source Name": src,
                    "alarm Message": msg,
                    "alarm Severity": sev,
                    "source State": "Offnormal",
                    "normal Time": "",
                    "ack State": "Unacked",
                    "ack Required": True,
                    "ack Time": "",
                },
            )
            assert resp.status_code == 200

        # 3. Verify D15.1.3 Open Alarm Sources + D15.2/D15.3/D15.4/D15.5 classification & filters
        all_al = (await client.get("/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL")).json()
        assert all_al["open_sources_count"] == 4
        assert all_al["open_alarms_count"] == 4
        assert all_al["unacked_count"] == 4
        src_map = {s["source_name"]: s for s in all_al["open_sources"]}
        assert src_map["Main_SCECO_Input_L1"]["point_label"] == "Mains (SCECO) L1"
        assert src_map["Main_SCECO_Input_L1"]["ack_state"] == "To acknowledge"
        assert src_map["UPS_Output_L1"]["panel_group"] == "ups_output"
        assert src_map["Fire_Alarm_Status"]["alert_category"] == "FIRE_ALARM"
        assert src_map["Fire_Alarm_Panel_Power_Status"]["alert_category"] == "FACP_POWER_LOSS"

        ups_only = (await client.get("/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL&panel_group=ups_output")).json()
        assert ups_only["count"] == 1
        assert ups_only["alarms"][0]["uuid"] == "uuid-ups-l1"
        assert ups_only["alarms"][0]["priority"] == "P1"
        assert ups_only["alarms"][0]["detected_by"] == "Niagara"

        fire_only = (await client.get("/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL&alert_category=FIRE_ALARM")).json()
        assert fire_only["count"] == 1
        assert fire_only["alarms"][0]["location"] == "Fire alarm panel"

        # 4. Single alarm Acknowledge (D15.1.3 / D15.2.1)
        r_ack1 = await client.post(
            "/v1/niagara/alarms/uuid-mains-l1/ack",
            json={"acked_by": "ops-lead", "note": "Dispatched facilities team"},
        )
        assert r_ack1.status_code == 200
        assert r_ack1.json()["status"] == "acknowledged"
        assert r_ack1.json()["alarm"]["ack_state"] == "Acked"
        assert r_ack1.json()["alarm"]["ack_time"] is not None
        assert "schools/MOE_BOYS_SCHOOL/power/alarms" in r_ack1.json()["mqtt_published_topics"]

        after_one = (await client.get("/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL")).json()
        assert after_one["unacked_count"] == 3

        # 5. Bulk Acknowledge All remaining alarms for Boys School (D15.1.3 Acknowledge all)
        r_ack_all = await client.post(
            "/v1/niagara/alarms/ack-all",
            json={"school_id": "MOE_BOYS_SCHOOL", "acked_by": "ops-lead"},
        )
        assert r_ack_all.status_code == 200
        assert r_ack_all.json()["acknowledged_count"] == 3
        assert "schools/MOE_BOYS_SCHOOL/power/alarms" in r_ack_all.json()["mqtt_published_topics"]

        after_all = (await client.get("/v1/niagara/alarms?school_id=MOE_BOYS_SCHOOL")).json()
        assert after_all["unacked_count"] == 0
        assert all(s["ack_state"] == "Acknowledged" for s in after_all["open_sources"])
