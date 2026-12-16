"""Persistence & Knowledge Graph repositories (MemoryStore + PostgresStore + MinIO/Local Lake)."""

from __future__ import annotations

import base64
import gzip
import json
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from etl.lake_io import LakeIO
from scripts.sync_brick_mapping import extract_brick_mappings, extract_kg_nodes_and_edges
from src.config import Settings


def _iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_dt(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    s = str(val).replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def encode_cursor(event_time: datetime, event_id: str) -> str:
    payload = json.dumps({"t": _iso_utc(event_time), "id": event_id}).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
    data = json.loads(raw.decode("utf-8"))
    return _parse_dt(data["t"]), str(data["id"])


class BronzeLakeWriter:
    """Persists raw CloudEvents JSON as gzip-compressed objects in MinIO or local lake directory."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.lake = LakeIO(
            minio_enabled=settings.minio_enabled,
            endpoint=settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            local_lake_dir=settings.local_lake_dir,
        )
        self.lake.ensure_buckets(
            [
                settings.minio_bucket_raw,
                settings.minio_bucket_curated,
                settings.minio_bucket_publish,
            ]
        )

    def write_raw_event(self, raw_payload: dict[str, Any], event_time: datetime, event_id: str) -> str:
        dt_part = event_time.astimezone(timezone.utc).strftime("%Y-%m-%d")
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in event_id)
        key = f"building/power/dt={dt_part}/{safe_id}.json.gz"
        compressed = gzip.compress(json.dumps(raw_payload, separators=(",", ":")).encode("utf-8"))
        return self.lake.put_bytes(
            self.settings.minio_bucket_raw,
            key,
            compressed,
            content_type="application/gzip",
        )

    def write_proscalar_raw_event(self, raw_payload: dict[str, Any], event_time: datetime, event_id: str) -> str:
        dt_part = event_time.astimezone(timezone.utc).strftime("%Y-%m-%d")
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in event_id)
        key = f"building/proscalar/dt={dt_part}/{safe_id}.json.gz"
        compressed = gzip.compress(json.dumps(raw_payload, separators=(",", ":")).encode("utf-8"))
        return self.lake.put_bytes(
            self.settings.minio_bucket_raw,
            key,
            compressed,
            content_type="application/gzip",
        )

    def write_sicc_raw_event(self, raw_payload: dict[str, Any], event_time: datetime, event_id: str) -> str:
        dt_part = event_time.astimezone(timezone.utc).strftime("%Y-%m-%d")
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in event_id)
        key = f"building/sicc_va/dt={dt_part}/{safe_id}.json.gz"
        compressed = gzip.compress(json.dumps(raw_payload, separators=(",", ":")).encode("utf-8"))
        return self.lake.put_bytes(
            self.settings.minio_bucket_raw,
            key,
            compressed,
            content_type="application/gzip",
        )

    def write_hikvision_raw_event(self, raw_payload: dict[str, Any], event_time: datetime, event_id: str) -> str:
        dt_part = event_time.astimezone(timezone.utc).strftime("%Y-%m-%d")
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in event_id)
        key = f"building/hikvision/dt={dt_part}/{safe_id}.json.gz"
        compressed = gzip.compress(json.dumps(raw_payload, separators=(",", ":")).encode("utf-8"))
        return self.lake.put_bytes(
            self.settings.minio_bucket_raw,
            key,
            compressed,
            content_type="application/gzip",
        )


class MemoryStore:
    """In-memory implementation of ontology, kg, raw, silver, and smart_building tables."""

    def __init__(self, ttl_path: Path | None = None) -> None:
        self.mappings: dict[tuple[str, str], dict[str, Any]] = {}
        self.mappings_by_sensor: dict[str, dict[str, Any]] = {}
        self.kg_nodes: dict[str, dict[str, Any]] = {}
        self.kg_edges: list[dict[str, Any]] = []
        self.raw_events: dict[tuple[str, str], dict[str, Any]] = {}
        self.silver_events: list[dict[str, Any]] = []
        self.latest_status: dict[str, dict[str, Any]] = {}
        self.gold_rollups: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.bacnet_readings: list[dict[str, Any]] = []
        self.bacnet_gold_rollups: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.proscalar_raw: dict[str, dict[str, Any]] = {}
        self.proscalar_silver: list[dict[str, Any]] = []
        self.proscalar_gold: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.sicc_raw: dict[str, dict[str, Any]] = {}
        self.sicc_silver: list[dict[str, Any]] = []
        self.sicc_gold: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.hikvision_raw: dict[str, dict[str, Any]] = {}
        self.hikvision_silver: list[dict[str, Any]] = []
        self.door_latest_status: dict[str, dict[str, Any]] = {}
        self.hikvision_gold: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.correlations: dict[str, dict[str, Any]] = {}

        if ttl_path and ttl_path.exists():
            self.seed_from_ttl(ttl_path)

    def seed_from_ttl(self, ttl_path: Path) -> None:
        for m in extract_brick_mappings(ttl_path):
            self.mappings[(m["school_id"], m["sensor_id"])] = m
            self.mappings_by_sensor[m["sensor_id"]] = m

        nodes, edges = extract_kg_nodes_and_edges(ttl_path)
        for n in nodes:
            self.kg_nodes[n["node_id"]] = n
        self.kg_edges = list(edges)

    def get_mapping(self, school_id: str, sensor_id: str) -> dict[str, Any] | None:
        return self.mappings.get((school_id, sensor_id)) or self.mappings_by_sensor.get(sensor_id)

    def list_sensors(self, school_id: str | None = None, subsystem: str | None = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for m in self.mappings.values():
            if school_id and m["school_id"] != school_id:
                continue
            if subsystem and m.get("subsystem", "power") != subsystem:
                continue
            latest = self.latest_status.get(m["sensor_id"])
            results.append(
                {
                    **m,
                    "latest_status": latest,
                }
            )
        return sorted(results, key=lambda x: (x["school_id"], x["sensor_id"]))

    def has_raw_event(self, source: str, event_id: str) -> bool:
        return (source, event_id) in self.raw_events

    def insert_raw_event(self, record: dict[str, Any]) -> bool:
        key = (record["source"], record["event_id"])
        if key in self.raw_events:
            return False
        self.raw_events[key] = record
        return True

    def insert_silver_event(self, record: dict[str, Any]) -> None:
        # Enforce idempotency on (source, event_id)
        for existing in self.silver_events:
            if existing["source"] == record["source"] and existing["event_id"] == record["event_id"]:
                return
        self.silver_events.append(record)

    def upsert_latest_status(self, record: dict[str, Any]) -> None:
        sensor_id = record["sensor_id"]
        rec = {
            "vendor_raw_value": None,
            "last_heartbeat_at": datetime.now(timezone.utc),
            **record,
        }
        existing = self.latest_status.get(sensor_id)
        if existing is None or _parse_dt(rec["last_event_time"]) >= _parse_dt(existing["last_event_time"]):
            self.latest_status[sensor_id] = rec

    def touch_heartbeat(self, sensor_ids: list[str], heartbeat_at: datetime) -> int:
        updated = 0
        for sid in sensor_ids:
            existing = self.latest_status.get(sid)
            if existing is not None:
                existing["last_heartbeat_at"] = heartbeat_at
                existing["updated_at"] = heartbeat_at
                updated += 1
        return updated

    def list_latest_statuses_by_school(self, school_id: str | None = None) -> list[dict[str, Any]]:
        rows = list(self.latest_status.values())
        if school_id:
            rows = [r for r in rows if r["school_id"] == school_id]
        return sorted(rows, key=lambda r: (r["school_id"], r["sensor_id"]))

    def get_sensor_status(self, sensor_id: str) -> dict[str, Any] | None:
        return self.latest_status.get(sensor_id)

    def query_power_events(
        self,
        *,
        school_id: str | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        simulated: bool | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        rows = list(self.silver_events)
        if school_id:
            rows = [r for r in rows if r["school_id"] == school_id]
        if from_dt:
            rows = [r for r in rows if _parse_dt(r["event_time"]) >= from_dt]
        if to_dt:
            rows = [r for r in rows if _parse_dt(r["event_time"]) <= to_dt]
        if simulated is not None:
            rows = [r for r in rows if bool(r["is_simulated"]) == simulated]

        rows.sort(key=lambda r: (_parse_dt(r["event_time"]), r["event_id"]), reverse=True)

        if cursor:
            c_time, c_id = decode_cursor(cursor)
            rows = [
                r
                for r in rows
                if (_parse_dt(r["event_time"]), r["event_id"]) < (c_time, c_id)
            ]

        page = rows[:limit]
        next_cursor = None
        if len(rows) > limit and page:
            last = page[-1]
            next_cursor = encode_cursor(_parse_dt(last["event_time"]), last["event_id"])
        return page, next_cursor

    def upsert_gold_rollups(self, rows: list[dict[str, Any]]) -> int:
        for r in rows:
            key = (
                r["school_id"],
                r["building_id"],
                r["brick_equipment_uri"],
                r["sensor_id"],
                _iso_utc(_parse_dt(r["time_bucket"])),
                r["granularity"],
                bool(r["is_simulated"]),
            )
            self.gold_rollups[key] = r
        return len(rows)

    def refresh_gold_rollups_for_sensor(self, school_id: str, sensor_id: str) -> int:
        from etl.silver_to_gold import compute_gold_rollups_from_records

        matching = [
            e for e in self.silver_events if e["school_id"] == school_id and e["sensor_id"] == sensor_id
        ]
        if not matching:
            return 0
        computed = compute_gold_rollups_from_records(matching)
        return self.upsert_gold_rollups(computed)

    def query_gold_rollups(
        self,
        *,
        school_id: str | None = None,
        building_id: str | None = None,
        granularity: str = "HOURLY",
        include_simulated: bool = False,
    ) -> list[dict[str, Any]]:
        rows = list(self.gold_rollups.values())
        if not rows and self.silver_events:
            # Dynamically compute Gold rollups from current Silver events for seamless live queries
            from etl.silver_to_gold import compute_gold_rollups_from_records

            computed = compute_gold_rollups_from_records(self.silver_events)
            rows = computed

        filtered = []
        for r in rows:
            if school_id and r["school_id"] != school_id:
                continue
            if building_id and r["building_id"] != building_id and r["building_name"] != building_id:
                continue
            if r["granularity"] != granularity:
                continue
            if not include_simulated and bool(r["is_simulated"]):
                continue
            filtered.append(r)

        filtered.sort(key=lambda r: (_iso_utc(_parse_dt(r["time_bucket"])), r["sensor_id"]), reverse=True)
        return filtered

    def upsert_bacnet_gold_rollups(self, rows: list[dict[str, Any]]) -> int:
        for r in rows:
            key = (
                r["site_code"],
                r["brick_point_uri"],
                r["sensor_id"],
                _iso_utc(_parse_dt(r["time_bucket"])),
                r["granularity"],
            )
            self.bacnet_gold_rollups[key] = r
        return len(rows)

    def query_bacnet_gold_rollups(
        self,
        *,
        site_code: str | None = None,
        granularity: str = "HOURLY",
    ) -> list[dict[str, Any]]:
        rows = list(self.bacnet_gold_rollups.values())
        if not rows and self.bacnet_readings:
            from etl.bacnet_to_smart_building import compute_bacnet_gold_rollups

            rows = compute_bacnet_gold_rollups(self.bacnet_readings, list(self.mappings.values()))

        filtered = [
            r
            for r in rows
            if r["granularity"] == granularity and (not site_code or r["site_code"] == site_code)
        ]
        filtered.sort(key=lambda r: (_iso_utc(_parse_dt(r["time_bucket"])), r["sensor_id"]), reverse=True)
        return filtered

    def list_all_mappings(self) -> list[dict[str, Any]]:
        return list(self.mappings.values())

    def insert_proscalar_raw(self, record: dict[str, Any]) -> bool:
        eid = str(record["event_id"])
        if eid in self.proscalar_raw:
            return False
        self.proscalar_raw[eid] = record
        return True

    def insert_proscalar_silver(self, record: dict[str, Any]) -> None:
        for existing in self.proscalar_silver:
            if existing["event_id"] == record["event_id"]:
                return
        self.proscalar_silver.append(record)

    def refresh_proscalar_and_correlations(self, window_seconds: int = 900) -> dict[str, int]:
        from etl.proscalar_to_smart_building import (
            compute_proscalar_gold_rollups,
            correlate_cross_vertical_faults,
        )

        gold = compute_proscalar_gold_rollups(self.proscalar_silver)
        for r in gold:
            key = (
                r["school_id"],
                r["brick_point_uri"],
                r["sensor_id"],
                _iso_utc(_parse_dt(r["time_bucket"])),
                r["granularity"],
            )
            self.proscalar_gold[key] = r

        corrs = correlate_cross_vertical_faults(
            power_events=self.silver_events,
            proscalar_events=self.proscalar_silver,
            kg_edges=self.kg_edges,
            kg_nodes=self.kg_nodes,
            window_seconds=window_seconds,
        )
        for c in corrs:
            self.correlations[c["correlation_id"]] = c
        return {"gold_rollups_written": len(gold), "correlations_detected": len(corrs)}

    def query_proscalar_gold_rollups(
        self,
        *,
        school_id: str | None = None,
        granularity: str = "HOURLY",
    ) -> list[dict[str, Any]]:
        rows = list(self.proscalar_gold.values())
        if not rows and self.proscalar_silver:
            self.refresh_proscalar_and_correlations()
            rows = list(self.proscalar_gold.values())
        filtered = [
            r
            for r in rows
            if r["granularity"] == granularity and (not school_id or r["school_id"] == school_id)
        ]
        filtered.sort(key=lambda r: (_iso_utc(_parse_dt(r["time_bucket"])), r["sensor_id"]), reverse=True)
        return filtered

    def insert_sicc_raw(self, record: dict[str, Any]) -> bool:
        eid = str(record["event_id"])
        if eid in self.sicc_raw:
            return False
        self.sicc_raw[eid] = record
        return True

    def insert_sicc_silver(self, record: dict[str, Any]) -> None:
        for existing in self.sicc_silver:
            if existing["event_id"] == record["event_id"]:
                return
        self.sicc_silver.append(record)

    def refresh_sicc_and_correlations(self, window_seconds: int = 900) -> dict[str, int]:
        from etl.sicc_to_smart_building import (
            compute_sicc_gold_rollups,
            correlate_sicc_cross_vertical_events,
        )

        gold = compute_sicc_gold_rollups(self.sicc_silver)
        for r in gold:
            key = (
                r["site_code"],
                r["brick_point_uri"],
                r["sensor_id"],
                _iso_utc(_parse_dt(r["time_bucket"])),
                r["granularity"],
            )
            self.sicc_gold[key] = r

        corrs = correlate_sicc_cross_vertical_events(
            sicc_events=self.sicc_silver,
            power_events=self.silver_events,
            kg_edges=self.kg_edges,
            kg_nodes=self.kg_nodes,
            window_seconds=window_seconds,
        )
        for c in corrs:
            self.correlations[c["correlation_id"]] = c
        return {"gold_rollups_written": len(gold), "correlations_detected": len(corrs)}

    def query_sicc_gold_rollups(
        self,
        *,
        site_code: str | None = None,
        granularity: str = "HOURLY",
    ) -> list[dict[str, Any]]:
        rows = list(self.sicc_gold.values())
        if not rows and self.sicc_silver:
            self.refresh_sicc_and_correlations()
            rows = list(self.sicc_gold.values())
        filtered = [
            r
            for r in rows
            if r["granularity"] == granularity and (not site_code or r["site_code"] == site_code)
        ]
        filtered.sort(key=lambda r: (_iso_utc(_parse_dt(r["time_bucket"])), r["sensor_id"]), reverse=True)
        return filtered

    def query_cross_vertical_correlations(
        self,
        *,
        confidence: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if not self.correlations and self.proscalar_silver and self.silver_events:
            self.refresh_proscalar_and_correlations()
        rows = list(self.correlations.values())
        if confidence:
            rows = [r for r in rows if str(r["confidence"]).upper() == confidence.upper()]
        rows.sort(key=lambda r: (r["root_cause_time"], -r["hop_distance"]), reverse=True)
        return rows[:limit]

    def insert_hikvision_raw(self, record: dict[str, Any]) -> bool:
        eid = str(record["event_id"])
        if eid in self.hikvision_raw:
            return False
        self.hikvision_raw[eid] = record
        return True

    def insert_hikvision_silver(self, record: dict[str, Any]) -> None:
        for existing in self.hikvision_silver:
            if existing["event_id"] == record["event_id"]:
                return
        self.hikvision_silver.append(record)

    def upsert_door_latest_status(self, record: dict[str, Any]) -> None:
        door_id = record["door_id"]
        existing = self.door_latest_status.get(door_id)
        if existing is None or _parse_dt(record["last_event_time"]) >= _parse_dt(existing["last_event_time"]):
            self.door_latest_status[door_id] = record

    def list_door_latest_statuses(self, school_id: str | None = None) -> list[dict[str, Any]]:
        rows = list(self.door_latest_status.values())
        if school_id:
            rows = [r for r in rows if r["school_id"] == school_id]
        return sorted(rows, key=lambda r: (r["school_id"], r["door_id"]))

    def query_hikvision_events(
        self,
        *,
        school_id: str | None = None,
        door_id: str | None = None,
        event_category: str | None = None,
        simulated: bool | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        rows = list(self.hikvision_silver)
        if school_id:
            rows = [r for r in rows if r["school_id"] == school_id]
        if door_id:
            rows = [r for r in rows if r["door_id"] == door_id]
        if event_category:
            rows = [r for r in rows if r["event_category"] == event_category.upper()]
        if simulated is not None:
            rows = [r for r in rows if bool(r["is_simulated"]) == simulated]
        rows.sort(key=lambda r: (_parse_dt(r["happen_time"]), r["event_id"]), reverse=True)
        return rows[:limit]

    def get_hikvision_event(self, event_id: str) -> dict[str, Any] | None:
        for r in self.hikvision_silver:
            if r["event_id"] == event_id:
                return r
        return None

    def refresh_hikvision_gold_rollups(self, school_id: str, door_id: str) -> int:
        matching = [
            r for r in self.hikvision_silver if r["school_id"] == school_id and r["door_id"] == door_id
        ]
        if not matching:
            return 0
        grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for r in matching:
            dt = _parse_dt(r["happen_time"]).astimezone(timezone.utc)
            h_bucket = dt.replace(minute=0, second=0, microsecond=0)
            d_bucket = dt.replace(hour=0, minute=0, second=0, microsecond=0)
            for gran, bucket in (("HOURLY", h_bucket), ("DAILY", d_bucket)):
                key = (school_id, door_id, _iso_utc(bucket), gran, bool(r["is_simulated"]))
                grouped.setdefault(key, []).append(r)

        written = 0
        for key, evs in grouped.items():
            evs.sort(key=lambda x: _parse_dt(x["happen_time"]))
            last = evs[-1]
            self.hikvision_gold[key] = {
                "school_id": school_id,
                "door_id": door_id,
                "door_name": last["door_name"],
                "brick_equipment_uri": last.get("brick_equipment_uri"),
                "time_bucket": key[2],
                "granularity": key[3],
                "is_simulated": key[4],
                "total_events": len(evs),
                "granted_count": sum(1 for e in evs if e["event_category"] == "ACCESS_GRANTED"),
                "denied_count": sum(1 for e in evs if e["event_category"] == "ACCESS_DENIED"),
                "forced_open_count": sum(1 for e in evs if e["door_state"] == "FORCED_OPEN"),
                "tailgating_count": sum(1 for e in evs if e["door_state"] == "TAILGATING"),
                "door_alarm_count": sum(1 for e in evs if e["event_category"] == "DOOR_ALARM"),
                "latest_door_state": last["door_state"],
                "latest_event_type": int(last["event_type"]),
                "latest_severity": last["severity"],
            }
            written += 1
        return written

    def query_hikvision_gold_rollups(
        self,
        *,
        school_id: str | None = None,
        granularity: str = "HOURLY",
        include_simulated: bool = False,
    ) -> list[dict[str, Any]]:
        rows = [
            r
            for r in self.hikvision_gold.values()
            if r["granularity"] == granularity
            and (not school_id or r["school_id"] == school_id)
            and (include_simulated or not bool(r["is_simulated"]))
        ]
        rows.sort(key=lambda r: (_iso_utc(_parse_dt(r["time_bucket"])), r["door_id"]), reverse=True)
        return rows

    def traverse_kg(
        self,
        asset_uri: str,
        *,
        direction: str = "downstream",
        relation_type: str = "FEEDS",
        max_hops: int = 6,
    ) -> list[dict[str, Any]]:
        """BFS traversal over kg.edges matching PostgreSQL WITH RECURSIVE semantics."""
        visited: set[str] = {asset_uri}
        queue: deque[tuple[str, int, list[str]]] = deque([(asset_uri, 0, [asset_uri])])
        results: list[dict[str, Any]] = []

        while queue:
            current, hop, path = queue.popleft()
            if hop >= max_hops:
                continue

            for edge in self.kg_edges:
                if edge["relation_type"] != relation_type:
                    continue
                if direction == "downstream" and edge["source_id"] == current:
                    nxt = edge["target_id"]
                elif direction == "upstream" and edge["target_id"] == current:
                    nxt = edge["source_id"]
                else:
                    continue

                if nxt in visited:
                    continue
                visited.add(nxt)
                node = self.kg_nodes.get(
                    nxt,
                    {
                        "node_id": nxt,
                        "entity_category": "Asset",
                        "entity_type": "unknown",
                        "label": nxt,
                        "properties": {},
                    },
                )
                next_path = [*path, nxt]
                results.append(
                    {
                        "node_id": node["node_id"],
                        "entity_category": node["entity_category"],
                        "entity_type": node["entity_type"],
                        "label": node["label"],
                        "hop": hop + 1,
                        "path": next_path,
                        "properties": node.get("properties", {}),
                    }
                )
                queue.append((nxt, hop + 1, next_path))

        return results


class PostgresStore:
    """PostgreSQL implementation targeting cde_datamart (ontology, kg, raw, silver, smart_building)."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.database_url, row_factory=dict_row)

    def get_mapping(self, school_id: str, sensor_id: str) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM ontology.brick_entity_mapping
                WHERE sensor_id = %s AND school_id = %s AND is_active = TRUE
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (sensor_id, school_id),
            )
            return cur.fetchone()

    def list_sensors(self, school_id: str | None = None, subsystem: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            sql = """
                SELECT m.*, s.power_status AS latest_power_status,
                       s.alert_type AS latest_alert_type,
                       s.voltage_v AS latest_voltage_v,
                       s.last_event_time,
                       s.is_simulated AS latest_is_simulated
                FROM ontology.brick_entity_mapping m
                LEFT JOIN silver.sensor_latest_status s ON s.sensor_id = m.sensor_id
                WHERE m.is_active = TRUE
            """
            params: list[Any] = []
            if school_id:
                sql += " AND m.school_id = %s"
                params.append(school_id)
            if subsystem:
                sql += " AND m.subsystem = %s"
                params.append(subsystem)
            sql += " ORDER BY m.school_id, m.sensor_id"
            cur.execute(sql, params)
            return list(cur.fetchall())

    def has_raw_event(self, source: str, event_id: str) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM raw.power_events WHERE source = %s AND event_id = %s LIMIT 1",
                (source, event_id),
            )
            return cur.fetchone() is not None

    def insert_raw_event(self, record: dict[str, Any]) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO raw.power_events (
                    source, event_id, webhook_id, specversion, event_type, subject,
                    event_time, s3_object_key, raw_payload, is_simulated,
                    is_quarantined, quarantine_reason
                ) VALUES (
                    %(source)s, %(event_id)s, %(webhook_id)s, %(specversion)s, %(event_type)s, %(subject)s,
                    %(event_time)s, %(s3_object_key)s, %(raw_payload)s::jsonb, %(is_simulated)s,
                    %(is_quarantined)s, %(quarantine_reason)s
                )
                ON CONFLICT (source, event_id) DO NOTHING
                RETURNING raw_id
                """,
                {**record, "raw_payload": json.dumps(record["raw_payload"])},
            )
            inserted = cur.fetchone() is not None
            conn.commit()
            return inserted

    def insert_silver_event(self, record: dict[str, Any]) -> None:
        payload = {"vendor_raw_value": None, **record}
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO silver.fact_power_events (
                    source, event_id, school_id, sensor_id, event_time, event_type,
                    power_status, alert_type, severity, voltage_v, vendor_raw_value, is_simulated,
                    building_id, building_name, level, room_id, room_name, panel_name,
                    brick_site_uri, brick_building_uri, brick_floor_uri, brick_room_uri,
                    brick_equipment_uri, brick_equipment_class,
                    alarm_point_uri, status_point_uri, voltage_point_uri, ontology_version
                ) VALUES (
                    %(source)s, %(event_id)s, %(school_id)s, %(sensor_id)s, %(event_time)s, %(event_type)s,
                    %(power_status)s, %(alert_type)s, %(severity)s, %(voltage_v)s, %(vendor_raw_value)s, %(is_simulated)s,
                    %(building_id)s, %(building_name)s, %(level)s, %(room_id)s, %(room_name)s, %(panel_name)s,
                    %(brick_site_uri)s, %(brick_building_uri)s, %(brick_floor_uri)s, %(brick_room_uri)s,
                    %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(alarm_point_uri)s, %(status_point_uri)s, %(voltage_point_uri)s, %(ontology_version)s
                )
                ON CONFLICT (source, event_id) DO NOTHING
                """,
                payload,
            )
            conn.commit()

    def upsert_latest_status(self, record: dict[str, Any]) -> None:
        payload = {"vendor_raw_value": None, **record}
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO silver.sensor_latest_status (
                    sensor_id, school_id, last_event_id, last_source,
                    power_status, alert_type, severity, voltage_v, vendor_raw_value, is_simulated,
                    last_event_time, last_heartbeat_at,
                    building_id, building_name, level, room_id, room_name, panel_name,
                    brick_site_uri, brick_building_uri, brick_floor_uri, brick_room_uri,
                    brick_equipment_uri, brick_equipment_class,
                    alarm_point_uri, status_point_uri, voltage_point_uri, ontology_version
                ) VALUES (
                    %(sensor_id)s, %(school_id)s, %(last_event_id)s, %(last_source)s,
                    %(power_status)s, %(alert_type)s, %(severity)s, %(voltage_v)s, %(vendor_raw_value)s, %(is_simulated)s,
                    %(last_event_time)s, NOW(),
                    %(building_id)s, %(building_name)s, %(level)s, %(room_id)s, %(room_name)s, %(panel_name)s,
                    %(brick_site_uri)s, %(brick_building_uri)s, %(brick_floor_uri)s, %(brick_room_uri)s,
                    %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(alarm_point_uri)s, %(status_point_uri)s, %(voltage_point_uri)s, %(ontology_version)s
                )
                ON CONFLICT (sensor_id) DO UPDATE SET
                    last_event_id = EXCLUDED.last_event_id,
                    last_source = EXCLUDED.last_source,
                    power_status = EXCLUDED.power_status,
                    alert_type = EXCLUDED.alert_type,
                    severity = EXCLUDED.severity,
                    voltage_v = EXCLUDED.voltage_v,
                    vendor_raw_value = EXCLUDED.vendor_raw_value,
                    is_simulated = EXCLUDED.is_simulated,
                    last_event_time = EXCLUDED.last_event_time,
                    last_heartbeat_at = NOW(),
                    updated_at = NOW()
                WHERE EXCLUDED.last_event_time >= silver.sensor_latest_status.last_event_time
                """,
                payload,
            )
            conn.commit()

    def touch_heartbeat(self, sensor_ids: list[str], heartbeat_at: datetime) -> int:
        if not sensor_ids:
            return 0
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE silver.sensor_latest_status
                SET last_heartbeat_at = %s,
                    updated_at = NOW()
                WHERE sensor_id = ANY(%s)
                """,
                (heartbeat_at, sensor_ids),
            )
            updated = cur.rowcount or 0
            conn.commit()
            return updated

    def list_latest_statuses_by_school(self, school_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            if school_id:
                cur.execute(
                    "SELECT * FROM silver.sensor_latest_status WHERE school_id = %s ORDER BY sensor_id",
                    (school_id,),
                )
            else:
                cur.execute("SELECT * FROM silver.sensor_latest_status ORDER BY school_id, sensor_id")
            return list(cur.fetchall())

    def get_sensor_status(self, sensor_id: str) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM silver.sensor_latest_status WHERE sensor_id = %s",
                (sensor_id,),
            )
            return cur.fetchone()

    def query_power_events(
        self,
        *,
        school_id: str | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        simulated: bool | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        clauses: list[str] = ["1=1"]
        params: list[Any] = []
        if school_id:
            clauses.append("school_id = %s")
            params.append(school_id)
        if from_dt:
            clauses.append("event_time >= %s")
            params.append(from_dt)
        if to_dt:
            clauses.append("event_time <= %s")
            params.append(to_dt)
        if simulated is not None:
            clauses.append("is_simulated = %s")
            params.append(simulated)
        if cursor:
            c_time, c_id = decode_cursor(cursor)
            clauses.append("(event_time, event_id) < (%s, %s)")
            params.extend([c_time, c_id])

        sql = f"""
            SELECT *
            FROM silver.fact_power_events
            WHERE {' AND '.join(clauses)}
            ORDER BY event_time DESC, event_id DESC
            LIMIT %s
        """
        params.append(limit + 1)

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            rows = list(cur.fetchall())

        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = encode_cursor(_parse_dt(last["event_time"]), last["event_id"])
        return rows, next_cursor

    def query_gold_rollups(
        self,
        *,
        school_id: str | None = None,
        building_id: str | None = None,
        granularity: str = "HOURLY",
        include_simulated: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = ["granularity = %s"]
        params: list[Any] = [granularity]
        if school_id:
            clauses.append("school_id = %s")
            params.append(school_id)
        if building_id:
            clauses.append("(building_id = %s OR building_name = %s)")
            params.extend([building_id, building_id])
        if not include_simulated:
            clauses.append("is_simulated = FALSE")

        sql = f"""
            SELECT *
            FROM smart_building.gold_building_telemetry_rollups
            WHERE {' AND '.join(clauses)}
            ORDER BY time_bucket DESC, sensor_id ASC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def query_bacnet_gold_rollups(
        self,
        *,
        site_code: str | None = None,
        granularity: str = "HOURLY",
    ) -> list[dict[str, Any]]:
        clauses = ["granularity = %s"]
        params: list[Any] = [granularity]
        if site_code:
            clauses.append("site_code = %s")
            params.append(site_code)

        sql = f"""
            SELECT *
            FROM smart_building.gold_bacnet_telemetry_rollups
            WHERE {' AND '.join(clauses)}
            ORDER BY time_bucket DESC, sensor_id ASC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def list_all_mappings(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM ontology.brick_entity_mapping WHERE is_active = TRUE")
            return list(cur.fetchall())

    def insert_proscalar_raw(self, record: dict[str, Any]) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO raw.proscalar_events (
                    event_id, webhook_type, event_code, event_source_name, event_point_name,
                    event_time, s3_object_key, raw_payload, is_quarantined, quarantine_reason
                ) VALUES (
                    %(event_id)s, %(webhook_type)s, %(event_code)s, %(event_source_name)s, %(event_point_name)s,
                    %(event_time)s, %(s3_object_key)s, %(raw_payload)s::jsonb, %(is_quarantined)s, %(quarantine_reason)s
                )
                ON CONFLICT (event_id) DO NOTHING
                RETURNING raw_id
                """,
                {**record, "raw_payload": json.dumps(record["raw_payload"])},
            )
            inserted = cur.fetchone() is not None
            conn.commit()
            return inserted

    def insert_proscalar_silver(self, record: dict[str, Any]) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO silver.fact_proscalar_events (
                    event_id, school_id, sensor_id, event_source_name, event_code,
                    event_category, severity, state, message, event_time,
                    building_id, building_name, level, room_name, equipment_name,
                    brick_building_uri, brick_room_uri, brick_equipment_uri, brick_equipment_class,
                    brick_point_uri, brick_point_class, subsystem
                ) VALUES (
                    %(event_id)s, %(school_id)s, %(sensor_id)s, %(event_source_name)s, %(event_code)s,
                    %(event_category)s, %(severity)s, %(state)s, %(message)s, %(event_time)s,
                    %(building_id)s, %(building_name)s, %(level)s, %(room_name)s, %(equipment_name)s,
                    %(brick_building_uri)s, %(brick_room_uri)s, %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(brick_point_uri)s, %(brick_point_class)s, %(subsystem)s
                )
                ON CONFLICT (event_id) DO NOTHING
                """,
                record,
            )
            conn.commit()

    def refresh_proscalar_and_correlations(
        self,
        *,
        lake: Any | None = None,
        bucket_publish: str = "lake-publish",
        window_seconds: int = 900,
    ) -> dict[str, Any]:
        from etl.proscalar_to_smart_building import sync_proscalar_and_correlations_postgres

        return sync_proscalar_and_correlations_postgres(
            database_url=self.database_url,
            lake=lake,
            bucket_publish=bucket_publish,
            window_seconds=window_seconds,
        )

    def query_proscalar_gold_rollups(
        self,
        *,
        school_id: str | None = None,
        granularity: str = "HOURLY",
    ) -> list[dict[str, Any]]:
        clauses = ["granularity = %s"]
        params: list[Any] = [granularity]
        if school_id:
            clauses.append("school_id = %s")
            params.append(school_id)
        sql = f"""
            SELECT *
            FROM smart_building.gold_proscalar_telemetry_rollups
            WHERE {' AND '.join(clauses)}
            ORDER BY time_bucket DESC, sensor_id ASC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def insert_sicc_raw(self, record: dict[str, Any]) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO raw.sicc_va_events (
                    event_id, site_name, incident_type, device_name, camera_name,
                    webhook_id, mode, event_time, s3_object_key, raw_payload,
                    is_quarantined, quarantine_reason
                ) VALUES (
                    %(event_id)s, %(site_name)s, %(incident_type)s, %(device_name)s, %(camera_name)s,
                    %(webhook_id)s, %(mode)s, %(event_time)s, %(s3_object_key)s, %(raw_payload)s::jsonb,
                    %(is_quarantined)s, %(quarantine_reason)s
                )
                ON CONFLICT (event_id) DO NOTHING
                RETURNING raw_id
                """,
                {**record, "raw_payload": json.dumps(record["raw_payload"])},
            )
            inserted = cur.fetchone() is not None
            conn.commit()
            return inserted

    def insert_sicc_silver(self, record: dict[str, Any]) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO silver.fact_sicc_va_events (
                    event_id, site_code, site_name, sensor_id, camera_name, device_name,
                    incident_type, event_category, severity, mode, event_time,
                    building_id, building_name, level, room_name, equipment_name,
                    brick_building_uri, brick_room_uri, brick_equipment_uri, brick_equipment_class,
                    brick_point_uri, brick_point_class, subsystem
                ) VALUES (
                    %(event_id)s, %(site_code)s, %(site_name)s, %(sensor_id)s, %(camera_name)s, %(device_name)s,
                    %(incident_type)s, %(event_category)s, %(severity)s, %(mode)s, %(event_time)s,
                    %(building_id)s, %(building_name)s, %(level)s, %(room_name)s, %(equipment_name)s,
                    %(brick_building_uri)s, %(brick_room_uri)s, %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(brick_point_uri)s, %(brick_point_class)s, %(subsystem)s
                )
                ON CONFLICT (event_id) DO NOTHING
                """,
                record,
            )
            conn.commit()

    def refresh_sicc_and_correlations(
        self,
        *,
        lake: Any | None = None,
        bucket_publish: str = "lake-publish",
        window_seconds: int = 900,
    ) -> dict[str, Any]:
        from etl.sicc_to_smart_building import sync_sicc_and_correlations_postgres

        return sync_sicc_and_correlations_postgres(
            database_url=self.database_url,
            lake=lake,
            bucket_publish=bucket_publish,
            window_seconds=window_seconds,
        )

    def query_sicc_gold_rollups(
        self,
        *,
        site_code: str | None = None,
        granularity: str = "HOURLY",
    ) -> list[dict[str, Any]]:
        clauses = ["granularity = %s"]
        params: list[Any] = [granularity]
        if site_code:
            clauses.append("site_code = %s")
            params.append(site_code)
        sql = f"""
            SELECT *
            FROM smart_building.gold_sicc_va_rollups
            WHERE {' AND '.join(clauses)}
            ORDER BY time_bucket DESC, sensor_id ASC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def query_cross_vertical_correlations(
        self,
        *,
        confidence: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if confidence:
            clauses.append("confidence = %s")
            params.append(confidence.upper())
        params.append(limit)
        sql = f"""
            SELECT *
            FROM smart_building.gold_cross_vertical_correlations
            WHERE {' AND '.join(clauses)}
            ORDER BY root_cause_time DESC, hop_distance ASC
            LIMIT %s
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def refresh_gold_rollups_for_sensor(self, school_id: str, sensor_id: str) -> int:
        """Recompute HOURLY/DAILY rollups from silver.fact_power_events and upsert smart_building Gold."""
        from etl.silver_to_gold import compute_gold_rollups_from_records, upsert_gold_to_postgres

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM silver.fact_power_events
                WHERE school_id = %s AND sensor_id = %s
                ORDER BY event_time ASC, event_id ASC
                """,
                (school_id, sensor_id),
            )
            events = list(cur.fetchall())
        if not events:
            return 0
        computed = compute_gold_rollups_from_records(events)
        return upsert_gold_to_postgres(self.database_url, computed)

    def apply_schema(self, schema_sql_path: Path) -> None:
        """Apply idempotent DDL (ontology, kg, raw, silver, smart_building) on startup."""
        sql_text = schema_sql_path.read_text(encoding="utf-8")
        with self._connect() as conn:
            conn.execute(sql_text)
            conn.commit()

    def traverse_kg(
        self,
        asset_uri: str,
        *,
        direction: str = "downstream",
        relation_type: str = "FEEDS",
        max_hops: int = 6,
    ) -> list[dict[str, Any]]:
        if direction == "downstream":
            base_join = "e.source_id = %s"
            step_col = "e.target_id"
            rec_join = "e.source_id = t.node_id"
        else:
            base_join = "e.target_id = %s"
            step_col = "e.source_id"
            rec_join = "e.target_id = t.node_id"

        sql = f"""
            WITH RECURSIVE traversal AS (
                SELECT
                    {step_col} AS node_id,
                    1 AS hop,
                    ARRAY[%s::text, {step_col}] AS path
                FROM kg.edges e
                WHERE {base_join}
                  AND e.relation_type = %s
                UNION ALL
                SELECT
                    {step_col} AS node_id,
                    t.hop + 1 AS hop,
                    t.path || {step_col}
                FROM kg.edges e
                JOIN traversal t ON {rec_join}
                WHERE e.relation_type = %s
                  AND t.hop < %s
                  AND NOT ({step_col} = ANY(t.path))
            )
            SELECT DISTINCT ON (t.node_id)
                n.node_id,
                n.entity_category,
                n.entity_type,
                n.label,
                t.hop,
                t.path,
                n.properties
            FROM traversal t
            JOIN kg.nodes n ON n.node_id = t.node_id
            ORDER BY t.node_id, t.hop ASC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (asset_uri, asset_uri, relation_type, relation_type, max_hops))
            return list(cur.fetchall())

    def insert_hikvision_raw(self, record: dict[str, Any]) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO raw.hikvision_events (
                    event_id, method, ability, src_index, src_type, src_name,
                    event_type, is_history, is_simulated, send_time, happen_time,
                    s3_object_key, raw_payload, is_quarantined, quarantine_reason
                ) VALUES (
                    %(event_id)s, %(method)s, %(ability)s, %(src_index)s, %(src_type)s, %(src_name)s,
                    %(event_type)s, %(is_history)s, %(is_simulated)s, %(send_time)s, %(happen_time)s,
                    %(s3_object_key)s, %(raw_payload)s::jsonb, %(is_quarantined)s, %(quarantine_reason)s
                )
                ON CONFLICT (event_id) DO NOTHING
                RETURNING raw_id
                """,
                {**record, "raw_payload": json.dumps(record["raw_payload"])},
            )
            inserted = cur.fetchone() is not None
            conn.commit()
            return inserted

    def insert_hikvision_silver(self, record: dict[str, Any]) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO silver.fact_hikvision_events (
                    event_id, school_id, door_id, door_name, reader_index, reader_name,
                    event_type, event_name, event_category, severity, door_state,
                    person_id, person_code, person_type, card_no_masked, check_in_out_type,
                    pic_uri, is_history, is_simulated, happen_time,
                    building_id, building_name, level, room_name,
                    brick_building_uri, brick_room_uri, brick_equipment_uri, brick_equipment_class,
                    brick_point_uri, brick_point_class, subsystem
                ) VALUES (
                    %(event_id)s, %(school_id)s, %(door_id)s, %(door_name)s, %(reader_index)s, %(reader_name)s,
                    %(event_type)s, %(event_name)s, %(event_category)s, %(severity)s, %(door_state)s,
                    %(person_id)s, %(person_code)s, %(person_type)s, %(card_no_masked)s, %(check_in_out_type)s,
                    %(pic_uri)s, %(is_history)s, %(is_simulated)s, %(happen_time)s,
                    %(building_id)s, %(building_name)s, %(level)s, %(room_name)s,
                    %(brick_building_uri)s, %(brick_room_uri)s, %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(brick_point_uri)s, %(brick_point_class)s, %(subsystem)s
                )
                ON CONFLICT (event_id) DO NOTHING
                """,
                record,
            )
            conn.commit()

    def upsert_door_latest_status(self, record: dict[str, Any]) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO silver.door_latest_status (
                    door_id, school_id, door_name, last_event_id, last_event_type, last_event_name,
                    event_category, door_state, severity, last_person_code, last_reader_name,
                    is_simulated, last_event_time,
                    building_id, building_name, level, room_name,
                    brick_building_uri, brick_room_uri, brick_equipment_uri, brick_equipment_class
                ) VALUES (
                    %(door_id)s, %(school_id)s, %(door_name)s, %(last_event_id)s, %(last_event_type)s, %(last_event_name)s,
                    %(event_category)s, %(door_state)s, %(severity)s, %(last_person_code)s, %(last_reader_name)s,
                    %(is_simulated)s, %(last_event_time)s,
                    %(building_id)s, %(building_name)s, %(level)s, %(room_name)s,
                    %(brick_building_uri)s, %(brick_room_uri)s, %(brick_equipment_uri)s, %(brick_equipment_class)s
                )
                ON CONFLICT (door_id) DO UPDATE SET
                    door_name = EXCLUDED.door_name,
                    last_event_id = EXCLUDED.last_event_id,
                    last_event_type = EXCLUDED.last_event_type,
                    last_event_name = EXCLUDED.last_event_name,
                    event_category = EXCLUDED.event_category,
                    door_state = EXCLUDED.door_state,
                    severity = EXCLUDED.severity,
                    last_person_code = EXCLUDED.last_person_code,
                    last_reader_name = EXCLUDED.last_reader_name,
                    is_simulated = EXCLUDED.is_simulated,
                    last_event_time = EXCLUDED.last_event_time,
                    updated_at = NOW()
                WHERE EXCLUDED.last_event_time >= silver.door_latest_status.last_event_time
                """,
                record,
            )
            conn.commit()

    def list_door_latest_statuses(self, school_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            if school_id:
                cur.execute(
                    "SELECT * FROM silver.door_latest_status WHERE school_id = %s ORDER BY door_id",
                    (school_id,),
                )
            else:
                cur.execute("SELECT * FROM silver.door_latest_status ORDER BY school_id, door_id")
            return list(cur.fetchall())

    def query_hikvision_events(
        self,
        *,
        school_id: str | None = None,
        door_id: str | None = None,
        event_category: str | None = None,
        simulated: bool | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if school_id:
            clauses.append("school_id = %s")
            params.append(school_id)
        if door_id:
            clauses.append("door_id = %s")
            params.append(door_id)
        if event_category:
            clauses.append("event_category = %s")
            params.append(event_category.upper())
        if simulated is not None:
            clauses.append("is_simulated = %s")
            params.append(simulated)
        params.append(limit)
        sql = f"""
            SELECT *
            FROM silver.fact_hikvision_events
            WHERE {' AND '.join(clauses)}
            ORDER BY happen_time DESC, event_id DESC
            LIMIT %s
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def get_hikvision_event(self, event_id: str) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM silver.fact_hikvision_events WHERE event_id = %s LIMIT 1", (event_id,))
            return cur.fetchone()

    def refresh_hikvision_gold_rollups(self, school_id: str, door_id: str) -> int:
        sql = """
            WITH src AS (
                SELECT *
                FROM silver.fact_hikvision_events
                WHERE school_id = %s AND door_id = %s
            ),
            agg AS (
                SELECT
                    school_id,
                    door_id,
                    MAX(door_name) AS door_name,
                    MAX(brick_equipment_uri) AS brick_equipment_uri,
                    date_trunc('hour', happen_time AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS time_bucket,
                    'HOURLY'::varchar(16) AS granularity,
                    is_simulated,
                    COUNT(*)::int AS total_events,
                    COUNT(*) FILTER (WHERE event_category = 'ACCESS_GRANTED')::int AS granted_count,
                    COUNT(*) FILTER (WHERE event_category = 'ACCESS_DENIED')::int AS denied_count,
                    COUNT(*) FILTER (WHERE door_state = 'FORCED_OPEN')::int AS forced_open_count,
                    COUNT(*) FILTER (WHERE door_state = 'TAILGATING')::int AS tailgating_count,
                    COUNT(*) FILTER (WHERE event_category = 'DOOR_ALARM')::int AS door_alarm_count,
                    (ARRAY_AGG(door_state ORDER BY happen_time DESC))[1] AS latest_door_state,
                    (ARRAY_AGG(event_type ORDER BY happen_time DESC))[1] AS latest_event_type,
                    (ARRAY_AGG(severity ORDER BY happen_time DESC))[1] AS latest_severity
                FROM src
                GROUP BY school_id, door_id, date_trunc('hour', happen_time AT TIME ZONE 'UTC'), is_simulated
                UNION ALL
                SELECT
                    school_id,
                    door_id,
                    MAX(door_name) AS door_name,
                    MAX(brick_equipment_uri) AS brick_equipment_uri,
                    date_trunc('day', happen_time AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS time_bucket,
                    'DAILY'::varchar(16) AS granularity,
                    is_simulated,
                    COUNT(*)::int AS total_events,
                    COUNT(*) FILTER (WHERE event_category = 'ACCESS_GRANTED')::int AS granted_count,
                    COUNT(*) FILTER (WHERE event_category = 'ACCESS_DENIED')::int AS denied_count,
                    COUNT(*) FILTER (WHERE door_state = 'FORCED_OPEN')::int AS forced_open_count,
                    COUNT(*) FILTER (WHERE door_state = 'TAILGATING')::int AS tailgating_count,
                    COUNT(*) FILTER (WHERE event_category = 'DOOR_ALARM')::int AS door_alarm_count,
                    (ARRAY_AGG(door_state ORDER BY happen_time DESC))[1] AS latest_door_state,
                    (ARRAY_AGG(event_type ORDER BY happen_time DESC))[1] AS latest_event_type,
                    (ARRAY_AGG(severity ORDER BY happen_time DESC))[1] AS latest_severity
                FROM src
                GROUP BY school_id, door_id, date_trunc('day', happen_time AT TIME ZONE 'UTC'), is_simulated
            )
            INSERT INTO smart_building.gold_hikvision_access_rollups (
                school_id, door_id, door_name, brick_equipment_uri,
                time_bucket, granularity, is_simulated,
                total_events, granted_count, denied_count, forced_open_count,
                tailgating_count, door_alarm_count,
                latest_door_state, latest_event_type, latest_severity, computed_at
            )
            SELECT
                school_id, door_id, door_name, brick_equipment_uri,
                time_bucket, granularity, is_simulated,
                total_events, granted_count, denied_count, forced_open_count,
                tailgating_count, door_alarm_count,
                latest_door_state, latest_event_type, latest_severity, NOW()
            FROM agg
            ON CONFLICT (school_id, door_id, time_bucket, granularity, is_simulated) DO UPDATE SET
                door_name = EXCLUDED.door_name,
                brick_equipment_uri = EXCLUDED.brick_equipment_uri,
                total_events = EXCLUDED.total_events,
                granted_count = EXCLUDED.granted_count,
                denied_count = EXCLUDED.denied_count,
                forced_open_count = EXCLUDED.forced_open_count,
                tailgating_count = EXCLUDED.tailgating_count,
                door_alarm_count = EXCLUDED.door_alarm_count,
                latest_door_state = EXCLUDED.latest_door_state,
                latest_event_type = EXCLUDED.latest_event_type,
                latest_severity = EXCLUDED.latest_severity,
                computed_at = NOW()
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, (school_id, door_id))
            affected = cur.rowcount or 0
            conn.commit()
            return affected

    def query_hikvision_gold_rollups(
        self,
        *,
        school_id: str | None = None,
        granularity: str = "HOURLY",
        include_simulated: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = ["granularity = %s"]
        params: list[Any] = [granularity]
        if school_id:
            clauses.append("school_id = %s")
            params.append(school_id)
        if not include_simulated:
            clauses.append("is_simulated = FALSE")
        sql = f"""
            SELECT *
            FROM smart_building.gold_hikvision_access_rollups
            WHERE {' AND '.join(clauses)}
            ORDER BY time_bucket DESC, door_id ASC
        """
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
