"""Automated tests for HikCentral Pro (Hikvision) Access Control integration."""

from __future__ import annotations

import base64
import hashlib
import hmac
from pathlib import Path

import httpx
import pytest

from scripts.sync_brick_mapping import extract_brick_mappings, extract_kg_nodes_and_edges
from scripts.validate_brick import validate_brick_ttl
from src.api import create_app
from src.config import Settings
from src.hikvision_client import build_hcp_headers, build_hcp_signature_string
from src.storage import MemoryStore

BASE_DIR = Path(__file__).resolve().parents[1]
ONTOLOGY_DIR = BASE_DIR / "ontology"
HIK_TTL = ONTOLOGY_DIR / "hikvision_moe_access.ttl"


def _sample_hcp_webhook(
    *,
    event_id: str = "C6E8DDF8B1184373989E5367F9BCD13B",
    src_index: str = "7",
    src_name: str = "Door 01",
    event_type: int = 196893,
    is_history: int = 0,
    happen_time: str = "2026-12-16T06:08:11+00:00",
) -> dict:
    return {
        "method": "OnEventNotify",
        "params": {
            "sendTime": "2026-12-16T06:08:45+00:00",
            "ability": "event_acs",
            "events": [
                {
                    "eventId": event_id,
                    "srcIndex": src_index,
                    "srcType": "door",
                    "srcName": src_name,
                    "eventType": event_type,
                    "status": 0,
                    "happenTime": happen_time,
                    "data": {
                        "cardNo": "18446744073609551872",
                        "personId": "4",
                        "personCode": "1234567",
                        "personType": "0",
                        "checkInAndOutType": 0,
                        "picUri": "Vsm://PHQG#20230502#20230502_155524233.d:2686437:51142",
                        "temperatureData": "",
                        "temperatureStatus": 0,
                        "wearMaskStatus": 2,
                        "readerIndexCode": "1",
                        "readerName": "Cardreader 01",
                    },
                }
            ],
        },
        "isHistory": is_history,
    }


@pytest.fixture()
def hik_app(tmp_path: Path):
    cfg = Settings(
        storage_backend="memory",
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        mqtt_publish_enabled=False,
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(ONTOLOGY_DIR),
    )
    store = MemoryStore(ttl_path=ONTOLOGY_DIR)
    return create_app(settings=cfg, store=store)


def test_hikvision_brick_ontology_passes_shacl_and_kg_power_feeds() -> None:
    report = validate_brick_ttl(HIK_TTL)
    assert report.valid, (
        f"Hikvision Brick validation failed: unknown={report.unknown_brick_classes}, "
        f"disjoint={report.disjoint_violations}, shacl={report.shacl_report_text}, "
        f"brickschema={report.brickschema_report_text}"
    )

    mappings = extract_brick_mappings(HIK_TTL)
    assert len(mappings) == 4
    boys_door7 = next(m for m in mappings if m["sensor_id"] == "HIK-DOOR-7")
    assert boys_door7["school_id"] == "MOE_BOYS_SCHOOL"
    assert boys_door7["brick_equipment_class"] == "brick:Access_Control_Equipment"
    assert boys_door7["subsystem"] == "hikvision_access"

    # Full directory KG links Boys School Main_UPS --FEEDS--> HIK-DOOR-7 --FEEDS--> HIK-READER-1
    _nodes, edges = extract_kg_nodes_and_edges(ONTOLOGY_DIR)
    feeds = {(e["source_id"], e["target_id"]) for e in edges if e["relation_type"] == "FEEDS"}
    assert (
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS",
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:HIK-DOOR-7",
    ) in feeds
    assert (
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:HIK-DOOR-7",
        "urn:brick:site:MOE_BOYS_SCHOOL:equip:HIK-READER-1",
    ) in feeds


