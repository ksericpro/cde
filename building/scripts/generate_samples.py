"""Generate seed events and Gold Datamart sample artifacts for SCH042 via the real ETL pipeline."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from etl.bronze_to_silver import run_bronze_to_silver
from etl.silver_to_gold import (
    build_nested_building_summary,
    export_summary_artifacts,
    run_silver_to_gold,
)
from scripts.sync_brick_mapping import export_mappings_to_parquet, extract_brick_mappings

SEED_EVENTS = [
    {
        "specversion": "1.0",
        "id": "evt-sch042-0001",
        "source": "//iot-platform/schools/SCH042",
        "type": "sg.cde.power.alert.raised.v1",
        "subject": "SENSOR-DB1-017",
        "time": "2026-11-30T06:30:00Z",
        "datacontenttype": "application/json",
        "data": {
            "sensor_id": "SENSOR-DB1-017",
            "school_id": "SCH042",
            "power_status": "OFF",
            "alert_type": "POWER_LOSS",
            "severity": "HIGH",
            "location": {
                "building": "Block A",
                "level": "2",
                "room": "Electrical Room 2-01",
                "panel": "DB-2A",
            },
            "measurements": {"voltage_v": 0.0},
            "simulated": False,
        },
    },
    {
        "specversion": "1.0",
        "id": "evt-sch042-0002",
        "source": "//iot-platform/schools/SCH042",
        "type": "sg.cde.power.status.changed.v1",
        "subject": "SENSOR-DB1-017",
        "time": "2026-11-30T06:37:00Z",
        "datacontenttype": "application/json",
        "data": {
            "sensor_id": "SENSOR-DB1-017",
            "school_id": "SCH042",
            "power_status": "ON",
            "alert_type": "POWER_RESTORED",
            "severity": "INFO",
            "location": {
                "building": "Block A",
                "level": "2",
                "room": "Electrical Room 2-01",
                "panel": "DB-2A",
            },
            "measurements": {"voltage_v": 230.4},
            "simulated": False,
        },
    },
]


def main() -> int:
    samples_dir = BASE_DIR / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)

    # 1. Write sample CloudEvents JSONL seed file
    seed_jsonl = samples_dir / "seed_events_SCH042.jsonl"
    seed_jsonl.write_text(
        "\n".join(json.dumps(ev) for ev in SEED_EVENTS) + "\n",
        encoding="utf-8",
    )

    # 2. Run real Brick SPARQL -> Bronze -> Silver -> Gold pipeline
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        bronze_dir = tmp_path / "lake-raw" / "building" / "power" / "dt=2026-11-30"
        bronze_dir.mkdir(parents=True, exist_ok=True)
        (bronze_dir / "seed_events_SCH042.jsonl").write_text(seed_jsonl.read_text(encoding="utf-8"), encoding="utf-8")

        dim_parquet = tmp_path / "dim_brick_entities.parquet"
        mappings = extract_brick_mappings(BASE_DIR / "ontology" / "building_schema.ttl")
        export_mappings_to_parquet(mappings, dim_parquet)

        silver_dir = tmp_path / "lake-curated" / "building" / "power"
        stats = run_bronze_to_silver(
            bronze_root=tmp_path / "lake-raw" / "building" / "power",
            dim_parquet_path=dim_parquet,
            silver_root=silver_dir,
        )

        gold_dir = tmp_path / "lake-publish" / "building_datamart"
        gold_rows = run_silver_to_gold(
            silver_events_dir=silver_dir / "events",
            gold_root=gold_dir,
        )

    summary = build_nested_building_summary(
        gold_rows,
        school_id="SCH042",
        granularity="HOURLY",
        is_simulated=False,
        time_bucket="2026-11-30T06:00:00Z",
    )
    json_path, csv_path = export_summary_artifacts(
        summary,
        samples_dir / "gold_datamart_SCH042.json",
        samples_dir / "gold_datamart_SCH042.csv",
    )
    print(f"Bronze->Silver stats: {stats}")
    print(f"Generated: {seed_jsonl}")
    print(f"Generated: {json_path}")
    print(f"Generated: {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
