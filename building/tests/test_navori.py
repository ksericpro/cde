"""Automated tests for Navori QL SaaS Digital Signage integration (fleet-wide)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from src.api import create_app
from src.config import Settings
from src.navori_adapter import extract_gps, parse_navori_timestamp
from src.navori_client import riyadh_today_bounds
from src.storage import MemoryStore

BASE_DIR = Path(__file__).resolve().parents[1]
ONTOLOGY_DIR = BASE_DIR / "ontology"


@pytest.fixture()
def signage_app(tmp_path: Path):
    cfg = Settings(
        storage_backend="memory",
        redis_enabled=False,
        minio_enabled=False,
        mqtt_enabled=False,
        mqtt_publish_enabled=False,
        navori_enabled=False,
        navori_allowed_player_ids="135265,135299",
        navori_allowed_group_ids="150333",
        local_lake_dir=str(tmp_path / ".lake"),
        ontology_ttl_path=str(ONTOLOGY_DIR),
    )
    store = MemoryStore(ttl_path=ONTOLOGY_DIR)
    return create_app(settings=cfg, store=store)


def test_navori_dotnet_minvalue_gps_and_riyadh_window() -> None:
    assert parse_navori_timestamp("0001-01-01T00:00:00") is None
    assert parse_navori_timestamp("") is None
    assert parse_navori_timestamp(None) is None
    valid_dt = parse_navori_timestamp("2026-12-22T05:00:00Z")
    assert valid_dt is not None and valid_dt.year == 2026

    assert extract_gps({"Latitude": 24.7136, "Longitude": 46.6753}) == (24.7136, 46.6753, True)
    assert extract_gps({"Address": "24.7136, 46.6753"}) == (24.7136, 46.6753, True)
    assert extract_gps({"Address": "King Fahd Rd, Riyadh"}) == (None, None, False)
    assert extract_gps({"Latitude": 0, "Longitude": 0}) == (None, None, False)
    assert extract_gps({}) == (None, None, False)

    # 2026-12-21T22:30:00Z is already 2026-12-22 01:30:00 in Asia/Riyadh (UTC+03:00)
    start_s, end_s = riyadh_today_bounds("Asia/Riyadh", now=datetime(2026, 12, 21, 22, 30, 0, tzinfo=timezone.utc))
    assert start_s == "2026-12-22T00:00:00"
    assert end_s == "2026-12-22T23:59:59"


async def test_navori_fleet_sync_cov_playlists_guarded_trigger_and_local_ack(signage_app) -> None:
    transport = httpx.ASGITransport(app=signage_app)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    sync_payload = {
        "GroupList": [
            {"Id": 150333, "Name": "POC"},
            {"Id": 135243, "Name": "Group 135243"},
        ],
        "PlayerList": [
            # Exact Player6 shape from Digital Signage Info.md (.NET MinValue + TriggerAddon=false + no GPS)
            {
                "Active": True,
                "GroupId": 150333,
                "Id": 135265,
                "Name": "Player6",
                "SerialNumber": "B838A - 38334 - 3896F - 9618D - FA510 - 7A98F - 609D2",
                "TriggerAddon": False,
                "GroupName": "POC",
                "LastNotify": "0001-01-01T00:00:00",
                "AlertCount": 0,
                "Plan": "Professional",
            },
            # Active test player with GPS, TriggerAddon=true, missing GroupName (resolved via GroupList), 1 alert
            {
                "Active": True,
                "GroupId": 135243,
                "Id": 135299,
                "Name": "Test Lobby Screen",
                "TriggerAddon": True,
                "LastNotify": now_iso,
                "AlertCount": 1,
                "CurrentPlaylist": "MOE TEST - BAI - Welcome",
                "Latitude": 24.8410,
                "Longitude": 46.7328,
                "Plan": "Professional",
            },
        ],
        "PlaylistList": [
            {
                "GroupId": 150333,
                "Color": "#229C92",
                "PriorityOption": "Schedule",
                "Id": 278381,
                "Mute": True,
                "Name": "MOE TEST - BAI - Welcome",
            },
            {
                "GroupId": 999999,
                "Color": "#3966A5",
                "PriorityOption": "Schedule",
                "Id": 299999,
                "Mute": True,
                "Name": "Unapproved External Group Playlist",
            },
        ],
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Initial sync -> publishes retained signage/status, signage/playlists, and 2 player discovery events
        r1 = await client.post("/v1/signage/sync", json=sync_payload)
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["total_players"] == 2
        assert b1["mapped_players"] == 1
        assert b1["unmapped_players"] == 1
        assert b1["players_changed"] == 2
        assert b1["playlists_count"] == 2
        assert b1["playlists_changed"] is True
        assert "signage/status" in b1["mqtt_published_topics"]
        assert "signage/playlists" in b1["mqtt_published_topics"]
        assert "signage/players/135265/events" in b1["mqtt_published_topics"]
        assert "signage/players/135299/events" in b1["mqtt_published_topics"]

        # 2. Repeat identical sync -> 0 changes, 0 MQ spam
        r2 = await client.post("/v1/signage/sync", json=sync_payload)
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["players_changed"] == 0
        assert b2["playlists_changed"] is False
        assert b2["mqtt_published_topics"] == []

        # 3. Verify GET /v1/signage/players fleet reconciliation & .NET date / GPS / GroupName normalization
        fleet = (await client.get("/v1/signage/players")).json()
        assert fleet["total_count"] == 2
        assert fleet["mapped_count"] == 1
        assert fleet["unmapped_count"] == 1
        assert fleet["alerting_count"] == 1
        by_id = {p["player_id"]: p for p in fleet["players"]}

        p6 = by_id[135265]
        assert p6["name"] == "Player6"
        assert p6["last_contact_at"] is None
        assert p6["connectivity_status"] == "NEVER_CONNECTED"
        assert p6["has_coordinates"] is False
        assert p6["supports_trigger"] is False

        p99 = by_id[135299]
        assert p99["group_name"] == "Group 135243"
        assert p99["has_coordinates"] is True
        assert p99["connectivity_status"] == "ALERT"
        assert p99["supports_trigger"] is True

        # Mapped-only filter returns only the GPS-pinned player
        mapped_only = (await client.get("/v1/signage/players?mapped_only=true")).json()
        assert mapped_only["total_count"] == 1
        assert mapped_only["players"][0]["player_id"] == 135299

        # 4. Playlist change -> republishes signage/playlists only (players unchanged!)
        sync_payload["PlaylistList"].append(
            {
                "GroupId": 150333,
                "Color": "#3966A5",
                "PriorityOption": "Schedule",
                "Id": 278403,
                "Mute": True,
                "Name": "MOE TEST - FBK-DS01 - Science fair",
            }
        )
        r3 = await client.post("/v1/signage/sync", json=sync_payload)
        assert r3.status_code == 200
        b3 = r3.json()
        assert b3["players_changed"] == 0
        assert b3["playlists_changed"] is True
        assert b3["mqtt_published_topics"] == ["signage/playlists"]

        # 5. Guarded TriggerContent checks
        # 5a. Player6 has TriggerAddon=false -> 403 Forbidden
        r_no_addon = await client.post(
            "/v1/signage/players/135265/trigger",
            json={"action": "Once", "playlist_id": 278381},
            headers={"X-Simulated": "true"},
        )
        assert r_no_addon.status_code == 403

        # 5b. Unapproved playlist group (999999 not in 150333) -> 403 Forbidden
        r_bad_group = await client.post(
            "/v1/signage/players/135299/trigger",
            json={"action": "Once", "playlist_id": 299999},
            headers={"X-Simulated": "true"},
        )
        assert r_bad_group.status_code == 403

        # 5c. Approved test player (135299) + approved playlist (278381) -> 200 command_accepted
        r_ok_trig = await client.post(
            "/v1/signage/players/135299/trigger",
            json={"action": "Once", "playlist_id": 278381, "operator": "moe-op"},
            headers={"X-Simulated": "true"},
        )
        assert r_ok_trig.status_code == 200
        trig_body = r_ok_trig.json()
        assert trig_body["status"] == "command_accepted"
        assert trig_body["playlist_name"] == "MOE TEST - BAI - Welcome"
        assert "playback-today" in trig_body["verification_note"]
        assert trig_body["mqtt_published_topics"] == ["signage/players/135299/events"]

        # 5d. Release action works without playlist_id
        r_rel = await client.post(
            "/v1/signage/players/135299/trigger",
            json={"action": "Release"},
            headers={"X-Simulated": "true"},
        )
        assert r_rel.status_code == 200
        assert r_rel.json()["status"] == "command_accepted"

        # 6. Digital Twin-local alert acknowledgement
        r_ack = await client.post(
            "/v1/signage/players/135299/ack-alert",
            json={"acked_by": "ops-lead", "note": "Verified power on lobby display"},
        )
        assert r_ack.status_code == 200
        assert r_ack.json()["status"] == "acknowledged_locally"

        fleet_after_ack = (await client.get("/v1/signage/players")).json()
        p99_after = {p["player_id"]: p for p in fleet_after_ack["players"]}[135299]
        assert p99_after["local_ack"]["acked_by"] == "ops-lead"
        assert p99_after["local_ack"]["acked_alert_count"] == 1

        # 7. Node detail, Riyadh playback-today & historical events endpoints
        detail = (await client.get("/v1/signage/players/135299")).json()
        assert detail["player"]["player_id"] == 135299

        playback = (await client.get("/v1/signage/players/135299/playback-today")).json()
        assert playback["timezone"] == "Asia/Riyadh"

        events = (await client.get("/v1/signage/events?player_id=135299")).json()
        ev_types = {e["event_type"] for e in events["events"]}
        assert {"PLAYER_DISCOVERED", "TRIGGER_COMMAND_ACCEPTED", "ALERT_ACKED"}.issubset(ev_types)


async def test_navori_d16_all_screens_kpis_lld_metadata_preview_cache_and_single_click_detail(signage_app) -> None:
    transport = httpx.ASGITransport(app=signage_app)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # 1x1 transparent PNG bytes
    sample_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    sync_payload = {
        "GroupList": [{"Id": 150333, "Name": "POC"}],
        "PlayerList": [
            # Online routine screen (DS01)
            {
                "Active": True,
                "GroupId": 150333,
                "Id": 135265,
                "Name": "DS01 Main entrance",
                "TriggerAddon": True,
                "LastNotify": now_iso,
                "AlertCount": 0,
                "CurrentPlaylist": "MOE TEST - BAI - Welcome",
                "Plan": "Professional",
            },
            # Online alerting screen (DS02)
            {
                "Active": True,
                "GroupId": 150333,
                "Id": 135266,
                "Name": "DS02 Stair entrance",
                "TriggerAddon": True,
                "LastNotify": now_iso,
                "AlertCount": 1,
                "CurrentPlaylist": "Today at school",
                "Plan": "Professional",
            },
            # Offline screen (DS04 -> NO SIGNAL)
            {
                "Active": False,
                "GroupId": 150333,
                "Id": 135267,
                "Name": "DS04 West stair",
                "TriggerAddon": False,
                "LastNotify": "0001-01-01T00:00:00",
                "AlertCount": 0,
                "CurrentPlaylist": "MOE TEST - BAI - Welcome",
                "Plan": "Professional",
            },
        ],
        "PlaylistList": [
            {
                "GroupId": 150333,
                "Color": "#229C92",
                "PriorityOption": "Schedule",
                "Id": 278381,
                "Mute": True,
                "Name": "MOE TEST - BAI - Welcome",
                "PlaylistContentList": [
                    {"Id": 3988861, "ContentId": 3636413, "Index": 0, "PlaylistId": 278381, "Type": "Media"}
                ],
                "PlaylistTickerList": [],
            },
            {
                "GroupId": 150333,
                "Color": "#229C92",
                "PriorityOption": "Schedule",
                "Id": 278397,
                "Mute": True,
                "Name": "Today at school",
            },
            {
                "GroupId": 150333,
                "Color": "#3966A5",
                "PriorityOption": "Schedule",
                "Id": 278398,
                "Mute": True,
                "Name": "Recognition this week",
            },
        ],
    }

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.post("/v1/signage/sync", json=sync_payload)).status_code == 200

        # 1. Upsert LLD / as-built metadata (D16.1.3 & D16.2.2)
        r_meta1 = await client.put(
            "/v1/signage/players/135265/metadata",
            json={
                "screen_code": "DS01",
                "floor": "GF",
                "location": "Main entrance, GF",
                "zone": "Main gate and drop-off",
                "hardware_label": "Navori QL player, indoor 43 in",
                "nearest_camera_id": "CAM-09",
                "plan_x": 120.5,
                "plan_y": 88.0,
            },
        )
        assert r_meta1.status_code == 200
        assert r_meta1.json()["lld_metadata"]["screen_code"] == "DS01"

        r_meta2 = await client.put(
            "/v1/signage/players/135267/metadata",
            json={"screen_code": "DS04", "floor": "FF", "location": "First floor west stair entrance"},
        )
        assert r_meta2.status_code == 200

        # 2. Upload playlist preview image into MinIO/local lake-publish (D16.1.2 & D16.2.1)
        r_prev_up = await client.post(
            "/v1/signage/playlists/278381/preview?caption=Welcome+Slide",
            content=sample_png,
            headers={"Content-Type": "image/png"},
        )
        assert r_prev_up.status_code == 200
        assert r_prev_up.json()["preview_url"] == "/v1/signage/playlists/278381/preview"
        assert r_prev_up.json()["file_size_bytes"] == len(sample_png)

        r_prev_get = await client.get("/v1/signage/playlists/278381/preview")
        assert r_prev_get.status_code == 200
        assert r_prev_get.headers["content-type"].startswith("image/png")
        assert r_prev_get.content == sample_png

        # 3. Verify "All screens" KPIs & preview_url behavior (D16.1.1 & D16.1.2)
        fleet = (await client.get("/v1/signage/players")).json()
        assert fleet["total_count"] == 3
        assert fleet["online_count"] == 2
        assert fleet["offline_count"] == 1
        assert fleet["showing_alert_count"] == 1
        assert fleet["routine_content_count"] == 1
        assert fleet["floors"] == ["GF", "FF"]

        by_id = {p["player_id"]: p for p in fleet["players"]}
        # Online DS01 gets preview_url + LLD metadata + now_showing
        assert by_id[135265]["preview_url"] == "/v1/signage/playlists/278381/preview"
        assert by_id[135265]["now_showing"] == "MOE TEST - BAI - Welcome"
        assert by_id[135265]["lld_metadata"]["floor"] == "GF"
        assert by_id[135265]["last_report_seconds_ago"] is not None

        # Offline DS04 gets preview_url=None (NO SIGNAL) & now_showing=None
        assert by_id[135267]["connectivity_status"] == "OFFLINE"
        assert by_id[135267]["preview_url"] is None
        assert by_id[135267]["now_showing"] is None

        # Floor filter (?floor=GF vs ?floor=Compound)
        gf_only = (await client.get("/v1/signage/players?floor=GF")).json()
        assert gf_only["total_count"] == 1
        assert gf_only["players"][0]["player_id"] == 135265
        compound_all = (await client.get("/v1/signage/players?floor=Compound")).json()
        assert compound_all["total_count"] == 3

        # 4. Verify single-click Screen DS01 modal response (D16.2.1–D16.2.4)
        detail = (await client.get("/v1/signage/players/135265")).json()
        sc = detail["screen_card"]
        assert sc["status_label"] == "Online"
        assert sc["now_playing"] == "MOE TEST - BAI - Welcome"
        assert sc["next_up"] == "Today at school"
        assert sc["location"] == "Main entrance, GF"
        assert sc["zone"] == "Main gate and drop-off"
        assert sc["hardware_label"] == "Navori QL player, indoor 43 in"
        assert sc["nearest_camera_id"] == "CAM-09"
        assert sc["preview_url"] == "/v1/signage/playlists/278381/preview"

        loop = detail["playlist_loop"]
        assert [(x["position"], x["name"], x["state"]) for x in loop] == [
            (1, "MOE TEST - BAI - Welcome", "Playing"),
            (2, "Today at school", "Next"),
            (3, "Recognition this week", "In the loop"),
        ]
        assert detail["active_playlist_contents"][0]["content_id"] == 3636413
        assert detail["playback_today"]["timezone"] == "Asia/Riyadh"
        assert detail["today_alert_messages"] == []
