"""Bronze -> Silver ETL (Polars): Deduplicate CloudEvents, join Brick dimensions, route quarantine.

Reads both `.json.gz` (from live MQTT/Webhook Bronze archival) and `.jsonl` (from batch drops)
under `<lake_raw>/building/power/`, joins against `dim_brick_entities.parquet`, and writes:
  - Curated Silver Parquet partitioned by date: `<lake_curated>/building/power/events/dt=YYYY-MM-DD/events.parquet`
  - Unmapped Quarantine Parquet: `<lake_curated>/building/power/quarantine/dt=YYYY-MM-DD/quarantine.parquet`
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path
from typing import Any

import polars as pl


def _read_bronze_records(bronze_root: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not bronze_root.exists():
        return records

    for path in sorted(bronze_root.rglob("*")):
        if not path.is_file():
            continue
        if path.name.endswith(".json.gz"):
            raw_text = gzip.decompress(path.read_bytes()).decode("utf-8").strip()
            if not raw_text:
                continue
            for line in raw_text.splitlines():
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        elif path.name.endswith(".jsonl") or path.name.endswith(".json"):
            raw_text = path.read_text(encoding="utf-8").strip()
            if not raw_text:
                continue
            for line in raw_text.splitlines():
                line = line.strip()
                if line:
                    records.append(json.loads(line))

    return records


def _flatten_cloudevent(ev: dict[str, Any]) -> dict[str, Any]:
    data = ev.get("data") or {}
    measurements = data.get("measurements") or {}
    return {
        "source": str(ev["source"]),
        "event_id": str(ev["id"]),
        "specversion": str(ev.get("specversion", "1.0")),
        "event_type": str(ev.get("type", "")),
        "subject": str(ev.get("subject") or data.get("sensor_id") or ""),
        "event_time": str(ev["time"]),
        "school_id": str(data["school_id"]),
        "sensor_id": str(data["sensor_id"]),
        "power_status": str(data["power_status"]),
        "alert_type": str(data["alert_type"]),
        "severity": str(data.get("severity", "HIGH")),
        "voltage_v": float(measurements["voltage_v"]) if measurements.get("voltage_v") is not None else None,
        "is_simulated": bool(data.get("simulated", False)),
    }


def run_bronze_to_silver(
    *,
    bronze_root: Path,
    dim_parquet_path: Path,
    silver_root: Path,
) -> dict[str, int]:
    """Execute Bronze -> Silver transformation and write date-partitioned Parquet files."""
    raw_events = _read_bronze_records(bronze_root)
    if not raw_events:
        return {"raw_read": 0, "deduplicated": 0, "curated_written": 0, "quarantined_written": 0}

    flat_rows = [_flatten_cloudevent(ev) for ev in raw_events]
    df_raw = pl.DataFrame(flat_rows)

    # Deduplicate on CloudEvents natural key (source, event_id)
    df_dedup = df_raw.unique(subset=["source", "event_id"], keep="first")

    # Parse RFC 3339 timestamps & derive partition date
    df_dedup = df_dedup.with_columns(
        pl.col("event_time").str.to_datetime(time_zone="UTC", strict=False).alias("event_dt")
    ).with_columns(
        pl.col("event_dt").dt.strftime("%Y-%m-%d").alias("dt")
    )

    df_dim = pl.read_parquet(dim_parquet_path)
    if "is_active" in df_dim.columns:
        df_dim = df_dim.filter(pl.col("is_active") == True)  # noqa: E712

    df_joined = df_dedup.join(
        df_dim,
        on=["school_id", "sensor_id"],
        how="left",
    )

    df_curated = df_joined.filter(pl.col("brick_equipment_uri").is_not_null())
    df_quarantined = df_joined.filter(pl.col("brick_equipment_uri").is_null()).with_columns(
        pl.lit("Unmapped sensor_id in ontology.brick_entity_mapping").alias("quarantine_reason")
    )

    curated_count = df_curated.height
    quarantined_count = df_quarantined.height

    if curated_count > 0:
        for (dt_val,), part_df in df_curated.group_by(["dt"], maintain_order=True):
            out_file = silver_root / "events" / f"dt={dt_val}" / "events.parquet"
            out_file.parent.mkdir(parents=True, exist_ok=True)
            part_df.drop("dt").write_parquet(out_file)

    if quarantined_count > 0:
        for (dt_val,), part_df in df_quarantined.group_by(["dt"], maintain_order=True):
            out_file = silver_root / "quarantine" / f"dt={dt_val}" / "quarantine.parquet"
            out_file.parent.mkdir(parents=True, exist_ok=True)
            part_df.drop("dt").write_parquet(out_file)

    return {
        "raw_read": len(raw_events),
        "deduplicated": df_dedup.height,
        "curated_written": curated_count,
        "quarantined_written": quarantined_count,
    }


def run_bronze_to_silver_lake(
    lake: Any,
    *,
    bucket_raw: str = "lake-raw",
    bucket_curated: str = "lake-curated",
    bronze_prefix: str = "building/power/",
    dim_key: str = "building/dim_brick_entities.parquet",
) -> dict[str, int]:
    """Run Bronze -> Silver directly over MinIO S3 or local LakeIO."""
    keys = lake.list_keys(bucket_raw, bronze_prefix)
    raw_events: list[dict[str, Any]] = []
    for k in keys:
        if k.endswith(".json.gz"):
            raw_text = gzip.decompress(lake.get_bytes(bucket_raw, k)).decode("utf-8").strip()
        elif k.endswith(".jsonl") or k.endswith(".json"):
            raw_text = lake.get_bytes(bucket_raw, k).decode("utf-8").strip()
        else:
            continue
        for line in raw_text.splitlines():
            line = line.strip()
            if line:
                raw_events.append(json.loads(line))

    if not raw_events:
        return {"raw_read": 0, "deduplicated": 0, "curated_written": 0, "quarantined_written": 0}

    df_raw = pl.DataFrame([_flatten_cloudevent(ev) for ev in raw_events])
    df_dedup = (
        df_raw.unique(subset=["source", "event_id"], keep="first")
        .with_columns(pl.col("event_time").str.to_datetime(time_zone="UTC", strict=False).alias("event_dt"))
        .with_columns(pl.col("event_dt").dt.strftime("%Y-%m-%d").alias("dt"))
    )

    df_dim = lake.read_parquet(bucket_curated, dim_key)
    if "is_active" in df_dim.columns:
        df_dim = df_dim.filter(pl.col("is_active") == True)  # noqa: E712

    df_joined = df_dedup.join(df_dim, on=["school_id", "sensor_id"], how="left")
    df_curated = df_joined.filter(pl.col("brick_equipment_uri").is_not_null())
    df_quarantined = df_joined.filter(pl.col("brick_equipment_uri").is_null()).with_columns(
        pl.lit("Unmapped sensor_id in ontology.brick_entity_mapping").alias("quarantine_reason")
    )

    if df_curated.height > 0:
        for (dt_val,), part_df in df_curated.group_by(["dt"], maintain_order=True):
            lake.write_parquet(
                part_df.drop("dt"),
                bucket_curated,
                f"building/power/events/dt={dt_val}/events.parquet",
            )

    if df_quarantined.height > 0:
        for (dt_val,), part_df in df_quarantined.group_by(["dt"], maintain_order=True):
            lake.write_parquet(
                part_df.drop("dt"),
                bucket_curated,
                f"building/power/quarantine/dt={dt_val}/quarantine.parquet",
            )

    return {
        "raw_read": len(raw_events),
        "deduplicated": df_dedup.height,
        "curated_written": df_curated.height,
        "quarantined_written": df_quarantined.height,
    }


def main() -> int:
    base_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Run Bronze -> Silver Polars ETL for CDE Building Power events.")
    parser.add_argument(
        "--bronze-dir",
        default=str(base_dir / ".lake" / "lake-raw" / "building" / "power"),
        help="Bronze raw directory containing .json.gz or .jsonl files.",
    )
    parser.add_argument(
        "--dim-parquet",
        default=str(base_dir / ".lake" / "lake-curated" / "building" / "dim_brick_entities.parquet"),
        help="Exported Brick dimensional Parquet file.",
    )
    parser.add_argument(
        "--silver-dir",
        default=str(base_dir / ".lake" / "lake-curated" / "building" / "power"),
        help="Silver output root directory.",
    )
    args = parser.parse_args()

    stats = run_bronze_to_silver(
        bronze_root=Path(args.bronze_dir),
        dim_parquet_path=Path(args.dim_parquet),
        silver_root=Path(args.silver_dir),
    )
    print(f"Bronze -> Silver complete: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