def test_hikcentral_ak_sk_hmac_sha256_signing() -> None:
    app_key = "29876543"
    app_secret = "SecretKey123!"
    uri = "/artemis/api/eventService/v1/eventSubscriptionByEventTypes"
    ts_ms = 1765864800000
    nonce = "11111111-2222-3333-4444-555555555555"

    expected_str = (
        "POST\n"
        "application/json\n"
        "application/json;charset=UTF-8\n"
        f"x-ca-key:{app_key}\n"
        f"x-ca-nonce:{nonce}\n"
        f"x-ca-timestamp:{ts_ms}\n"
        f"{uri}"
    )
    assert (
        build_hcp_signature_string(
            method="POST",
            endpoint_uri=uri,
            app_key=app_key,
            nonce=nonce,
            timestamp_ms=str(ts_ms),
        )
        == expected_str
    )
    expected_sig = base64.b64encode(
        hmac.new(app_secret.encode("utf-8"), expected_str.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")

    headers = build_hcp_headers(
        app_key=app_key,
        app_secret=app_secret,
        endpoint_uri=uri,
        user_id="admin",
        timestamp_ms=ts_ms,
        nonce=nonce,
    )
    assert headers["X-Ca-Key"] == app_key
    assert headers["X-Ca-Signature-Headers"] == "x-ca-key,x-ca-nonce,x-ca-timestamp"
    assert headers["X-Ca-Signature"] == expected_sig
    assert headers["userId"] == "admin"


async def test_hikvision_webhook_dedup_pii_masking_alarms_history_and_dt_apis(hik_app) -> None:
    transport = httpx.ASGITransport(app=hik_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Exact sample payload from integrations-MoE.md (196893 Access Granted by Face on Door 01)
        p1 = _sample_hcp_webhook()
        r1 = await client.post("/v1/hikvision/events", json=p1)
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["processed"] == 1
        assert b1["deduplicated"] == 0
        ev1 = b1["events"][0]
        assert ev1["school_id"] == "MOE_BOYS_SCHOOL"
        assert ev1["door_id"] == "HIK-DOOR-7"
        assert ev1["event_category"] == "ACCESS_GRANTED"
        assert ev1["door_state"] == "OPEN"
        assert ev1["card_no_masked"] == "****1872"
        assert "schools/MOE_BOYS_SCHOOL/access/HIK-DOOR-7/events" in ev1["mqtt_published_topics"]
        assert "schools/MOE_BOYS_SCHOOL/access/status" in ev1["mqtt_published_topics"]

        # Verify PII safety on MQ: raw cardNo & picUri are NOT broadcast on MQTT
        mq_msgs = hik_app.state.niagara.mqtt.published_messages
        assert len(mq_msgs) == 2
        ev_msg = next(m for m in mq_msgs if m["topic"].endswith("/events"))
        snap_msg = next(m for m in mq_msgs if m["topic"].endswith("/status"))
        assert ev_msg["payload"]["data"]["card_no_masked"] == "****1872"
        assert "18446744073609551872" not in str(ev_msg["payload"])
        assert snap_msg["retain"] is True
        assert snap_msg["payload"]["school_id"] == "MOE_BOYS_SCHOOL"

        # 2. Retry same eventId -> deduplicated, zero new MQ messages
        r_dup = await client.post("/v1/hikvision/events", json=p1)
        assert r_dup.status_code == 200
        assert r_dup.json()["processed"] == 0
        assert r_dup.json()["deduplicated"] == 1
        assert len(hik_app.state.niagara.mqtt.published_messages) == 2

        # 3. Critical Door Alarm: 198657 (Force Accessing)
        p_force = _sample_hcp_webhook(
            event_id="HIK-FORCE-001",
            event_type=198657,
            happen_time="2026-12-16T06:10:00+00:00",
        )
        r_force = await client.post("/v1/hikvision/events", json=p_force)
        assert r_force.status_code == 200
        fev = r_force.json()["events"][0]
        assert fev["event_category"] == "DOOR_ALARM"
        assert fev["door_state"] == "FORCED_OPEN"
        assert fev["severity"] == "CRITICAL"

        # 4. Historical replay (isHistory: 1) -> persisted to Silver/Gold, NO live MQ push
        mq_before_hist = len(hik_app.state.niagara.mqtt.published_messages)
        p_hist = _sample_hcp_webhook(
            event_id="HIK-HIST-001",
            event_type=80121,  # Tailgating
            is_history=1,
            happen_time="2026-12-16T06:05:00+00:00",
        )
        r_hist = await client.post("/v1/hikvision/events", json=p_hist)
        assert r_hist.status_code == 200
        assert r_hist.json()["processed"] == 1
        assert r_hist.json()["is_history"] is True
        assert r_hist.json()["events"][0]["mqtt_published_topics"] == []
        assert len(hik_app.state.niagara.mqtt.published_messages) == mq_before_hist

        # 5. Query Digital Twin REST door status snapshot
        dt_resp = await client.get("/v1/hikvision/doors/status?school_id=MOE_BOYS_SCHOOL")
        assert dt_resp.status_code == 200
        dt_body = dt_resp.json()
        assert dt_body["overall_status"] == "CRITICAL"
        assert dt_body["active_alarm_count"] == 1
        assert dt_body["doors"][0]["door_state"] == "FORCED_OPEN"

        # 6. Query Silver historical events
        ev_resp = await client.get("/v1/hikvision/events?school_id=MOE_BOYS_SCHOOL&limit=10")
        assert ev_resp.status_code == 200
        assert ev_resp.json()["count"] == 3

        # 7. Query Gold Data Mart access KPI summary
        gold_resp = await client.get("/v1/datamart/hikvision/MOE_BOYS_SCHOOL/summary?granularity=HOURLY")
        assert gold_resp.status_code == 200
        g_body = gold_resp.json()
        assert g_body["door_count"] == 1
        door_kpi = g_body["metrics_by_door"][0]
        assert door_kpi["total_events"] == 3
        assert door_kpi["granted_count"] == 1
        assert door_kpi["forced_open_count"] == 1
        assert door_kpi["tailgating_count"] == 1
        assert door_kpi["door_alarm_count"] == 2

        # 8. Cross-vertical KG traversal: Main_SCECO_Incomer -> Main_UPS -> HIK-DOOR-7 -> HIK-READER-1
        kg = await client.get("/v1/kg/assets/urn:brick:site:MOE_BOYS_SCHOOL:equip:Main_UPS/impact")
        assert kg.status_code == 200
        labels = {a["label"]: a["hop"] for a in kg.json()["impacted_assets"]}
        assert labels["Door 01"] == 1
        assert labels["Cardreader 01"] == 2


async def test_hikvision_webhook_token_enforcement(tmp_path: Path) -> None:
    cfg = Settings(
        storage_backend="memory",
        hikvision_webhook_token="hcp-secret-token-2026",
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(ONTOLOGY_DIR),
    )
    app = create_app(settings=cfg, store=MemoryStore(ttl_path=ONTOLOGY_DIR))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        bad = await client.post("/v1/hikvision/events", json=_sample_hcp_webhook(), headers={"token": "wrong"})
        assert bad.status_code == 401
        ok = await client.post(
            "/v1/hikvision/events",
            json=_sample_hcp_webhook(),
            headers={"token": "hcp-secret-token-2026"},
        )
        assert ok.status_code == 200
