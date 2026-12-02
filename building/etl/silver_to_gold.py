"""Silver -> Gold ETL (DuckDB + Polars): Hourly & Daily Building Rollups with Cross-Bucket Downtime.

Features:
  - Reads partitioned Silver Parquet files using DuckDB / Polars
  - Segments rollups cleanly by `is_simulated` so demo events never contaminate live KPIs
  - Computes accurate `downtime_seconds` across `POWER_LOSS` -> `POWER_RESTORED` pairs,
    splitting and clamping durations cleanly when an outage crosses an hour or day boundary
  - Writes partitioned Gold Parquet files (`lake-publish/building_datamart/`)
  - Optionally upserts into PostgreSQL `smart_building.gold_building_telemetry_rollups`
  - Exports nested JSON and flattened CSV artifacts matching `samples/gold_datamart_SCH042.*`
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import duckdb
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


def _next_bucket(bucket_start: datetime, granularity: str) -> datetime:
    if granularity == "HOURLY":
        return bucket_start + timedelta(hours=1)
    if granularity == "DAILY":
        return bucket_start + timedelta(days=1)
    raise ValueError(f"Unsupported granularity: {granularity}")


def _allocate_downtime_by_bucket(
    events: list[dict[str, Any]],
    granularity: str,
) -> dict[datetime, int]:
    """Compute downtime seconds per time_bucket with boundary clamping across buckets.

    Pairs each POWER_LOSS (or OFF transition) with the subsequent POWER_RESTORED (or ON transition)
    chronologically for a single sensor & simulation stream.
    """
    sorted_events = sorted(events, key=lambda e: (_parse_utc(e["event_time"]), str(e["event_id"])))
    downtime_map: dict[datetime, int] = defaultdict(int)

    outage_start: datetime | None = None
    for ev in sorted_events:
        ev_time = _parse_utc(ev["event_time"])
        alert = str(ev["alert_type"])
        status = str(ev["power_status"])

        if (alert == "POWER_LOSS" or status == "OFF") and outage_start is None:
            outage_start = ev_time
        elif (alert == "POWER_RESTORED" or status == "ON") and outage_start is not None:
            if ev_time > outage_start:
                cursor = outage_start
                while cursor < ev_time:
                    b_start = _floor_bucket(cursor, granularity)
                    b_end = _next_bucket(b_start, granularity)
                    seg_end = min(ev_time, b_end)
                    downtime_map[b_start] += int(round((seg_end - cursor).total_seconds()))
                    cursor = seg_end
            outage_start = None

    return dict(downtime_map)


def compute_gold_rollups_from_records(
    silver_records: list[dict[str, Any]],
    granularities: tuple[str, ...] = ("HOURLY", "DAILY"),
) -> list[dict[str, Any]]:
    """Aggregate curated Silver event dicts into HOURLY and DAILY Gold rollup rows."""
    if not silver_records:
        return []

    # Group per (sensor stream + simulation flag) first so cross-bucket outages pair cleanly
    by_stream: dict[tuple[str, str, bool], list[dict[str, Any]]] = defaultdict(list)
    for rec in silver_records:
        key = (str(rec["school_id"]), str(rec["sensor_id"]), bool(rec.get("is_simulated", False)))
        by_stream[key].append(rec)

    gold_rows: list[dict[str, Any]] = []

    for (_school_id, _sensor_id, is_sim), stream_events in by_stream.items():
        sorted_stream = sorted(
            stream_events,
            key=lambda e: (_parse_utc(e["event_time"]), str(e["event_id"])),
        )
        # Use latest event metadata as canonical Brick dimension descriptor
        meta = sorted_stream[-1]

        for gran in granularities:
            downtime_by_bucket = _allocate_downtime_by_bucket(sorted_stream, gran)
            events_by_bucket: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
            for ev in sorted_stream:
                b = _floor_bucket(_parse_utc(ev["event_time"]), gran)
                events_by_bucket[b].append(ev)

            all_buckets = sorted(set(events_by_bucket.keys()) | set(downtime_by_bucket.keys()))
            last_known_status = "UNKNOWN"

            for bucket_dt in all_buckets:
                b_events = events_by_bucket.get(bucket_dt, [])
                if b_events:
                    b_events.sort(key=lambda e: (_parse_utc(e["event_time"]), str(e["event_id"])))
                    last_known_status = str(b_events[-1]["power_status"])

                voltages = [float(e["voltage_v"]) for e in b_events if e.get("voltage_v") is not None]
                avg_v = round(sum(voltages) / len(voltages), 2) if voltages else None
                min_v = round(min(voltages), 2) if voltages else None

                gold_rows.append(
                    {
                        "school_id": str(meta["school_id"]),
                        "building_id": str(meta["building_id"]),
                        "building_name": str(meta["building_name"]),
                        "brick_building_uri": str(meta["brick_building_uri"]),
                        "level": str(meta["level"]),
                        "room_id": str(meta["room_id"]),
                        "room_name": str(meta["room_name"]),
                        "brick_room_uri": str(meta["brick_room_uri"]),
                        "panel_name": str(meta["panel_name"]),
                        "brick_equipment_uri": str(meta["brick_equipment_uri"]),
                        "brick_class": str(meta["brick_equipment_class"]),
                        "sensor_id": str(meta["sensor_id"]),
                        "time_bucket": _iso_utc(bucket_dt),
                        "granularity": gran,
                        "is_simulated": is_sim,
                        "total_events": len(b_events),
                        "power_loss_count": sum(1 for e in b_events if e["alert_type"] == "POWER_LOSS"),
                        "power_restored_count": sum(1 for e in b_events if e["alert_type"] == "POWER_RESTORED"),
                        "avg_voltage_v": avg_v,
                        "min_voltage_v": min_v,
                        "latest_power_status": last_known_status,
                        "downtime_seconds": int(downtime_by_bucket.get(bucket_dt, 0)),
                    }
                )

    gold_rows.sort(key=lambda r: (r["granularity"], r["time_bucket"], r["school_id"], r["sensor_id"]))
    return gold_rows


def read_silver_parquet_via_duckdb(silver_events_dir: Path) -> list[dict[str, Any]]:
    """Query all partitioned Silver Parquet files using DuckDB."""
    parquet_files = sorted(silver_events_dir.rglob("*.parquet"))
    if not parquet_files:
        return []

    glob_pattern = str(silver_events_dir / "**" / "*.parquet").replace("\\", "/")
    con = duckdb.connect(database=":memory:")
    rel = con.sql(f"SELECT * FROM read_parquet('{glob_pattern}')")
    df = rel.pl()
    con.close()
    return df.to_dicts()


def write_gold_parquet(gold_rows: list[dict[str, Any]], gold_root: Path) -> list[Path]:
    """Write Gold rollups partitioned by granularity and school_id."""
    written: list[Path] = []
    if not gold_rows:
        return written

    df = pl.DataFrame(gold_rows)
    for (gran, school_id), part_df in df.group_by(["granularity", "school_id"], maintain_order=True):
        out_path = gold_root / f"granularity={gran}" / f"school_id={school_id}" / "rollups.parquet"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        part_df.write_parquet(out_path)
        written.append(out_path)
    return written


def build_nested_building_summary(
    gold_rows: list[dict[str, Any]],
    *,
    school_id: str,
    granularity: str = "HOURLY",
    is_simulated: bool = False,
    time_bucket: str | None = None,
) -> dict[str, Any]:
    """Format Gold rows into the exact nested JSON artifact schema for a school/building/time_bucket."""
    candidates = [
        r
        for r in gold_rows
        if r["school_id"] == school_id
        and r["granularity"] == granularity
        and bool(r["is_simulated"]) == is_simulated
    ]
    if time_bucket:
        candidates = [r for r in candidates if r["time_bucket"] == time_bucket]
    if not candidates:
        raise ValueError(f"No Gold rows matching school_id={school_id}, granularity={granularity}")

    target_bucket = candidates[-1]["time_bucket"]
    bucket_rows = [r for r in candidates if r["time_bucket"] == target_bucket]
    first = bucket_rows[0]

    return {
        "school_id": first["school_id"],
        "building_name": first["building_name"],
        "brick_building_uri": first["brick_building_uri"],
        "time_bucket": target_bucket,
        "granularity": granularity,
        "is_simulated": is_simulated,
        "metrics_by_equipment": [
            {
                "level": str(r["level"]),
                "room_name": r["room_name"],
                "brick_room_uri": r["brick_room_uri"],
                "panel_name": r["panel_name"],
                "brick_equipment_uri": r["brick_equipment_uri"],
                "brick_class": r["brick_class"],
                "sensor_id": r["sensor_id"],
                "total_events": int(r["total_events"]),
                "power_loss_count": int(r["power_loss_count"]),
                "power_restored_count": int(r["power_restored_count"]),
                "avg_voltage_v": r["avg_voltage_v"],
                "min_voltage_v": r["min_voltage_v"],
                "latest_power_status": r["latest_power_status"],
                "downtime_seconds": int(r["downtime_seconds"]),
            }
            for r in bucket_rows
        ],
    }


def export_summary_artifacts(
    summary: dict[str, Any],
    json_path: Path,
    csv_path: Path,
) -> tuple[Path, Path]:
    """Write nested JSON and flattened CSV Gold datamart sample artifacts."""
    json_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    csv_columns = [
        "school_id",
        "building_name",
        "brick_building_uri",
        "time_bucket",
        "granularity",
        "is_simulated",
        "level",
        "room_name",
        "brick_room_uri",
        "panel_name",
        "brick_equipment_uri",
        "brick_class",
        "sensor_id",
        "total_events",
        "power_loss_count",
        "power_restored_count",
        "avg_voltage_v",
        "min_voltage_v",
        "latest_power_status",
        "downtime_seconds",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=csv_columns)
        writer.writeheader()
        for eq in summary["metrics_by_equipment"]:
            writer.writerow(
                {
                    "school_id": summary["school_id"],
                    "building_name": summary["building_name"],
                    "brick_building_uri": summary["brick_building_uri"],
                    "time_bucket": summary["time_bucket"],
                    "granularity": summary["granularity"],
                    "is_simulated": summary["is_simulated"],
                    **eq,
                }
            )
    return json_path, csv_path


def upsert_gold_to_postgres(database_url: str, gold_rows: list[dict[str, Any]]) -> int:
    """Upsert Gold rollup rows into smart_building.gold_building_telemetry_rollups."""
    import psycopg

    if not gold_rows:
        return 0
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        for row in gold_rows:
            cur.execute(
                """
                INSERT INTO smart_building.gold_building_telemetry_rollups (
                    school_id, building_id, building_name, brick_building_uri,
                    level, room_id, room_name, brick_room_uri,
                    panel_name, brick_equipment_uri, brick_class, sensor_id,
                    time_bucket, granularity, is_simulated,
                    total_events, power_loss_count, power_restored_count,
                    avg_voltage_v, min_voltage_v, latest_power_status, downtime_seconds
                ) VALUES (
                    %(school_id)s, %(building_id)s, %(building_name)s, %(brick_building_uri)s,
                    %(level)s, %(room_id)s, %(room_name)s, %(brick_room_uri)s,
                    %(panel_name)s, %(brick_equipment_uri)s, %(brick_class)s, %(sensor_id)s,
                    %(time_bucket)s, %(granularity)s, %(is_simulated)s,
                    %(total_events)s, %(power_loss_count)s, %(power_restored_count)s,
                    %(avg_voltage_v)s, %(min_voltage_v)s, %(latest_power_status)s, %(downtime_seconds)s
                )
                ON CONFLICT (
                    school_id, building_id, brick_equipment_uri, sensor_id,
                    time_bucket, granularity, is_simulated
                ) DO UPDATE SET
                    total_events = EXCLUDED.total_events,
                    power_loss_count = EXCLUDED.power_loss_count,
                    power_restored_count = EXCLUDED.power_restored_count,
                    avg_voltage_v = EXCLUDED.avg_voltage_v,
                    min_voltage_v = EXCLUDED.min_voltage_v,
                    latest_power_status = EXCLUDED.latest_power_status,
                    downtime_seconds = EXCLUDED.downtime_seconds,
                    computed_at = NOW()
                """,
                row,
            )
        conn.commit()
    return len(gold_rows)


def run_silver_to_gold(
    *,
    silver_events_dir: Path,
    gold_root: Path,
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    silver_records = read_silver_parquet_via_duckdb(silver_events_dir)
    gold_rows = compute_gold_rollups_from_records(silver_records)
    write_gold_parquet(gold_rows, gold_root)
    if database_url:
        upsert_gold_to_postgres(database_url, gold_rows)
    return gold_rows


def run_silver_to_gold_lake(
    lake: Any,
    *,
    bucket_curated: str = "lake-curated",
    bucket_publish: str = "lake-publish",
    silver_prefix: str = "building/power/events/",
    gold_prefix: str = "building_datamart",
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    """Run Silver -> Gold directly over MinIO S3 or local LakeIO, optionally upserting Postgres."""
    silver_records = lake.read_parquet_prefix(bucket_curated, silver_prefix)
    if not silver_records:
        return []
    gold_rows = compute_gold_rollups_from_records(silver_records)
    df = pl.DataFrame(gold_rows)
    for (gran, school_id), part_df in df.group_by(["granularity", "school_id"], maintain_order=True):
        lake.write_parquet(
            part_df,
            bucket_publish,
            f"{gold_prefix}/granularity={gran}/school_id={school_id}/rollups.parquet",
        )
    if database_url:
        upsert_gold_to_postgres(database_url, gold_rows)
    return gold_rows


def main() -> int:
    base_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Run Silver -> Gold DuckDB/Polars ETL for CDE Building Datamart.")
    parser.add_argument(
        "--silver-events-dir",
        default=str(base_dir / ".lake" / "lake-curated" / "building" / "power" / "events"),
    )
    parser.add_argument(
        "--gold-dir",
        default=str(base_dir / ".lake" / "lake-publish" / "building_datamart"),
    )
    parser.add_argument("--postgres", action="store_true", help="Upsert Gold rollups into PostgreSQL.")
    args = parser.parse_args()

    db_url = os.environ.get("DATABASE_URL") if args.postgres else None
    rows = run_silver_to_gold(
        silver_events_dir=Path(args.silver_events_dir),
        gold_root=Path(args.gold_dir),
        database_url=db_url,
    )
    print(f"Silver -> Gold complete: produced {len(rows)} rollup row(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
