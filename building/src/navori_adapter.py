"""Navori QL SaaS Digital Signage Fleet Adapter, COV Diff & Digital Twin Publisher.

Fleet-wide (school-agnostic) adapter that:
  - Polls Navori QL SaaS (`GetPlayers`, `GetGroups`, `GetPlaylists`) on a configurable cadence
  - Normalizes .NET DateTime.MinValue (`0001-01-01T00:00:00`) and GPS coordinates (mapped vs no-pin)
  - Detects COV changes on players and playlists, archiving Bronze/Silver and pushing to Mosquitto:
      * `signage/status` (QoS 1, retain=True)      — fleet snapshot with total/mapped/unmapped counts
      * `signage/playlists` (QoS 1, retain=True)   — playlist catalog (republished on change)
      * `signage/players/{player_id}/events` (QoS 1) — live COV, trigger accepted & local ack events
  - Enforces strict POC guardrails on `TriggerContent` (Once / Release)
  - Stores Digital Twin-local alert acknowledgements without pushing acks back to Navori
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from src.config import Settings
from src.models import (
    SignageAlertAckInfo,
    SignageFleetSnapshot,
    SignagePlayerMetadata,
    SignagePlayerStatus,
    SignagePlaylistContentItem,
    SignagePlaylistItem,
    SignagePlaylistLoopItem,
)
from src.navori_client import NavoriClient, riyadh_today_bounds
from src.niagara_adapter import MqttPublisher
from src.storage import BronzeLakeWriter, MemoryStore, PostgresStore

logger = logging.getLogger("cde.building.navori")


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_navori_timestamp(val: Any) -> datetime | None:
    """Parse Navori timestamps, returning None for .NET DateTime.MinValue ('0001-01-01...')."""
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.year <= 1:
            return None
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    s = str(val).strip()
    if not s or s.startswith("0001-01-01") or s.startswith("0000-00-00"):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.year <= 1:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_coord(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def extract_gps(raw_player: dict[str, Any]) -> tuple[float | None, float | None, bool]:
    """Extract (lat, lon, has_coordinates) from Navori player dict."""
    lat = _parse_coord(
        raw_player.get("Latitude")
        if raw_player.get("Latitude") is not None
        else raw_player.get("latitude", raw_player.get("Lat"))
    )
    lon = _parse_coord(
        raw_player.get("Longitude")
        if raw_player.get("Longitude") is not None
        else raw_player.get("longitude", raw_player.get("Lng", raw_player.get("Lon")))
    )
    if (lat is None or lon is None) and isinstance(raw_player.get("Location"), dict):
        loc = raw_player["Location"]
        lat = lat if lat is not None else _parse_coord(loc.get("Latitude") or loc.get("Lat") or loc.get("latitude"))
        lon = lon if lon is not None else _parse_coord(loc.get("Longitude") or loc.get("Lng") or loc.get("longitude"))

    # Fallback: parse "lat, lon" entered in Navori General -> Address / Address1 (e.g. "24.7136, 46.6753")
    if lat is None or lon is None:
        addr = raw_player.get("Address") or raw_player.get("Address1") or raw_player.get("address")
        if isinstance(addr, str):
            m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", addr)
            if m:
                lat = _parse_coord(m.group(1))
                lon = _parse_coord(m.group(2))

    if lat is None or lon is None or (lat == 0.0 and lon == 0.0):
        return None, None, False
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, None, False
    return round(lat, 6), round(lon, 6), True


def _extract_playlist_contents(raw_payload: Any) -> list[SignagePlaylistContentItem]:
    if not isinstance(raw_payload, dict):
        return []
    raw_items = raw_payload.get("PlaylistContentList") or raw_payload.get("Contents") or []
    if not isinstance(raw_items, list):
        return []
    out: list[SignagePlaylistContentItem] = []
    for pos, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        out.append(
            SignagePlaylistContentItem(
                id=int(item["Id"]) if item.get("Id") is not None else None,
                content_id=int(item["ContentId"]) if item.get("ContentId") is not None else None,
                index=int(item.get("Index") if item.get("Index") is not None else pos),
                type=str(item.get("Type") or "Media"),
            )
        )
    out.sort(key=lambda x: x.index)
    return out


def _extract_playlist_tickers(raw_payload: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_payload, dict):
        return []
    raw_tickers = raw_payload.get("PlaylistTickerList") or raw_payload.get("Tickers") or []
    return [t for t in raw_tickers if isinstance(t, dict)] if isinstance(raw_tickers, list) else []


def _floor_sort_key(floor: str) -> tuple[int, str]:
    order = {"compound": 0, "b2": 1, "b1": 2, "gf": 3, "ff": 4, "sf": 5, "tf": 6, "roof": 7}
    return (order.get(floor.strip().lower(), 50), floor.strip().lower())


def _parse_int_set(csv_str: str) -> set[int]:
    out: set[int] = set()
    for tok in (csv_str or "").split(","):
        tok = tok.strip()
        if tok.isdigit():
            out.add(int(tok))
    return out


class NavoriSignageService:
    """Fleet-wide Navori QL SaaS signage polling, COV diffing, MQ push & guarded control."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: MemoryStore | PostgresStore,
        bronze_writer: BronzeLakeWriter,
        mqtt_publisher: MqttPublisher,
        client: NavoriClient | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.bronze_writer = bronze_writer
        self.mqtt = mqtt_publisher
        self.client = client or NavoriClient(settings)
        self._last_player_sigs: dict[int, tuple[Any, ...]] = {}
        self._last_playlists_hash: str | None = None
        self._seq: int = 0

    def _allowed_player_ids(self) -> set[int]:
        return _parse_int_set(self.settings.navori_allowed_player_ids)

    def _allowed_group_ids(self) -> set[int]:
        return _parse_int_set(self.settings.navori_allowed_group_ids)

    def _derive_connectivity(
        self,
        *,
        active: bool,
        alert_count: int,
        last_contact: datetime | None,
        now: datetime,
    ) -> str:
        if not active:
            return "OFFLINE"
        if alert_count > 0:
            return "ALERT"
        if last_contact is None:
            return "NEVER_CONNECTED"
        if (now - last_contact) > timedelta(minutes=self.settings.navori_stale_contact_minutes):
            return "OFFLINE"
        return "ONLINE"

    def _normalize_player(
        self,
        raw: dict[str, Any],
        group_names: dict[int, str],
        now: datetime,
    ) -> dict[str, Any]:
        pid = int(raw.get("Id") or raw.get("player_id") or raw.get("PlayerId"))
        gid_raw = raw.get("GroupId") if raw.get("GroupId") is not None else raw.get("group_id")
        gid = int(gid_raw) if gid_raw is not None and str(gid_raw).strip() != "" else None
        gname = raw.get("GroupName") or raw.get("group_name") or (group_names.get(gid) if gid is not None else None)
        if not gname and gid is not None:
            gname = f"Group {gid}"

        active = bool(raw.get("Active", raw.get("active", False)))
        alert_count = int(raw.get("AlertCount") or raw.get("alert_count") or 0)
        last_contact = parse_navori_timestamp(
            raw.get("LastNotify") or raw.get("LastContact") or raw.get("last_contact_at")
        )
        current_playlist = (
            raw.get("CurrentPlaylist")
            or raw.get("PlaylistName")
            or raw.get("current_playlist")
            or None
        )
        if current_playlist is not None:
            current_playlist = str(current_playlist).strip() or None

        lat, lon, has_coords = extract_gps(raw)
        connectivity = self._derive_connectivity(
            active=active,
            alert_count=alert_count,
            last_contact=last_contact,
            now=now,
        )
        return {
            "player_id": pid,
            "name": str(raw.get("Name") or raw.get("name") or f"Player {pid}").strip(),
            "serial_number": (str(raw.get("SerialNumber") or raw.get("serial_number")).strip() or None)
            if (raw.get("SerialNumber") or raw.get("serial_number"))
            else None,
            "group_id": gid,
            "group_name": str(gname).strip() if gname else None,
            "plan": (str(raw.get("Plan") or raw.get("plan")).strip() or None)
            if (raw.get("Plan") or raw.get("plan"))
            else None,
            "active": active,
            "connectivity_status": connectivity,
            "last_contact_at": last_contact,
            "alert_count": alert_count,
            "current_playlist": current_playlist,
            "supports_trigger": bool(raw.get("TriggerAddon", raw.get("supports_trigger", False))),
            "latitude": lat,
            "longitude": lon,
            "has_coordinates": has_coords,
            "raw_payload": raw,
            "updated_at": now,
        }

    def _normalize_playlist(self, raw: dict[str, Any], default_group_id: int | None = None) -> dict[str, Any]:
        pl_id = int(raw.get("Id") or raw.get("playlist_id") or raw.get("PlaylistId"))
        gid_raw = raw.get("GroupId") if raw.get("GroupId") is not None else raw.get("group_id", default_group_id)
        gid = int(gid_raw) if gid_raw is not None and str(gid_raw).strip() != "" else None
        return {
            "playlist_id": pl_id,
            "group_id": gid,
            "name": str(raw.get("Name") or raw.get("name") or f"Playlist {pl_id}").strip(),
            "color": str(raw.get("Color") or raw.get("color")).strip() if (raw.get("Color") or raw.get("color")) else None,
            "priority_option": str(raw.get("PriorityOption") or raw.get("priority_option")).strip()
            if (raw.get("PriorityOption") or raw.get("priority_option"))
            else None,
            "mute": bool(raw.get("Mute", raw.get("mute", True))),
            "raw_payload": raw,
        }

    def build_fleet_snapshot(
        self,
        *,
        group_id: int | None = None,
        mapped_only: bool = False,
        floor: str | None = None,
        now: datetime | None = None,
    ) -> SignageFleetSnapshot:
        ts = now or datetime.now(timezone.utc)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        rows = self.store.list_signage_players(group_id=group_id, mapped_only=mapped_only)
        acks = self.store.list_signage_alert_acks()
        meta_map = self.store.list_signage_player_metadata()
        previews = self.store.list_signage_playlist_previews()
        all_playlists = self.store.list_signage_playlists()
        playlist_id_by_name: dict[str, int] = {
            str(pl["name"]).strip().lower(): int(pl["playlist_id"])
            for pl in all_playlists
            if pl.get("name")
        }

        all_floors_set: set[str] = set()
        for m in meta_map.values():
            fl = (m.get("floor") or "").strip()
            if fl:
                all_floors_set.add(fl)
        floor_filter = (floor or "").strip().lower()
        apply_floor_filter = bool(floor_filter and floor_filter not in ("compound", "all"))

        players: list[SignagePlayerStatus] = []
        mapped_count = 0
        active_count = 0
        online_count = 0
        alerting_count = 0
        showing_alert_count = 0
        routine_content_count = 0

        for r in rows:
            pid = int(r["player_id"])
            meta_row = meta_map.get(pid)
            if apply_floor_filter:
                row_floor = str((meta_row or {}).get("floor") or "").strip().lower()
                if row_floor != floor_filter:
                    continue

            has_coords = bool(r.get("has_coordinates"))
            conn_status = str(r.get("connectivity_status") or "OFFLINE")
            alert_cnt = int(r.get("alert_count") or 0)
            is_online = conn_status in ("ONLINE", "ALERT")
            is_showing_alert = conn_status == "ALERT" or alert_cnt > 0

            if has_coords:
                mapped_count += 1
            if bool(r.get("active")):
                active_count += 1
            if is_online:
                online_count += 1
            if alert_cnt > 0:
                alerting_count += 1
            if is_showing_alert:
                showing_alert_count += 1
            elif is_online:
                routine_content_count += 1

            lc_dt = parse_navori_timestamp(r.get("last_contact_at"))
            last_report_secs = max(0, int((ts - lc_dt).total_seconds())) if lc_dt is not None else None

            cur_pl = r.get("current_playlist")
            now_showing = str(cur_pl) if (is_online and cur_pl) else None
            active_pl_id = playlist_id_by_name.get(str(cur_pl).strip().lower()) if cur_pl else None
            preview_url = (
                f"/v1/signage/playlists/{active_pl_id}/preview"
                if (is_online and active_pl_id is not None and active_pl_id in previews)
                else None
            )

            lld_meta = (
                SignagePlayerMetadata(
                    screen_code=meta_row.get("screen_code"),
                    floor=meta_row.get("floor"),
                    location=meta_row.get("location"),
                    zone=meta_row.get("zone"),
                    hardware_label=meta_row.get("hardware_label"),
                    nearest_camera_id=meta_row.get("nearest_camera_id"),
                    plan_x=meta_row.get("plan_x"),
                    plan_y=meta_row.get("plan_y"),
                    updated_at=_iso_utc(meta_row.get("updated_at")),
                )
                if meta_row
                else None
            )

            ack_row = acks.get(pid)
            ack_info = (
                SignageAlertAckInfo(
                    acked_by=str(ack_row["acked_by"]),
                    acked_at=_iso_utc(ack_row.get("acked_at")) or "",
                    note=ack_row.get("note"),
                    acked_alert_count=int(ack_row.get("acked_alert_count") or 0),
                )
                if ack_row
                else None
            )
            players.append(
                SignagePlayerStatus(
                    player_id=pid,
                    name=str(r["name"]),
                    serial_number=r.get("serial_number"),
                    group_id=r.get("group_id"),
                    group_name=r.get("group_name"),
                    plan=r.get("plan"),
                    active=bool(r.get("active")),
                    connectivity_status=conn_status,  # type: ignore[arg-type]
                    last_contact_at=_iso_utc(lc_dt),
                    last_report_seconds_ago=last_report_secs,
                    alert_count=alert_cnt,
                    showing_alert=is_showing_alert,
                    current_playlist=cur_pl,
                    now_showing=now_showing,
                    active_playlist_id=active_pl_id,
                    preview_url=preview_url,
                    supports_trigger=bool(r.get("supports_trigger")),
                    latitude=r.get("latitude"),
                    longitude=r.get("longitude"),
                    has_coordinates=has_coords,
                    lld_metadata=lld_meta,
                    local_ack=ack_info,
                    updated_at=_iso_utc(r.get("updated_at")),
                )
            )

        total = len(players)
        return SignageFleetSnapshot(
            updated_at=_iso_utc(ts) or "",
            total_count=total,
            online_count=online_count,
            offline_count=max(0, total - online_count),
            showing_alert_count=showing_alert_count,
            routine_content_count=routine_content_count,
            mapped_count=mapped_count,
            unmapped_count=total - mapped_count,
            active_count=active_count,
            alerting_count=alerting_count,
            floors=sorted(all_floors_set, key=_floor_sort_key),
            players=players,
        )

    def list_playlists(self, *, group_id: int | None = None) -> list[SignagePlaylistItem]:
        rows = self.store.list_signage_playlists(group_id=group_id)
        previews = self.store.list_signage_playlist_previews()
        out: list[SignagePlaylistItem] = []
        for r in rows:
            pl_id = int(r["playlist_id"])
            raw = r.get("raw_payload")
            has_prev = pl_id in previews
            out.append(
                SignagePlaylistItem(
                    playlist_id=pl_id,
                    group_id=r.get("group_id"),
                    name=str(r["name"]),
                    color=r.get("color"),
                    priority_option=r.get("priority_option"),
                    mute=bool(r.get("mute", True)),
                    content_items=_extract_playlist_contents(raw),
                    tickers=_extract_playlist_tickers(raw),
                    has_preview=has_prev,
                    preview_url=f"/v1/signage/playlists/{pl_id}/preview" if has_prev else None,
                )
            )
        return out

    async def ingest_sync_data(
        self,
        *,
        players_raw: list[dict[str, Any]],
        groups_raw: list[dict[str, Any]] | None = None,
        playlists_raw: list[dict[str, Any]] | None = None,
        playlist_group_id: int | None = None,
        force_publish: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(timezone.utc)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)

        group_names: dict[int, str] = {}
        for g in groups_raw or []:
            gid = g.get("Id") if g.get("Id") is not None else g.get("GroupId", g.get("group_id"))
            gname = g.get("Name") or g.get("GroupName") or g.get("name")
            if gid is not None and gname:
                group_names[int(gid)] = str(gname).strip()

        players_changed: list[int] = []
        emitted_events: list[dict[str, Any]] = []
        mqtt_topics: list[str] = []

        for raw_p in players_raw:
            norm = self._normalize_player(raw_p, group_names, ts)
            pid = norm["player_id"]
            self.store.upsert_signage_player(norm)

            sig = (
                norm["active"],
                norm["connectivity_status"],
                norm["alert_count"],
                norm["current_playlist"],
                norm["supports_trigger"],
                norm["has_coordinates"],
            )
            prev_sig = self._last_player_sigs.get(pid)
            if prev_sig != sig:
                self._last_player_sigs[pid] = sig
                players_changed.append(pid)

                if prev_sig is None:
                    ev_type = "PLAYER_DISCOVERED"
                    sev = "WARNING" if norm["alert_count"] > 0 else "INFO"
                    msg = (
                        f"Signage player '{norm['name']}' (ID {pid}, {norm['group_name'] or 'No Group'}) "
                        f"discovered: status={norm['connectivity_status']}, alerts={norm['alert_count']}"
                    )
                elif norm["alert_count"] != prev_sig[2]:
                    ev_type = "ALERT_COUNT_CHANGED"
                    sev = "HIGH" if norm["alert_count"] > prev_sig[2] else "INFO"
                    msg = f"Player '{norm['name']}' alerts changed {prev_sig[2]} -> {norm['alert_count']}"
                elif norm["current_playlist"] != prev_sig[3]:
                    ev_type = "PLAYLIST_CHANGED"
                    sev = "INFO"
                    msg = f"Player '{norm['name']}' playlist changed '{prev_sig[3]}' -> '{norm['current_playlist']}'"
                else:
                    ev_type = "STATUS_CHANGED"
                    sev = "WARNING" if norm["connectivity_status"] in ("OFFLINE", "ALERT") else "INFO"
                    msg = f"Player '{norm['name']}' status changed {prev_sig[1]} -> {norm['connectivity_status']}"

                self._seq += 1
                ev_id = f"signage-{pid}-{ts.strftime('%Y%m%dT%H%M%S')}-{self._seq}"
                ev_rec = {
                    "event_id": ev_id,
                    "player_id": pid,
                    "player_name": norm["name"],
                    "group_id": norm["group_id"],
                    "event_type": ev_type,
                    "severity": sev,
                    "message": msg,
                    "details": {
                        "active": norm["active"],
                        "connectivity_status": norm["connectivity_status"],
                        "alert_count": norm["alert_count"],
                        "current_playlist": norm["current_playlist"],
                        "supports_trigger": norm["supports_trigger"],
                    },
                    "event_time": ts,
                }
                self.store.insert_signage_event(ev_rec)
                emitted_events.append(ev_rec)

        playlists_changed = False
        if playlists_raw is not None:
            norm_playlists = [self._normalize_playlist(p, default_group_id=playlist_group_id) for p in playlists_raw]
            self.store.replace_signage_playlists(norm_playlists, group_id=playlist_group_id)
            digest_payload = [
                (p["playlist_id"], p["group_id"], p["name"], p["priority_option"], p["mute"])
                for p in sorted(norm_playlists, key=lambda x: x["playlist_id"])
            ]
            new_hash = hashlib.sha1(json.dumps(digest_payload).encode("utf-8")).hexdigest()
            if self._last_playlists_hash != new_hash:
                self._last_playlists_hash = new_hash
                playlists_changed = True

        # Archive raw Bronze snapshot when anything changed or forced
        if players_changed or playlists_changed or force_publish:
            raw_bundle = {
                "players": players_raw,
                "groups": groups_raw or [],
                "playlists": playlists_raw if playlists_raw is not None else [],
            }
            bronze_key = self.bronze_writer.write_signage_raw(
                raw_bundle,
                ts,
                f"sync_{ts.strftime('%Y%m%dT%H%M%S')}_{self._seq}",
            )
            self.store.insert_signage_raw("poll_sync", bronze_key, raw_bundle)

        fleet = self.build_fleet_snapshot(now=ts)
        if players_changed or force_publish:
            await self.mqtt.publish("signage/status", fleet.model_dump(mode="json"), qos=1, retain=True)
            mqtt_topics.append("signage/status")
            for ev in emitted_events:
                ev_topic = f"signage/players/{ev['player_id']}/events"
                await self.mqtt.publish(
                    ev_topic,
                    {**ev, "event_time": _iso_utc(ev["event_time"])},
                    qos=1,
                    retain=False,
                )
                mqtt_topics.append(ev_topic)

        playlists = self.list_playlists()
        if playlists_changed or (force_publish and playlists_raw is not None):
            await self.mqtt.publish(
                "signage/playlists",
                {
                    "updated_at": _iso_utc(ts),
                    "count": len(playlists),
                    "playlists": [p.model_dump(mode="json") for p in playlists],
                },
                qos=1,
                retain=True,
            )
            mqtt_topics.append("signage/playlists")

        return {
            "status": "synced",
            "synced_at": _iso_utc(ts),
            "total_players": fleet.total_count,
            "mapped_players": fleet.mapped_count,
            "unmapped_players": fleet.unmapped_count,
            "players_changed": len(players_changed),
            "playlists_count": len(playlists),
            "playlists_changed": playlists_changed,
            "mqtt_published_topics": mqtt_topics,
        }

    async def sync_from_navori(self, *, force_publish: bool = False) -> dict[str, Any]:
        """Pull live players, groups, and playlists from Navori QL SaaS."""
        if not self.client.is_configured:
            raise RuntimeError(
                "Navori SaaS client is not configured (set NAVORI_ENABLED=true, NAVORI_LOGIN, NAVORI_PASSWORD)."
            )
        groups_raw = await self.client.get_groups()
        players_raw = await self.client.get_players()

        # Also enrich players via GetPlayersById (Navori's GetPlayers omits TriggerAddon=true & PlayerAlertList)
        enriched_players: list[dict[str, Any]] = []
        for p in players_raw:
            pid = p.get("Id")
            if pid is not None:
                try:
                    detail = await self.client.get_player_by_id(int(pid))
                    if detail and detail.get("Id"):
                        enriched_players.append({**p, **detail})
                        continue
                except Exception as exc:
                    logger.debug("GetPlayersById(%s) enrichment skipped: %s", pid, exc)
            enriched_players.append(p)
        players_raw = enriched_players

        # Fetch playlists across discovered groups + allowed groups
        group_ids: set[int] = set(self._allowed_group_ids())
        for p in players_raw:
            gid = p.get("GroupId")
            if gid is not None:
                group_ids.add(int(gid))

        playlists_raw: list[dict[str, Any]] = []
        seen_pl: set[int] = set()
        for gid in sorted(group_ids):
            try:
                pls = await self.client.get_playlists(group_id=gid)
                for pl in pls:
                    pid = int(pl.get("Id") or 0)
                    if pid and pid not in seen_pl:
                        seen_pl.add(pid)
                        try:
                            pl_detail = await self.client.get_playlist_by_id(pid)
                            if pl_detail and pl_detail.get("Id"):
                                playlists_raw.append({**pl, **pl_detail})
                                continue
                        except Exception as exc:
                            logger.debug("GetPlaylistsById(%s) enrichment skipped: %s", pid, exc)
                        playlists_raw.append(pl)
            except Exception as exc:
                logger.warning("Failed to fetch Navori playlists for group %s: %s", gid, exc)

        return await self.ingest_sync_data(
            players_raw=players_raw,
            groups_raw=groups_raw,
            playlists_raw=playlists_raw,
            force_publish=force_publish,
        )

    async def get_player_detail(self, player_id: int, *, include_playback: bool = True) -> dict[str, Any]:
        cached = self.store.get_signage_player(player_id)
        live_detail: dict[str, Any] | None = None
        live_ok = False
        if self.client.is_configured:
            try:
                candidate = await self.client.get_player_by_id(player_id)
                if candidate and (candidate.get("Id") or candidate.get("Name")):
                    live_detail = candidate
                    live_ok = True
                    norm = self._normalize_player(live_detail, {}, datetime.now(timezone.utc))
                    self.store.upsert_signage_player(norm)
                    cached = self.store.get_signage_player(player_id)
                else:
                    logger.warning("Live GetPlayersById(%s) returned non-player payload: %s", player_id, candidate)
            except Exception as exc:
                logger.warning("Live GetPlayersById(%s) failed; falling back to cache: %s", player_id, exc)

        if cached is None:
            raise KeyError(f"Signage player '{player_id}' not found.")

        now_dt = datetime.now(timezone.utc)
        fleet = self.build_fleet_snapshot(now=now_dt)
        player_model = next((p for p in fleet.players if p.player_id == int(player_id)), None)
        player_dict = player_model.model_dump(mode="json") if player_model else dict(cached)

        alerts = (
            (live_detail or {}).get("PlayerAlertList")
            or (live_detail or {}).get("Alerts")
            or (live_detail or {}).get("AlertList")
            or []
        )

        # Build ordered playlist_loop with Playing / Next / In the loop states (D16.2.3)
        grp_id = player_model.group_id if player_model else cached.get("group_id")
        group_playlists = self.list_playlists(group_id=grp_id) if grp_id is not None else []
        if not group_playlists:
            group_playlists = self.list_playlists()

        is_online = (player_model.connectivity_status in ("ONLINE", "ALERT")) if player_model else False
        cur_name = (player_model.current_playlist or "").strip() if player_model else ""
        matched_idx: int | None = None
        if is_online and cur_name:
            for i, pl in enumerate(group_playlists):
                if pl.name.strip().lower() == cur_name.lower():
                    matched_idx = i
                    break

        playlist_loop: list[SignagePlaylistLoopItem] = []
        active_contents: list[dict[str, Any]] = []
        active_tickers: list[dict[str, Any]] = []
        next_up_name: str | None = None

        if group_playlists:
            next_idx = ((matched_idx + 1) % len(group_playlists)) if (matched_idx is not None and len(group_playlists) > 1) else None
            for i, pl in enumerate(group_playlists):
                if matched_idx is not None and i == matched_idx:
                    st = "Playing"
                    active_contents = [c.model_dump(mode="json") for c in pl.content_items]
                    active_tickers = list(pl.tickers)
                elif next_idx is not None and i == next_idx:
                    st = "Next"
                    next_up_name = pl.name
                else:
                    st = "In the loop"
                playlist_loop.append(
                    SignagePlaylistLoopItem(
                        position=i + 1,
                        playlist_id=pl.playlist_id,
                        name=pl.name,
                        state=st,  # type: ignore[arg-type]
                        content_count=len(pl.content_items),
                        preview_url=pl.preview_url,
                    )
                )

        # Today's alert/override messages for this player (D16.2.4)
        today_prefix = now_dt.strftime("%Y-%m-%d")
        recent_events = self.store.query_signage_events(player_id=int(player_id), limit=30)
        today_alert_messages = [
            {
                "event_id": ev["event_id"],
                "event_type": ev["event_type"],
                "severity": ev["severity"],
                "message": ev["message"],
                "event_time": _iso_utc(ev.get("event_time")) if isinstance(ev.get("event_time"), datetime) else str(ev.get("event_time") or ""),
            }
            for ev in recent_events
            if ev.get("event_type") in ("ALERT_COUNT_CHANGED", "TRIGGER_COMMAND_ACCEPTED")
            and str(ev.get("event_time") or "").startswith(today_prefix)
        ]

        # Optional same-day Riyadh playback report (single-click modal convenience)
        playback_today: dict[str, Any] | None = None
        if include_playback:
            try:
                playback_today = await self.get_playback_today(player_id)
            except Exception as exc:
                logger.warning("Live GetReportingDetails(%s) skipped in detail view: %s", player_id, exc)
                playback_today = {"player_id": int(player_id), "source": "unavailable", "entries": [], "error": str(exc)}

        lld = player_model.lld_metadata if player_model else None
        screen_card = {
            "screen_code": lld.screen_code if lld else None,
            "display_name": f"{lld.screen_code} {lld.location}".strip() if (lld and lld.screen_code and lld.location) else player_dict["name"],
            "status_label": "Online" if is_online else "Offline",
            "connectivity_status": player_dict["connectivity_status"],
            "last_report_seconds_ago": player_dict.get("last_report_seconds_ago"),
            "now_playing": player_dict.get("now_showing"),
            "next_up": next_up_name if is_online else None,
            "location": lld.location if lld else None,
            "zone": lld.zone if lld else None,
            "floor": lld.floor if lld else None,
            "hardware_label": (lld.hardware_label if (lld and lld.hardware_label) else f"Navori QL ({player_dict.get('plan') or 'Player'})"),
            "nearest_camera_id": lld.nearest_camera_id if lld else None,
            "source": "Digital signage (Navori)",
            "preview_url": player_dict.get("preview_url"),
        }

        return {
            "player": player_dict,
            "screen_card": screen_card,
            "playlist_loop": [item.model_dump(mode="json") for item in playlist_loop],
            "active_playlist_contents": active_contents,
            "active_playlist_tickers": active_tickers,
            "live_alerts": alerts,
            "today_alert_messages": today_alert_messages,
            "playback_today": playback_today,
            "source": "live_navori" if live_ok else "cde_cache",
        }

    async def get_playback_today(self, player_id: int) -> dict[str, Any]:
        start_s, end_s = riyadh_today_bounds(self.settings.navori_timezone)
        if not self.client.is_configured:
            cached = self.store.get_signage_player(player_id)
            if cached is None:
                raise KeyError(f"Signage player '{player_id}' not found.")
            return {
                "player_id": int(player_id),
                "timezone": self.settings.navori_timezone,
                "window_start": start_s,
                "window_end": end_s,
                "source": "offline_cache",
                "entries": [],
                "note": "NAVORI_ENABLED=false; enable live Navori SaaS client to query GetReportingDetails.",
            }
        raw = await self.client.get_reporting_details(player_id, start_date=start_s, end_date=end_s)
        entries = (
            raw.get("ReportingDetailList")
            or raw.get("ReportList")
            or raw.get("ReportingDetails")
            or raw.get("Data")
            or raw.get("Items")
            or []
        )
        return {
            "player_id": int(player_id),
            "timezone": self.settings.navori_timezone,
            "window_start": start_s,
            "window_end": end_s,
            "source": "live_navori",
            "navori_status": raw.get("Status"),
            "count": len(entries) if isinstance(entries, list) else 0,
            "entries": entries,
        }

    async def trigger_playback(
        self,
        *,
        player_id: int,
        action: str,
        playlist_id: int | None = None,
        operator: str = "operator",
        simulated: bool = False,
    ) -> dict[str, Any]:
        pid = int(player_id)
        allowed_players = self._allowed_player_ids()
        if allowed_players and pid not in allowed_players:
            raise PermissionError(
                f"Player {pid} is not in NAVORI_ALLOWED_PLAYER_IDS ({sorted(allowed_players)})."
            )

        if action == "Once" and playlist_id is None:
            raise ValueError("playlist_id is required when action='Once'.")

        # Verify player exists and supports TriggerAddon
        player_rec = self.store.get_signage_player(pid)
        if self.client.is_configured and not simulated:
            live_p = await self.client.get_player_by_id(pid)
            if live_p and (live_p.get("Id") or live_p.get("Name")):
                norm = self._normalize_player(live_p, {}, datetime.now(timezone.utc))
                self.store.upsert_signage_player(norm)
                player_rec = self.store.get_signage_player(pid)

        if player_rec is None:
            raise KeyError(f"Signage player '{pid}' not found.")
        if not bool(player_rec.get("active")):
            raise PermissionError(f"Player {pid} ('{player_rec['name']}') is not active.")
        if not bool(player_rec.get("supports_trigger")):
            raise PermissionError(
                f"Player {pid} ('{player_rec['name']}') does not have TriggerAddon enabled."
            )

        # Verify playlist belongs to an allowed group (and check GetPlaylistsById when live)
        playlist_name: str | None = None
        if playlist_id is not None:
            pl_id = int(playlist_id)
            allowed_groups = self._allowed_group_ids()
            pl_rec = next((p for p in self.store.list_signage_playlists() if int(p["playlist_id"]) == pl_id), None)
            if self.client.is_configured and not simulated:
                live_pl = await self.client.get_playlist_by_id(pl_id)
                if live_pl and (live_pl.get("Id") or live_pl.get("Name")):
                    pl_rec = self._normalize_playlist(live_pl)
            if pl_rec is None:
                raise KeyError(f"Playlist '{pl_id}' not found.")
            pl_group = pl_rec.get("group_id")
            if allowed_groups and pl_group is not None and int(pl_group) not in allowed_groups:
                raise PermissionError(
                    f"Playlist {pl_id} belongs to group {pl_group}, outside NAVORI_ALLOWED_GROUP_IDS ({sorted(allowed_groups)})."
                )
            playlist_name = str(pl_rec["name"])

        navori_resp: dict[str, Any]
        if simulated or not self.client.is_configured:
            if not simulated and not self.client.is_configured:
                raise RuntimeError(
                    "Navori SaaS client is not configured (set NAVORI_ENABLED=true or pass X-Simulated: true for UAT)."
                )
            navori_resp = {"Status": "SUCCESS", "Simulated": True}
        else:
            navori_resp = await self.client.trigger_content(
                player_id=pid,
                action=action,
                playlist_id=playlist_id,
            )
            nav_status = str(navori_resp.get("Status") or "").upper()
            if nav_status and nav_status != "SUCCESS":
                raise RuntimeError(
                    f"Navori TriggerContent({action}) rejected for player={pid}: {navori_resp}"
                )

        ts = datetime.now(timezone.utc)
        self._seq += 1
        ev_id = f"signage-trig-{pid}-{ts.strftime('%Y%m%dT%H%M%S')}-{self._seq}"
        ev_rec = {
            "event_id": ev_id,
            "player_id": pid,
            "player_name": player_rec["name"],
            "group_id": player_rec.get("group_id"),
            "event_type": "TRIGGER_COMMAND_ACCEPTED",
            "severity": "INFO",
            "message": f"TriggerContent ({action}) accepted for player '{player_rec['name']}' (playlist={playlist_name or playlist_id}) by {operator}",
            "details": {
                "action": action,
                "playlist_id": playlist_id,
                "playlist_name": playlist_name,
                "operator": operator,
                "simulated": simulated,
            },
            "event_time": ts,
        }
        self.store.insert_signage_event(ev_rec)
        ev_topic = f"signage/players/{pid}/events"
        await self.mqtt.publish(ev_topic, {**ev_rec, "event_time": _iso_utc(ts)}, qos=1, retain=False)

        return {
            "status": "command_accepted",
            "player_id": pid,
            "player_name": player_rec["name"],
            "action": action,
            "playlist_id": playlist_id,
            "playlist_name": playlist_name,
            "verification_note": (
                "Command accepted by Navori (not yet verified as playing). "
                f"Verify playback via GET /v1/signage/players/{pid}/playback-today."
            ),
            "navori_response": navori_resp,
            "mqtt_published_topics": [ev_topic],
        }

    async def ack_player_alert(
        self,
        *,
        player_id: int,
        acked_by: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        pid = int(player_id)
        player_rec = self.store.get_signage_player(pid)
        if player_rec is None:
            raise KeyError(f"Signage player '{pid}' not found.")

        ts = datetime.now(timezone.utc)
        ack = self.store.upsert_signage_alert_ack(
            {
                "player_id": pid,
                "acked_by": acked_by,
                "note": note,
                "acked_alert_count": int(player_rec.get("alert_count") or 0),
                "acked_at": ts,
            }
        )
        self._seq += 1
        ev_id = f"signage-ack-{pid}-{ts.strftime('%Y%m%dT%H%M%S')}-{self._seq}"
        ev_rec = {
            "event_id": ev_id,
            "player_id": pid,
            "player_name": player_rec["name"],
            "group_id": player_rec.get("group_id"),
            "event_type": "ALERT_ACKED",
            "severity": "INFO",
            "message": f"Local DT alert acknowledgement for '{player_rec['name']}' by {acked_by}",
            "details": {"acked_by": acked_by, "note": note, "acked_alert_count": ack["acked_alert_count"]},
            "event_time": ts,
        }
        self.store.insert_signage_event(ev_rec)

        fleet = self.build_fleet_snapshot(now=ts)
        await self.mqtt.publish("signage/status", fleet.model_dump(mode="json"), qos=1, retain=True)
        ev_topic = f"signage/players/{pid}/events"
        await self.mqtt.publish(ev_topic, {**ev_rec, "event_time": _iso_utc(ts)}, qos=1, retain=False)

        return {
            "status": "acknowledged_locally",
            "player_id": pid,
            "acked_by": ack["acked_by"],
            "acked_at": _iso_utc(ack["acked_at"]),
            "note": ack.get("note"),
            "acked_alert_count": int(ack["acked_alert_count"]),
            "note_scope": "Stored in CDE / Digital Twin only (not pushed back to Navori).",
            "mqtt_published_topics": ["signage/status", ev_topic],
        }

    async def set_player_metadata(self, player_id: int, metadata: dict[str, Any]) -> dict[str, Any]:
        pid = int(player_id)
        saved = self.store.upsert_signage_player_metadata(pid, metadata)
        ts = datetime.now(timezone.utc)
        fleet = self.build_fleet_snapshot(now=ts)
        await self.mqtt.publish("signage/status", fleet.model_dump(mode="json"), qos=1, retain=True)
        return {
            "status": "updated",
            "player_id": pid,
            "lld_metadata": {
                "screen_code": saved.get("screen_code"),
                "floor": saved.get("floor"),
                "location": saved.get("location"),
                "zone": saved.get("zone"),
                "hardware_label": saved.get("hardware_label"),
                "nearest_camera_id": saved.get("nearest_camera_id"),
                "plan_x": saved.get("plan_x"),
                "plan_y": saved.get("plan_y"),
                "updated_at": _iso_utc(saved.get("updated_at")),
            },
            "mqtt_published_topics": ["signage/status"],
        }

    async def save_playlist_preview(
        self,
        *,
        playlist_id: int,
        data: bytes,
        content_type: str = "image/png",
        caption: str | None = None,
    ) -> dict[str, Any]:
        pl_id = int(playlist_id)
        if not data:
            raise ValueError("Preview image payload cannot be empty.")
        clean_ct = content_type.split(";")[0].strip().lower() or "image/png"
        if not clean_ct.startswith("image/"):
            raise ValueError(f"Unsupported preview content_type '{clean_ct}'; expected image/*.")

        object_key = self.bronze_writer.write_signage_preview(pl_id, data, content_type=clean_ct)
        ts = datetime.now(timezone.utc)
        rec = self.store.upsert_signage_playlist_preview(
            {
                "playlist_id": pl_id,
                "object_key": object_key,
                "content_type": clean_ct,
                "file_size_bytes": len(data),
                "caption": caption,
                "updated_at": ts,
            }
        )

        # Republish playlists and fleet status so open Digital Twin screens refresh preview_url immediately
        playlists = self.list_playlists()
        fleet = self.build_fleet_snapshot(now=ts)
        await self.mqtt.publish(
            "signage/playlists",
            {"updated_at": _iso_utc(ts), "count": len(playlists), "playlists": [p.model_dump(mode="json") for p in playlists]},
            qos=1,
            retain=True,
        )
        await self.mqtt.publish("signage/status", fleet.model_dump(mode="json"), qos=1, retain=True)
        return {
            "status": "stored",
            "playlist_id": pl_id,
            "object_key": rec["object_key"],
            "content_type": rec["content_type"],
            "file_size_bytes": int(rec["file_size_bytes"]),
            "caption": rec.get("caption"),
            "preview_url": f"/v1/signage/playlists/{pl_id}/preview",
            "updated_at": _iso_utc(rec.get("updated_at")),
            "mqtt_published_topics": ["signage/playlists", "signage/status"],
        }

    def get_playlist_preview(self, playlist_id: int) -> tuple[bytes, str, dict[str, Any]]:
        pl_id = int(playlist_id)
        rec = self.store.get_signage_playlist_preview(pl_id)
        if rec is None:
            raise KeyError(f"No preview image cached for signage playlist '{pl_id}'.")
        data = self.bronze_writer.read_signage_preview(str(rec["object_key"]))
        return data, str(rec.get("content_type") or "image/png"), rec

    async def run_poller(self, stop_event: asyncio.Event | None = None) -> None:
        while not (stop_event and stop_event.is_set()):
            try:
                if self.client.is_configured:
                    await self.sync_from_navori()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Navori background poll error: %s", exc)
            await asyncio.sleep(max(10, int(self.settings.navori_poll_interval_seconds)))
