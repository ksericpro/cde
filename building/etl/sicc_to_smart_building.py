"""Phase 5: SICC (SOV @ 38ALT) Video Analytics -> Brick Enrichment + Cross-Vertical Correlation.

Zero changes to existing SICC Kong VA (/va/sov-38alt-*) -> iMOPS -> Vizzio Digital Twin!
Supports:
  1. Native SICC VA JSON payload normalization (`site`, `deviceName`, `incidentType`,
     `timestamp` [Unix epoch or ISO-8601], `metadata.webhook`, `metadata.associatedCamera`)
     enriched against `ontology.brick_entity_mapping` (Brick v1.4 URIs & classes).
  2. Hourly/Daily Gold rollups into `smart_building.gold_sicc_va_rollups`
     and MinIO `s3://lake-publish/building_datamart/subsystem=sicc_va/`.
  3. Cross-vertical & multi-analytic correlation via KG (`LOCATED_IN` shared zone &
     `FEEDS*` power-to-NVR-to-camera topology):
       - Same-zone escalation: e.g. `SMOKING` -> `FIRE` or `INTRUSION` + `FIRE`/`SMOKING`
         in `Main_Gate_Entrance` or `Side_Fencing_Zone`.
       - Power-to-CCTV topology: `SOV-DB-L1` `POWER_LOSS` -> `SOV-NVR-01` -> `CAM-*`.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import polars as pl

from etl.proscalar_to_smart_building import (
    _downstream_feeds_map,
    upsert_correlations_to_postgres,
)

SICC_INCIDENT_META: dict[str, tuple[str, str]] = {
    # incidentType -> (event_category, severity)
    "FIRE": ("safety", "critical"),
    "SMOKING": ("safety", "high"),
    "INTRUSION": ("perimeter", "critical"),
    "CROWDING": ("occupancy", "medium"),
    "LOITERING": ("security", "medium"),
    "ILLEGAL_PARKING": ("traffic", "low"),
    "CAMERA_OFFLINE": ("availability", "high"),
    "VIDEO_LOSS": ("availability", "high"),
}


def _parse_sicc_utc(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc) if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(float(val), tz=timezone.utc)
    s = str(val).strip()
    if s.isdigit():
        return datetime.fromtimestamp(float(s), tz=timezone.utc)
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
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


def normalize_sicc_va_event(
    payload: dict[str, Any],
    mappings: list[dict[str, Any]],
) -> dict[str, Any]:
    """Normalize a native SICC VA incident payload & resolve Brick Spatial/Camera/Point context."""
    metadata = payload.get("metadata") or {}
    site_name = str(payload.get("site") or "SOV @ 38ALT").strip()
    device_name = str(payload.get("deviceName") or "").strip()
    incident_type = str(payload.get("incidentType") or "UNKNOWN").strip().upper()
    mode = str(payload.get("mode") or "incident").strip()
    webhook_id = str(metadata.get("webhook") or payload.get("webhook") or "").strip()
    camera_name = str(metadata.get("associatedCamera") or payload.get("associatedCamera") or "").strip()

    raw_ts = payload.get("timestamp")
    event_time = _parse_sicc_utc(raw_ts) if raw_ts is not None else datetime.now(timezone.utc)

    event_id = str(
        payload.get("event_id")
        or payload.get("id")
        or hashlib.sha256(
            f"{site_name}|{webhook_id or device_name}|{incident_type}|{int(event_time.timestamp())}".encode("utf-8")
        ).hexdigest()[:24]
    )

    category, severity = SICC_INCIDENT_META.get(incident_type, ("security", "medium"))

    sicc_mappings = [m for m in mappings if str(m.get("subsystem", "")).startswith("sicc_va")]
    matched: dict[str, Any] | None = None

    # 1. Exact webhook ID match (primary key for all 21 SOV 38ALT VA routes)
    if webhook_id:
        for m in sicc_mappings:
            if str(m["sensor_id"]).lower() == webhook_id.lower():
                matched = m
                break

    # 2. Fallback: match camera name + incident type prefix (e.g. "fire_" / "loitering_")
    if matched is None and camera_name:
        inc_prefix = f"{incident_type.lower()}_"
        for m in sicc_mappings:
            if (
                str(m.get("panel_name", "")).lower() == camera_name.lower()
                and str(m["sensor_id"]).lower().startswith(inc_prefix)
            ):
                matched = m
                break

    # 3. Fallback: match by camera name alone (e.g. CAMERA_OFFLINE / VIDEO_LOSS on camera)
    if matched is None and camera_name:
        for m in sicc_mappings:
            if str(m.get("panel_name", "")).lower() == camera_name.lower():
                matched = m
                break

    if matched is None:
        return {
            "event_id": event_id,
            "site_name": site_name,
            "incident_type": incident_type,
            "device_name": device_name,
            "camera_name": camera_name,
            "webhook_id": webhook_id,
            "mode": mode,
            "event_time": event_time,
            "event_category": category,
            "severity": severity,
            "is_quarantined": True,
            "quarantine_reason": (
                f"Unmapped SICC VA trigger '{webhook_id or camera_name or device_name}' "
                "in ontology.brick_entity_mapping"
            ),
            "mapping": None,
        }

    point_uri = (
        matched.get("primary_point_uri")
        or matched.get("alarm_point_uri")
        or matched.get("status_point_uri")
        or matched["brick_equipment_uri"]
    )
    point_class = matched.get("primary_point_class") or "brick:Alarm"

    return {
        "event_id": event_id,
        "site_code": str(matched["school_id"]),
        "site_name": site_name,
        "sensor_id": str(matched["sensor_id"]),
        "webhook_id": webhook_id or str(matched["sensor_id"]),
        "camera_name": camera_name or str(matched["panel_name"]),
        "device_name": device_name or f"{matched['panel_name']} VA {incident_type}",
        "incident_type": incident_type,
        "event_category": category,
        "severity": severity,
        "mode": mode,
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
        "subsystem": str(matched.get("subsystem") or "sicc_va_security"),
        "is_quarantined": False,
        "quarantine_reason": None,
        "mapping": matched,
    }


def compute_sicc_gold_rollups(
    events: list[dict[str, Any]],
    granularities: tuple[str, ...] = ("HOURLY", "DAILY"),
) -> list[dict[str, Any]]:
    """Aggregate Brick-enriched SICC VA events into HOURLY and DAILY Gold rollups."""
    if not events:
        return []

    gold_rows: list[dict[str, Any]] = []
    for gran in granularities:
        grouped: dict[tuple[str, str, str, datetime], list[dict[str, Any]]] = defaultdict(list)
        for ev in events:
            if not ev.get("brick_point_uri"):
                continue
            bucket = _floor_bucket(_parse_sicc_utc(ev["event_time"]), gran)
            grouped[(str(ev["site_code"]), str(ev["brick_point_uri"]), str(ev["sensor_id"]), bucket)].append(ev)

        for (site_code, point_uri, sensor_id, bucket_dt), rows in sorted(grouped.items()):
            rows.sort(key=lambda r: (_parse_sicc_utc(r["event_time"]), str(r["event_id"])))
            latest = rows[-1]
            gold_rows.append(
                {
                    "site_code": site_code,
                    "site_name": str(latest.get("site_name") or "SOV @ 38ALT"),
                    "building_name": str(latest["building_name"]),
                    "brick_building_uri": str(latest["brick_building_uri"]),
                    "level": str(latest["level"]),
                    "room_name": str(latest["room_name"]),
                    "brick_room_uri": str(latest["brick_room_uri"]),
                    "camera_name": str(latest.get("camera_name") or latest["equipment_name"]),
                    "brick_equipment_uri": str(latest["brick_equipment_uri"]),
                    "brick_equipment_class": str(latest["brick_equipment_class"]),
                    "brick_point_uri": point_uri,
                    "brick_point_class": str(latest["brick_point_class"]),
                    "subsystem": str(latest["subsystem"]),
                    "sensor_id": sensor_id,
                    "time_bucket": _iso_utc(bucket_dt),
                    "granularity": gran,
                    "total_events": len(rows),
                    "fire_count": sum(1 for r in rows if str(r["incident_type"]) == "FIRE"),
                    "smoking_count": sum(1 for r in rows if str(r["incident_type"]) == "SMOKING"),
                    "intrusion_count": sum(1 for r in rows if str(r["incident_type"]) == "INTRUSION"),
                    "crowding_count": sum(1 for r in rows if str(r["incident_type"]) == "CROWDING"),
                    "loitering_count": sum(1 for r in rows if str(r["incident_type"]) == "LOITERING"),
                    "illegal_parking_count": sum(1 for r in rows if str(r["incident_type"]) == "ILLEGAL_PARKING"),
                    "latest_incident_type": str(latest["incident_type"]),
                    "latest_severity": str(latest["severity"]),
                }
            )

    gold_rows.sort(key=lambda r: (r["granularity"], r["time_bucket"], r["site_code"], r["sensor_id"]))
    return gold_rows


def correlate_sicc_cross_vertical_events(
    *,
    sicc_events: list[dict[str, Any]],
    power_events: list[dict[str, Any]],
    kg_edges: list[dict[str, Any]],
    kg_nodes: dict[str, dict[str, Any]],
    window_seconds: int = 900,
) -> list[dict[str, Any]]:
    """Correlate SICC VA events via KG:
      1. Same-zone multi-analytic safety/perimeter escalations (LOCATED_IN shared room/zone):
         - SMOKING -> FIRE (fire escalation confirmation)
         - INTRUSION <-> FIRE/SMOKING (coordinated perimeter + life-safety incident)
      2. Upstream Power Loss -> Downstream NVR -> Surveillance Camera (FEEDS* topology).
    """
    correlations: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # 1. Same-zone SICC multi-analytic escalations (e.g. Main Gate SMOKING + FIRE or INTRUSION + FIRE)
    by_room: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in sicc_events:
        if ev.get("brick_room_uri"):
            by_room[str(ev["brick_room_uri"])].append(ev)

    escalation_pairs = {
        ("SMOKING", "FIRE"),
        ("INTRUSION", "FIRE"),
        ("INTRUSION", "SMOKING"),
    }

    for room_uri, room_events in by_room.items():
        room_events.sort(key=lambda r: (_parse_sicc_utc(r["event_time"]), str(r["event_id"])))
        room_label = str((kg_nodes.get(room_uri) or {}).get("label") or room_events[0].get("room_name") or room_uri)

        for i, first in enumerate(room_events):
            t1 = _parse_sicc_utc(first["event_time"])
            inc1 = str(first["incident_type"]).upper()
            for second in room_events[i + 1 :]:
                inc2 = str(second["incident_type"]).upper()
                if inc1 == inc2:
                    continue
                if (inc1, inc2) not in escalation_pairs and (inc2, inc1) not in escalation_pairs:
                    continue

                t2 = _parse_sicc_utc(second["event_time"])
                delta_sec = int(round((t2 - t1).total_seconds()))
                if abs(delta_sec) > window_seconds:
                    continue

                # Prefer SMOKING or INTRUSION as trigger -> FIRE as escalated symptom
                if inc2 == "SMOKING" and inc1 == "FIRE":
                    root_ev, sym_ev = second, first
                    delta_sec = -delta_sec
                else:
                    root_ev, sym_ev = first, second

                root_uri = str(root_ev["brick_equipment_uri"])
                sym_uri = str(sym_ev["brick_equipment_uri"])
                root_label = str((kg_nodes.get(root_uri) or {}).get("label") or root_ev["camera_name"])
                sym_label = str((kg_nodes.get(sym_uri) or {}).get("label") or sym_ev["camera_name"])

                corr_hash = hashlib.sha256(
                    f"sicc_zone|{root_ev['event_id']}|{sym_ev['event_id']}".encode("utf-8")
                ).hexdigest()[:24]
                corr_id = f"corr_{corr_hash}"
                if corr_id in seen_ids:
                    continue
                seen_ids.add(corr_id)

                confidence = "HIGH" if abs(delta_sec) <= 300 else "MEDIUM"
                kg_path = [root_label, f"Zone: {room_label}", sym_label] if root_uri != sym_uri else [root_label, f"Zone: {room_label}"]
                explanation = (
                    f"Same-zone SICC VA correlation in {room_label}: "
                    f"{root_ev['incident_type']} on {root_label} ({root_ev['event_id']}) "
                    f"correlates with {sym_ev['incident_type']} on {sym_label} ({sym_ev['event_id']}) "
                    f"via shared Brick location [{room_label}] (delta {delta_sec:+d}s)."
                )
                correlations.append(
                    {
                        "correlation_id": corr_id,
                        "root_cause_event_id": str(root_ev["event_id"]),
                        "root_cause_vertical": str(root_ev.get("subsystem") or "sicc_va_safety"),
                        "root_cause_asset_uri": root_uri,
                        "root_cause_asset_label": root_label,
                        "root_cause_alert_type": str(root_ev["incident_type"]),
                        "root_cause_time": _iso_utc(_parse_sicc_utc(root_ev["event_time"])),
                        "symptom_event_id": str(sym_ev["event_id"]),
                        "symptom_vertical": str(sym_ev.get("subsystem") or "sicc_va_safety"),
                        "symptom_asset_uri": sym_uri,
                        "symptom_asset_label": sym_label,
                        "symptom_event_code": str(sym_ev["incident_type"]),
                        "symptom_message": str(sym_ev.get("device_name") or sym_ev["incident_type"]),
                        "symptom_time": _iso_utc(_parse_sicc_utc(sym_ev["event_time"])),
                        "hop_distance": 1,
                        "kg_path": kg_path,
                        "time_delta_seconds": delta_sec,
                        "confidence": confidence,
                        "explanation": explanation,
                    }
                )

    # 2. Power Loss -> Downstream NVR -> Surveillance Camera (FEEDS*)
    power_losses = [
        p
        for p in power_events
        if str(p.get("alert_type")) == "POWER_LOSS"
        and not bool(p.get("is_simulated", False))
        and p.get("brick_equipment_uri")
    ]
    for pe in power_losses:
        root_uri = str(pe["brick_equipment_uri"])
        root_time = _parse_sicc_utc(pe["event_time"])
        root_label = str((kg_nodes.get(root_uri) or {}).get("label") or pe.get("panel_name") or root_uri)
        downstream = _downstream_feeds_map(root_uri, kg_edges)
        if not downstream:
            continue

        for se in sicc_events:
            sym_uri = str(se.get("brick_equipment_uri") or "")
            if sym_uri not in downstream:
                continue
            sym_time = _parse_sicc_utc(se["event_time"])
            delta_sec = int(round((sym_time - root_time).total_seconds()))
            if abs(delta_sec) > window_seconds:
                continue

            hop, uri_path = downstream[sym_uri]
            label_path = [str((kg_nodes.get(u) or {}).get("label") or u) for u in uri_path]
            sym_label = str((kg_nodes.get(sym_uri) or {}).get("label") or se.get("camera_name") or sym_uri)
            inc_type = str(se["incident_type"])

            corr_hash = hashlib.sha256(
                f"pwr_sicc|{pe['event_id']}|{se['event_id']}".encode("utf-8")
            ).hexdigest()[:24]
            corr_id = f"corr_{corr_hash}"
            if corr_id in seen_ids:
                continue
            seen_ids.add(corr_id)

            confidence = "HIGH" if inc_type in ("CAMERA_OFFLINE", "VIDEO_LOSS") and abs(delta_sec) <= 300 else "MEDIUM"
            explanation = (
                f"Upstream Building POWER_LOSS on {root_label} ({pe['event_id']}) "
                f"correlates with downstream SICC VA {inc_type} on {sym_label} "
                f"via KG path [{' -> '.join(label_path)}] ({hop} hop(s), delta {delta_sec:+d}s)."
            )
            correlations.append(
                {
                    "correlation_id": corr_id,
                    "root_cause_event_id": str(pe["event_id"]),
                    "root_cause_vertical": "building_power",
                    "root_cause_asset_uri": root_uri,
                    "root_cause_asset_label": root_label,
                    "root_cause_alert_type": str(pe["alert_type"]),
                    "root_cause_time": _iso_utc(root_time),
                    "symptom_event_id": str(se["event_id"]),
                    "symptom_vertical": str(se.get("subsystem") or "sicc_va_security"),
                    "symptom_asset_uri": sym_uri,
                    "symptom_asset_label": sym_label,
                    "symptom_event_code": inc_type,
                    "symptom_message": str(se.get("device_name") or inc_type),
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


def upsert_sicc_gold_to_postgres(database_url: str, gold_rows: list[dict[str, Any]]) -> int:
    import psycopg

    if not gold_rows:
        return 0
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        for row in gold_rows:
            cur.execute(
                """
                INSERT INTO smart_building.gold_sicc_va_rollups (
                    site_code, site_name, building_name, brick_building_uri, level,
                    room_name, brick_room_uri, camera_name, brick_equipment_uri, brick_equipment_class,
                    brick_point_uri, brick_point_class, subsystem, sensor_id,
                    time_bucket, granularity,
                    total_events, fire_count, smoking_count, intrusion_count,
                    crowding_count, loitering_count, illegal_parking_count,
                    latest_incident_type, latest_severity
                ) VALUES (
                    %(site_code)s, %(site_name)s, %(building_name)s, %(brick_building_uri)s, %(level)s,
                    %(room_name)s, %(brick_room_uri)s, %(camera_name)s, %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(brick_point_uri)s, %(brick_point_class)s, %(subsystem)s, %(sensor_id)s,
                    %(time_bucket)s, %(granularity)s,
                    %(total_events)s, %(fire_count)s, %(smoking_count)s, %(intrusion_count)s,
                    %(crowding_count)s, %(loitering_count)s, %(illegal_parking_count)s,
                    %(latest_incident_type)s, %(latest_severity)s
                )
                ON CONFLICT (site_code, brick_point_uri, sensor_id, time_bucket, granularity)
                DO UPDATE SET
                    total_events = EXCLUDED.total_events,
                    fire_count = EXCLUDED.fire_count,
                    smoking_count = EXCLUDED.smoking_count,
                    intrusion_count = EXCLUDED.intrusion_count,
                    crowding_count = EXCLUDED.crowding_count,
                    loitering_count = EXCLUDED.loitering_count,
                    illegal_parking_count = EXCLUDED.illegal_parking_count,
                    latest_incident_type = EXCLUDED.latest_incident_type,
                    latest_severity = EXCLUDED.latest_severity,
                    computed_at = NOW()
                """,
                row,
            )
        conn.commit()
    return len(gold_rows)


def sync_sicc_and_correlations_postgres(
    *,
    database_url: str,
    lake: Any | None = None,
    bucket_publish: str = "lake-publish",
    window_seconds: int = 900,
) -> dict[str, Any]:
    """Compute SICC VA Gold rollups + cross-vertical correlations from live PostgreSQL tables."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(database_url, row_factory=dict_row) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM silver.fact_sicc_va_events ORDER BY event_time ASC")
        sicc_events = list(cur.fetchall())

        cur.execute("SELECT * FROM silver.fact_power_events WHERE is_simulated = FALSE ORDER BY event_time ASC")
        power_events = list(cur.fetchall())

        cur.execute("SELECT * FROM kg.nodes")
        kg_nodes = {r["node_id"]: r for r in cur.fetchall()}

        cur.execute("SELECT * FROM kg.edges")
        kg_edges = list(cur.fetchall())

    gold_rows = compute_sicc_gold_rollups(sicc_events)
    upserted_gold = upsert_sicc_gold_to_postgres(database_url, gold_rows)

    correlations = correlate_sicc_cross_vertical_events(
        sicc_events=sicc_events,
        power_events=power_events,
        kg_edges=kg_edges,
        kg_nodes=kg_nodes,
        window_seconds=window_seconds,
    )
    upserted_corr = upsert_correlations_to_postgres(database_url, correlations)

    parquet_uris: list[str] = []
    if lake is not None and gold_rows:
        df = pl.DataFrame(gold_rows)
        for (gran, site_code), part_df in df.group_by(["granularity", "site_code"], maintain_order=True):
            uri = lake.write_parquet(
                part_df,
                bucket_publish,
                f"building_datamart/subsystem=sicc_va/granularity={gran}/site_code={site_code}/rollups.parquet",
            )
            parquet_uris.append(uri)

    return {
        "sicc_events_read": len(sicc_events),
        "gold_rollups_written": upserted_gold,
        "correlations_detected": upserted_corr,
        "parquet_files": parquet_uris,
    }
