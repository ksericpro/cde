"""Phase 4: Proscalar Access Control & Fire -> Brick Enrichment + Cross-Vertical Correlation.

Zero changes to existing Proscalar Kong WAF -> n8n -> iMOPS -> mart_security.* pipeline!
Supports:
  1. Native Proscalar webhook normalization (`event.publish` & `alarm.publish`) enriched
     against `ontology.brick_entity_mapping` (Brick v1.4 URIs & classes).
  2. Hourly/Daily Gold rollups into `smart_building.gold_proscalar_telemetry_rollups`
     and MinIO `s3://lake-publish/building_datamart/subsystem=proscalar/`.
  3. Cross-vertical root-cause fault correlation traversing `kg.edges` (`FEEDS*`) to link
     Building Power outages (`POWER_LOSS` on `DB-2A`) with downstream Security Proscalar
     symptoms (`1000` AC Power Fail, `4001` Reader Tamper/Offline, `12008` Fire Group).
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any

import polars as pl

PROSCALAR_CODE_META: dict[str, tuple[str, str, str]] = {
    # code -> (event_category, severity, state)
    "1000": ("power", "critical", "ACTIVE"),
    "4001": ("tamper", "high", "ACTIVE"),
    "4000": ("tamper", "info", "IDLE"),
    "5000": ("access", "info", "OPEN"),
    "5001": ("access", "medium", "ACTIVE"),
    "5002": ("access", "high", "ACTIVE"),
    "5003": ("access", "info", "IDLE"),
    "5014": ("safety", "critical", "ACTIVE"),
    "5018": ("access", "info", "UNLOCKED"),
    "12000": ("fire", "critical", "TRIGGERED"),
    "12008": ("fire", "critical", "TRIGGERED"),
}


def _parse_utc(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc) if val.tzinfo else val.replace(tzinfo=timezone.utc)
    s = str(val).replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _floor_bucket(dt: datetime, granularity: str) -> datetime:
    utc = dt.astimezone(timezone.utc)
    if granularity == "HOURLY":
        return utc.replace(minute=0, second=0, microsecond=0)
    if granularity == "DAILY":
        return utc.replace(hour=0, minute=0, second=0, microsecond=0)
    raise ValueError(f"Unsupported granularity: {granularity}")


def normalize_proscalar_webhook(
    payload: dict[str, Any],
    mappings: list[dict[str, Any]],
) -> dict[str, Any]:
    """Normalize a native Proscalar webhook (`event.publish` or `alarm.publish`) & resolve Brick context."""
    webhook_type = str(payload.get("type") or "event.publish")
    data = payload.get("data") or {}

    event_code = str(data.get("eventCode") or data.get("groupEventCode") or "UNKNOWN").strip()
    event_id = str(
        data.get("id")
        or data.get("alarmGroupId")
        or hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    )
    event_source_name = str(data.get("eventSourceName") or "").strip()
    event_point_name = str(data.get("eventPointName") or data.get("name") or "").strip()
    message = str(data.get("message") or data.get("msg") or f"Proscalar event {event_code}")
    raw_time = data.get("eventTimestamp") or payload.get("timestamp") or _iso_utc(datetime.now(timezone.utc))
    event_time = _parse_utc(raw_time)

    category, severity, state = PROSCALAR_CODE_META.get(event_code, ("access", "medium", "ACTIVE"))

    # Resolve Brick mapping by exact sensor_id (eventPointName / alarm group name), or fallback by equipment label
    proscalar_mappings = [m for m in mappings if str(m.get("subsystem", "")).startswith("proscalar")]
    matched: dict[str, Any] | None = None

    for candidate in (event_point_name, event_source_name):
        if not candidate:
            continue
        for m in proscalar_mappings:
            if str(m["sensor_id"]).lower() == candidate.lower():
                matched = m
                break
        if matched:
            break

    if matched is None and event_source_name:
        for m in proscalar_mappings:
            if str(m.get("panel_name", "")).lower() == event_source_name.lower():
                matched = m
                break

    if matched is None:
        return {
            "event_id": event_id,
            "webhook_type": webhook_type,
            "event_code": event_code,
            "event_source_name": event_source_name,
            "event_point_name": event_point_name,
            "event_time": event_time,
            "event_category": category,
            "severity": severity,
            "state": state,
            "message": message,
            "is_quarantined": True,
            "quarantine_reason": f"Unmapped Proscalar point '{event_point_name or event_source_name}' in ontology.brick_entity_mapping",
            "mapping": None,
        }

    # Select exact point URI (status vs alarm) when a Proscalar door has both disjoint points
    if event_code in {"5000", "5003", "5018"} and matched.get("status_point_uri"):
        point_uri = matched["status_point_uri"]
        point_class = "brick:Status"
    elif matched.get("alarm_point_uri"):
        point_uri = matched["alarm_point_uri"]
        point_class = matched.get("primary_point_class") or "brick:Alarm"
    else:
        point_uri = matched.get("primary_point_uri") or matched["brick_equipment_uri"]
        point_class = matched.get("primary_point_class") or "brick:Alarm"

    return {
        "event_id": event_id,
        "webhook_type": webhook_type,
        "school_id": str(matched["school_id"]),
        "sensor_id": str(matched["sensor_id"]),
        "event_source_name": event_source_name or str(matched["panel_name"]),
        "event_point_name": event_point_name or str(matched["sensor_id"]),
        "event_code": event_code,
        "event_category": category,
        "severity": severity,
        "state": state,
        "message": message,
        "event_time": event_time,
        "building_id": str(matched["building_id"]),
        "building_name": str(matched["building_name"]),
        "level": str(matched["level"]),
        "room_name": str(matched["room_name"]),
        "equipment_name": str(matched["panel_name"]),
        "brick_building_uri": str(matched["brick_building_uri"]),
        "brick_room_uri": str(matched["brick_room_uri"]),
        "brick_equipment_uri": str(matched["brick_equipment_uri"]),
        "brick_equipment_class": str(matched["brick_equipment_class"]),
        "brick_point_uri": str(point_uri),
        "brick_point_class": str(point_class),
        "subsystem": str(matched.get("subsystem") or "proscalar_access"),
        "is_quarantined": False,
        "quarantine_reason": None,
        "mapping": matched,
    }


def compute_proscalar_gold_rollups(
    events: list[dict[str, Any]],
    granularities: tuple[str, ...] = ("HOURLY", "DAILY"),
) -> list[dict[str, Any]]:
    """Aggregate Brick-enriched Proscalar events into HOURLY and DAILY Gold rollups."""
    if not events:
        return []

    gold_rows: list[dict[str, Any]] = []
    for gran in granularities:
        grouped: dict[tuple[str, str, str, datetime], list[dict[str, Any]]] = defaultdict(list)
        for ev in events:
            if not ev.get("brick_point_uri"):
                continue
            bucket = _floor_bucket(_parse_utc(ev["event_time"]), gran)
            grouped[(str(ev["school_id"]), str(ev["brick_point_uri"]), str(ev["sensor_id"]), bucket)].append(ev)

        for (school_id, point_uri, sensor_id, bucket_dt), rows in sorted(grouped.items()):
            rows.sort(key=lambda r: (_parse_utc(r["event_time"]), str(r["event_id"])))
            latest = rows[-1]
            gold_rows.append(
                {
                    "school_id": school_id,
                    "building_name": str(latest["building_name"]),
                    "brick_building_uri": str(latest["brick_building_uri"]),
                    "level": str(latest["level"]),
                    "room_name": str(latest["room_name"]),
                    "brick_room_uri": str(latest["brick_room_uri"]),
                    "equipment_name": str(latest["equipment_name"]),
                    "brick_equipment_uri": str(latest["brick_equipment_uri"]),
                    "brick_equipment_class": str(latest["brick_equipment_class"]),
                    "brick_point_uri": point_uri,
                    "brick_point_class": str(latest["brick_point_class"]),
                    "subsystem": str(latest["subsystem"]),
                    "sensor_id": sensor_id,
                    "time_bucket": _iso_utc(bucket_dt),
                    "granularity": gran,
                    "total_events": len(rows),
                    "active_alarm_count": sum(1 for r in rows if r["state"] in ("ACTIVE", "TRIGGERED")),
                    "door_forced_count": sum(1 for r in rows if str(r["event_code"]) in ("5001", "5002")),
                    "tamper_count": sum(1 for r in rows if str(r["event_code"]) == "4001"),
                    "fire_alarm_count": sum(1 for r in rows if str(r["event_code"]) in ("12000", "12008")),
                    "power_fail_count": sum(1 for r in rows if str(r["event_code"]) == "1000"),
                    "emergency_release_count": sum(1 for r in rows if str(r["event_code"]) == "5014"),
                    "latest_event_code": str(latest["event_code"]),
                    "latest_state": str(latest["state"]),
                    "latest_severity": str(latest["severity"]),
                }
            )

    gold_rows.sort(key=lambda r: (r["granularity"], r["time_bucket"], r["school_id"], r["sensor_id"]))
    return gold_rows


def _downstream_feeds_map(
    start_uri: str,
    kg_edges: list[dict[str, Any]],
    max_hops: int = 6,
) -> dict[str, tuple[int, list[str]]]:
    """BFS downstream along FEEDS edges returning {asset_uri: (hop, path_uris)}."""
    visited: dict[str, tuple[int, list[str]]] = {}
    queue: deque[tuple[str, int, list[str]]] = deque([(start_uri, 0, [start_uri])])

    while queue:
        cur, hop, path = queue.popleft()
        if hop >= max_hops:
            continue
        for edge in kg_edges:
            if edge.get("relation_type") != "FEEDS" or edge.get("source_id") != cur:
                continue
            nxt = str(edge["target_id"])
            if nxt in visited or nxt == start_uri:
                continue
            next_path = [*path, nxt]
            visited[nxt] = (hop + 1, next_path)
            queue.append((nxt, hop + 1, next_path))
    return visited


def correlate_cross_vertical_faults(
    *,
    power_events: list[dict[str, Any]],
    proscalar_events: list[dict[str, Any]],
    kg_edges: list[dict[str, Any]],
    kg_nodes: dict[str, dict[str, Any]],
    window_seconds: int = 900,
) -> list[dict[str, Any]]:
    """Correlate Building POWER_LOSS root causes with downstream Proscalar Security/Fire symptoms via KG FEEDS*."""
    correlations: list[dict[str, Any]] = []

    power_losses = [
        p
        for p in power_events
        if str(p.get("alert_type")) == "POWER_LOSS"
        and not bool(p.get("is_simulated", False))
        and p.get("brick_equipment_uri")
    ]
    active_symptoms = [
        s
        for s in proscalar_events
        if s.get("brick_equipment_uri") and str(s.get("state", "ACTIVE")) in ("ACTIVE", "TRIGGERED")
    ]

    for pe in power_losses:
        root_uri = str(pe["brick_equipment_uri"])
        root_time = _parse_utc(pe["event_time"])
        root_label = str(
            (kg_nodes.get(root_uri) or {}).get("label") or pe.get("panel_name") or root_uri
        )
        downstream = _downstream_feeds_map(root_uri, kg_edges)
        if not downstream:
            continue

        for se in active_symptoms:
            sym_uri = str(se["brick_equipment_uri"])
            if sym_uri not in downstream:
                continue
            sym_time = _parse_utc(se["event_time"])
            delta_sec = int(round((sym_time - root_time).total_seconds()))
            if abs(delta_sec) > window_seconds:
                continue

            hop, uri_path = downstream[sym_uri]
            label_path = [str((kg_nodes.get(u) or {}).get("label") or u) for u in uri_path]
            sym_label = str((kg_nodes.get(sym_uri) or {}).get("label") or se.get("equipment_name") or sym_uri)
            code = str(se["event_code"])

            # High confidence for direct AC power loss (1000) or reader tamper/offline (4001) within 5 mins
            if code in ("1000", "4001") and abs(delta_sec) <= 300:
                confidence = "HIGH"
            elif abs(delta_sec) <= 600:
                confidence = "MEDIUM"
            else:
                confidence = "LOW"

            corr_id = hashlib.sha256(f"{pe['event_id']}|{se['event_id']}".encode("utf-8")).hexdigest()[:24]
            explanation = (
                f"Upstream Building POWER_LOSS on {root_label} ({pe['event_id']}) "
                f"correlates with downstream Proscalar code {code} ({se.get('message', '')}) "
                f"on {sym_label} via KG path [{' -> '.join(label_path)}] "
                f"({hop} hop(s), delta {delta_sec:+d}s)."
            )
            correlations.append(
                {
                    "correlation_id": f"corr_{corr_id}",
                    "root_cause_event_id": str(pe["event_id"]),
                    "root_cause_vertical": "building_power",
                    "root_cause_asset_uri": root_uri,
                    "root_cause_asset_label": root_label,
                    "root_cause_alert_type": str(pe["alert_type"]),
                    "root_cause_time": _iso_utc(root_time),
                    "symptom_event_id": str(se["event_id"]),
                    "symptom_vertical": str(se.get("subsystem") or "proscalar_access"),
                    "symptom_asset_uri": sym_uri,
                    "symptom_asset_label": sym_label,
                    "symptom_event_code": code,
                    "symptom_message": str(se.get("message") or ""),
                    "symptom_time": _iso_utc(sym_time),
                    "hop_distance": hop,
                    "kg_path": label_path,
                    "time_delta_seconds": delta_sec,
                    "confidence": confidence,
                    "explanation": explanation,
                }
            )

    correlations.sort(key=lambda c: (c["root_cause_time"], c["hop_distance"], c["symptom_event_id"]), reverse=True)
    return correlations


def upsert_proscalar_gold_to_postgres(database_url: str, gold_rows: list[dict[str, Any]]) -> int:
    import psycopg

    if not gold_rows:
        return 0
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        for row in gold_rows:
            cur.execute(
                """
                INSERT INTO smart_building.gold_proscalar_telemetry_rollups (
                    school_id, building_name, brick_building_uri, level, room_name, brick_room_uri,
                    equipment_name, brick_equipment_uri, brick_equipment_class,
                    brick_point_uri, brick_point_class, subsystem, sensor_id,
                    time_bucket, granularity,
                    total_events, active_alarm_count, door_forced_count, tamper_count,
                    fire_alarm_count, power_fail_count, emergency_release_count,
                    latest_event_code, latest_state, latest_severity
                ) VALUES (
                    %(school_id)s, %(building_name)s, %(brick_building_uri)s, %(level)s, %(room_name)s, %(brick_room_uri)s,
                    %(equipment_name)s, %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(brick_point_uri)s, %(brick_point_class)s, %(subsystem)s, %(sensor_id)s,
                    %(time_bucket)s, %(granularity)s,
                    %(total_events)s, %(active_alarm_count)s, %(door_forced_count)s, %(tamper_count)s,
                    %(fire_alarm_count)s, %(power_fail_count)s, %(emergency_release_count)s,
                    %(latest_event_code)s, %(latest_state)s, %(latest_severity)s
                )
                ON CONFLICT (school_id, brick_point_uri, sensor_id, time_bucket, granularity)
                DO UPDATE SET
                    total_events = EXCLUDED.total_events,
                    active_alarm_count = EXCLUDED.active_alarm_count,
                    door_forced_count = EXCLUDED.door_forced_count,
                    tamper_count = EXCLUDED.tamper_count,
                    fire_alarm_count = EXCLUDED.fire_alarm_count,
                    power_fail_count = EXCLUDED.power_fail_count,
                    emergency_release_count = EXCLUDED.emergency_release_count,
                    latest_event_code = EXCLUDED.latest_event_code,
                    latest_state = EXCLUDED.latest_state,
                    latest_severity = EXCLUDED.latest_severity,
                    computed_at = NOW()
                """,
                row,
            )
        conn.commit()
    return len(gold_rows)


def upsert_correlations_to_postgres(database_url: str, correlations: list[dict[str, Any]]) -> int:
    import psycopg

    if not correlations:
        return 0
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        for c in correlations:
            cur.execute(
                """
                INSERT INTO smart_building.gold_cross_vertical_correlations (
                    correlation_id, root_cause_event_id, root_cause_vertical,
                    root_cause_asset_uri, root_cause_asset_label, root_cause_alert_type, root_cause_time,
                    symptom_event_id, symptom_vertical,
                    symptom_asset_uri, symptom_asset_label, symptom_event_code, symptom_message, symptom_time,
                    hop_distance, kg_path, time_delta_seconds, confidence, explanation
                ) VALUES (
                    %(correlation_id)s, %(root_cause_event_id)s, %(root_cause_vertical)s,
                    %(root_cause_asset_uri)s, %(root_cause_asset_label)s, %(root_cause_alert_type)s, %(root_cause_time)s,
                    %(symptom_event_id)s, %(symptom_vertical)s,
                    %(symptom_asset_uri)s, %(symptom_asset_label)s, %(symptom_event_code)s, %(symptom_message)s, %(symptom_time)s,
                    %(hop_distance)s, %(kg_path)s::jsonb, %(time_delta_seconds)s, %(confidence)s, %(explanation)s
                )
                ON CONFLICT (correlation_id) DO UPDATE SET
                    hop_distance = EXCLUDED.hop_distance,
                    kg_path = EXCLUDED.kg_path,
                    time_delta_seconds = EXCLUDED.time_delta_seconds,
                    confidence = EXCLUDED.confidence,
                    explanation = EXCLUDED.explanation,
                    computed_at = NOW()
                """,
                {**c, "kg_path": json.dumps(c["kg_path"])},
            )
        conn.commit()
    return len(correlations)


def sync_proscalar_and_correlations_postgres(
    *,
    database_url: str,
    lake: Any | None = None,
    bucket_publish: str = "lake-publish",
    window_seconds: int = 900,
) -> dict[str, Any]:
    """Compute Proscalar Gold rollups + cross-vertical correlations from live PostgreSQL tables."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(database_url, row_factory=dict_row) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM silver.fact_proscalar_events ORDER BY event_time ASC")
        proscalar_events = list(cur.fetchall())

        cur.execute("SELECT * FROM silver.fact_power_events WHERE is_simulated = FALSE ORDER BY event_time ASC")
        power_events = list(cur.fetchall())

        cur.execute("SELECT * FROM kg.nodes")
        kg_nodes = {r["node_id"]: r for r in cur.fetchall()}

        cur.execute("SELECT * FROM kg.edges")
        kg_edges = list(cur.fetchall())

    gold_rows = compute_proscalar_gold_rollups(proscalar_events)
    upserted_gold = upsert_proscalar_gold_to_postgres(database_url, gold_rows)

    correlations = correlate_cross_vertical_faults(
        power_events=power_events,
        proscalar_events=proscalar_events,
        kg_edges=kg_edges,
        kg_nodes=kg_nodes,
        window_seconds=window_seconds,
    )
    upserted_corr = upsert_correlations_to_postgres(database_url, correlations)

    parquet_uris: list[str] = []
    if lake is not None and gold_rows:
        df = pl.DataFrame(gold_rows)
        for (gran, school_id), part_df in df.group_by(["granularity", "school_id"], maintain_order=True):
            uri = lake.write_parquet(
                part_df,
                bucket_publish,
                f"building_datamart/subsystem=proscalar/granularity={gran}/school_id={school_id}/rollups.parquet",
            )
            parquet_uris.append(uri)

    return {
        "proscalar_events_read": len(proscalar_events),
        "gold_rollups_written": upserted_gold,
        "correlations_detected": upserted_corr,
        "parquet_files": parquet_uris,
    }
