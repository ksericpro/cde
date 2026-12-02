"""Optergy P864 BACnet Silver -> Brick Semantic Enrichment -> smart_building Gold ETL.

Zero changes to Optergy's inbound API (`POST /api/v1/bacnet/telemetry` / `/devices`)!
Reads existing curated BACnet readings from `silver.bacnet_sensor_history`, enriches each
raw BACnet short_object_id (`AI-101..BI-7`) against `ontology.brick_entity_mapping`,
writes `smart_building.gold_bacnet_telemetry_rollups` in PostgreSQL, and exports
partitioned Gold Parquet to MinIO (`s3://lake-publish/building_datamart/subsystem=bacnet/`).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl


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


def compute_bacnet_gold_rollups(
    readings: list[dict[str, Any]],
    brick_mappings: list[dict[str, Any]],
    granularities: tuple[str, ...] = ("HOURLY", "DAILY"),
) -> list[dict[str, Any]]:
    """Join raw/silver Optergy BACnet readings with Brick mappings and compute HOURLY/DAILY rollups."""
    if not readings or not brick_mappings:
        return []

    by_sensor: dict[str, dict[str, Any]] = {
        str(m["sensor_id"]): m for m in brick_mappings if m.get("is_active", True)
    }

    enriched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for r in readings:
        sid = str(r.get("sensor_id") or r.get("short_object_id") or "").strip()
        mapping = by_sensor.get(sid)
        if not mapping:
            continue
        enriched.append((r, mapping))

    if not enriched:
        return []

    gold_rows: list[dict[str, Any]] = []
    for gran in granularities:
        grouped: dict[tuple[str, str, datetime], list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
        for reading, mapping in enriched:
            ts = _parse_utc(reading.get("updated_at") or reading.get("timestamp") or datetime.now(timezone.utc))
            bucket = _floor_bucket(ts, gran)
            grouped[(str(mapping["school_id"]), str(mapping["sensor_id"]), bucket)].append((reading, mapping))

        for (site_code, sensor_id, bucket_dt), pairs in sorted(grouped.items()):
            pairs.sort(key=lambda item: _parse_utc(item[0].get("updated_at") or item[0].get("timestamp")))
            latest_reading, mapping = pairs[-1]

            numeric_vals: list[float] = []
            for r, _ in pairs:
                if r.get("value") is not None:
                    try:
                        numeric_vals.append(float(r["value"]))
                    except (TypeError, ValueError):
                        pass

            avg_val = round(sum(numeric_vals) / len(numeric_vals), 3) if numeric_vals else None
            min_val = round(min(numeric_vals), 3) if numeric_vals else None
            max_val = round(max(numeric_vals), 3) if numeric_vals else None
            latest_val = numeric_vals[-1] if numeric_vals else None

            gold_rows.append(
                {
                    "site_code": site_code,
                    "site_name": str(
                        latest_reading.get("site_name")
                        or "Malaysia International Trade and Exhibition Centre"
                    ),
                    "building_id": str(mapping["building_id"]),
                    "building_name": str(mapping["building_name"]),
                    "brick_building_uri": str(mapping["brick_building_uri"]),
                    "level": str(mapping["level"]),
                    "room_name": str(mapping["room_name"]),
                    "brick_room_uri": str(mapping["brick_room_uri"]),
                    "equipment_name": str(mapping["panel_name"]),
                    "brick_equipment_uri": str(mapping["brick_equipment_uri"]),
                    "brick_equipment_class": str(mapping["brick_equipment_class"]),
                    "brick_point_uri": str(mapping.get("primary_point_uri") or mapping["brick_equipment_uri"]),
                    "brick_point_class": str(mapping.get("primary_point_class") or "brick:Point"),
                    "subsystem": str(mapping.get("subsystem") or "bacnet_environmental"),
                    "bacnet_object_id": mapping.get("bacnet_object_id"),
                    "sensor_id": sensor_id,
                    "sensor_name": str(latest_reading.get("sensor_name") or latest_reading.get("point_name") or sensor_id),
                    "metric": str(latest_reading.get("metric") or latest_reading.get("property_label") or "Value"),
                    "unit": str(latest_reading.get("unit") or ""),
                    "time_bucket": _iso_utc(bucket_dt),
                    "granularity": gran,
                    "reading_count": len(pairs),
                    "avg_value": avg_val,
                    "min_value": min_val,
                    "max_value": max_val,
                    "latest_value": latest_val,
                    "latest_display_text": str(
                        latest_reading.get("display_text")
                        or latest_reading.get("value_text")
                        or ("" if latest_val is None else str(latest_val))
                    ),
                    "latest_severity": str(latest_reading.get("severity") or "normal"),
                    "alarm_count": sum(1 for r, _ in pairs if bool(r.get("is_alarm"))),
                    "triggered_count": sum(1 for r, _ in pairs if bool(r.get("is_triggered"))),
                }
            )

    gold_rows.sort(key=lambda r: (r["granularity"], r["time_bucket"], r["site_code"], r["sensor_id"]))
    return gold_rows


def upsert_bacnet_gold_to_postgres(database_url: str, gold_rows: list[dict[str, Any]]) -> int:
    """Upsert Brick-enriched Optergy BACnet rollups into smart_building.gold_bacnet_telemetry_rollups."""
    import psycopg

    if not gold_rows:
        return 0
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        for row in gold_rows:
            cur.execute(
                """
                INSERT INTO smart_building.gold_bacnet_telemetry_rollups (
                    site_code, site_name, building_id, building_name, brick_building_uri,
                    level, room_name, brick_room_uri,
                    equipment_name, brick_equipment_uri, brick_equipment_class,
                    brick_point_uri, brick_point_class, subsystem, bacnet_object_id,
                    sensor_id, sensor_name, metric, unit,
                    time_bucket, granularity,
                    reading_count, avg_value, min_value, max_value,
                    latest_value, latest_display_text, latest_severity,
                    alarm_count, triggered_count
                ) VALUES (
                    %(site_code)s, %(site_name)s, %(building_id)s, %(building_name)s, %(brick_building_uri)s,
                    %(level)s, %(room_name)s, %(brick_room_uri)s,
                    %(equipment_name)s, %(brick_equipment_uri)s, %(brick_equipment_class)s,
                    %(brick_point_uri)s, %(brick_point_class)s, %(subsystem)s, %(bacnet_object_id)s,
                    %(sensor_id)s, %(sensor_name)s, %(metric)s, %(unit)s,
                    %(time_bucket)s, %(granularity)s,
                    %(reading_count)s, %(avg_value)s, %(min_value)s, %(max_value)s,
                    %(latest_value)s, %(latest_display_text)s, %(latest_severity)s,
                    %(alarm_count)s, %(triggered_count)s
                )
                ON CONFLICT (site_code, brick_point_uri, sensor_id, time_bucket, granularity)
                DO UPDATE SET
                    reading_count = EXCLUDED.reading_count,
                    avg_value = EXCLUDED.avg_value,
                    min_value = EXCLUDED.min_value,
                    max_value = EXCLUDED.max_value,
                    latest_value = EXCLUDED.latest_value,
                    latest_display_text = EXCLUDED.latest_display_text,
                    latest_severity = EXCLUDED.latest_severity,
                    alarm_count = EXCLUDED.alarm_count,
                    triggered_count = EXCLUDED.triggered_count,
                    computed_at = NOW()
                """,
                row,
            )
        conn.commit()
    return len(gold_rows)


def sync_bacnet_silver_to_smart_building(
    *,
    database_url: str,
    lake: Any | None = None,
    bucket_publish: str = "lake-publish",
) -> dict[str, Any]:
    """Read silver.bacnet_sensor_history + ontology.brick_entity_mapping and publish Gold rollups."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(database_url, row_factory=dict_row) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT *
            FROM ontology.brick_entity_mapping
            WHERE is_active = TRUE AND subsystem LIKE 'bacnet%%'
            """
        )
        mappings = list(cur.fetchall())

        # Gracefully handle environments where silver.bacnet_sensor_history hasn't been initialized yet
        cur.execute("SELECT to_regclass('silver.bacnet_sensor_history') AS tbl")
        exists = cur.fetchone()
        if not exists or not exists["tbl"]:
            return {"readings_read": 0, "gold_rollups_written": 0, "parquet_files": []}

        cur.execute("SELECT * FROM silver.bacnet_sensor_history ORDER BY updated_at ASC")
        readings = list(cur.fetchall())

    gold_rows = compute_bacnet_gold_rollups(readings, mappings)
    upserted = upsert_bacnet_gold_to_postgres(database_url, gold_rows)

    parquet_uris: list[str] = []
    if lake is not None and gold_rows:
        df = pl.DataFrame(gold_rows)
        for (gran, site_code), part_df in df.group_by(["granularity", "site_code"], maintain_order=True):
            uri = lake.write_parquet(
                part_df,
                bucket_publish,
                f"building_datamart/subsystem=bacnet/granularity={gran}/site_code={site_code}/rollups.parquet",
            )
            parquet_uris.append(uri)

    return {
        "readings_read": len(readings),
        "brick_mappings_loaded": len(mappings),
        "gold_rollups_written": upserted,
        "parquet_files": parquet_uris,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Enrich Optergy BACnet silver history into smart_building Gold.")
    parser.add_argument("--minio", action="store_true", help="Also publish Gold Parquet to MinIO.")
    args = parser.parse_args()

    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        print("ERROR: DATABASE_URL env var is required.", file=sys.stderr)
        return 1

    lake = None
    if args.minio or os.environ.get("MINIO_ENABLED", "").lower() == "true":
        base_dir = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(base_dir))
        from etl.lake_io import LakeIO

        lake = LakeIO(
            minio_enabled=True,
            endpoint=os.environ.get("MINIO_ENDPOINT", "http://localhost:9000"),
            access_key=os.environ.get("MINIO_ACCESS_KEY", "cdeadmin"),
            secret_key=os.environ.get("MINIO_SECRET_KEY", "cdepassword123"),
        )

    stats = sync_bacnet_silver_to_smart_building(database_url=db_url, lake=lake)
    print(f"Optergy BACnet -> smart_building Gold sync complete: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
