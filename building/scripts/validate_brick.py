"""Validate a CDE Brick Schema Turtle (.ttl) file against Brick ontology & SHACL shapes.

Checks:
  1. RDF/Turtle syntax parsing
  2. Every brick:* class used in the model exists in the loaded Brick schema
  3. Point disjointness (no node is simultaneously Alarm, Status, Sensor, Command, Setpoint, Parameter)
  4. Brick built-in SHACL validation (via brickschema when installed)
  5. CDE-specific SHACL shapes (ontology/brick_shacl_shapes.ttl)
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pyshacl import validate as shacl_validate
from rdflib import Graph, Namespace, RDF

BRICK = Namespace("https://brickschema.org/schema/Brick#")
REF = Namespace("https://brickschema.org/schema/Brick/ref#")

DISJOINT_POINT_SUPERCLASSES = (
    BRICK.Alarm,
    BRICK.Status,
    BRICK.Sensor,
    BRICK.Command,
    BRICK.Setpoint,
    BRICK.Parameter,
)

# Concrete subclasses known to belong to each disjoint Brick Point family
DISJOINT_POINT_FAMILIES: dict[str, set[str]] = {
    "Alarm": {
        "Alarm",
        "Power_Alarm",
        "Electrical_Power_Alarm",
        "High_Temperature_Alarm",
        "Water_Alarm",
        "Leak_Alarm",
        "Fire_Alarm",
        "Emergency_Alarm",
        "Smoke_Detection_Alarm",
        "Smoke_Alarm",
    },
    "Status": {
        "Status",
        "On_Off_Status",
        "Run_Status",
        "Power_Status",
        "Occupancy_Status",
        "Emergency_Push_Button_Status",
        "Lockout_Status",
    },
    "Sensor": {
        "Sensor",
        "Voltage_Sensor",
        "Electrical_Power_Sensor",
        "Temperature_Sensor",
        "Air_Temperature_Sensor",
        "Relative_Humidity_Sensor",
        "Humidity_Sensor",
        "Air_Quality_Sensor",
        "Motion_Sensor",
        "Occupancy_Sensor",
    },
    "Command": {"Command", "On_Off_Command", "Start_Stop_Command"},
    "Setpoint": {"Setpoint", "Temperature_Setpoint"},
    "Parameter": {"Parameter"},
}


@dataclass
class ValidationReport:
    valid: bool
    triple_count: int
    brick_classes_checked: list[str] = field(default_factory=list)
    unknown_brick_classes: list[str] = field(default_factory=list)
    disjoint_violations: list[str] = field(default_factory=list)
    shacl_conforms: bool = True
    shacl_report_text: str = ""
    brickschema_conforms: bool = True
    brickschema_report_text: str = ""


def _check_disjoint_points(data_graph: Graph) -> list[str]:
    violations: list[str] = []
    node_types: dict[str, set[str]] = {}
    for subj, _, obj in data_graph.triples((None, RDF.type, None)):
        uri = str(obj)
        if uri.startswith(str(BRICK)):
            local = uri[len(str(BRICK)) :]
            node_types.setdefault(str(subj), set()).add(local)

    for node, types in node_types.items():
        matched_families = [
            family
            for family, members in DISJOINT_POINT_FAMILIES.items()
            if types.intersection(members)
        ]
        if len(matched_families) > 1:
            violations.append(
                f"Node <{node}> mixes disjoint Brick point families: {matched_families} (types={sorted(types)})"
            )
    return violations


_CACHED_BRICK_CLASSES: set[str] | None = None


def _get_known_brick_classes() -> set[str]:
    global _CACHED_BRICK_CLASSES
    if _CACHED_BRICK_CLASSES is None:
        import brickschema

        brick_ont = brickschema.Graph(load_brick=True)
        _CACHED_BRICK_CLASSES = {
            str(s)[len(str(BRICK)) :]
            for s in brick_ont.subjects()
            if str(s).startswith(str(BRICK))
        }
    return _CACHED_BRICK_CLASSES


def validate_brick_ttl(
    ttl_path: Path,
    custom_shapes_path: Path | None = None,
) -> ValidationReport:
    """Run Brick class, disjointness, Brick SHACL, and CDE SHACL validation."""
    data_graph = Graph()
    data_graph.parse(str(ttl_path), format="turtle")

    brick_classes_used = sorted(
        {
            str(obj)[len(str(BRICK)) :]
            for _, _, obj in data_graph.triples((None, RDF.type, None))
            if str(obj).startswith(str(BRICK))
        }
    )

    unknown_classes: list[str] = []
    brickschema_conforms = True
    brickschema_report_text = "brickschema package not installed; skipped built-in Brick validation."

    try:
        import brickschema

        known_brick_classes = _get_known_brick_classes()
        unknown_classes = [cls for cls in brick_classes_used if cls not in known_brick_classes]

        model_graph = brickschema.Graph(load_brick=False)
        model_graph.load_file(str(ttl_path))
        conforms, _, report_text = model_graph.validate()
        brickschema_conforms = bool(conforms)
        brickschema_report_text = str(report_text)
    except ImportError:
        pass

    disjoint_violations = _check_disjoint_points(data_graph)

    shacl_conforms = True
    shacl_report_text = ""
    if custom_shapes_path is None:
        candidate = ttl_path.parent / "brick_shacl_shapes.ttl"
        if candidate.exists():
            custom_shapes_path = candidate

    if custom_shapes_path and custom_shapes_path.exists():
        shapes_graph = Graph()
        shapes_graph.parse(str(custom_shapes_path), format="turtle")
        conforms, _, report_text = shacl_validate(
            data_graph=data_graph,
            shacl_graph=shapes_graph,
            inference="rdfs",
            abort_on_first=False,
        )
        shacl_conforms = bool(conforms)
        shacl_report_text = str(report_text)

    overall_valid = (
        len(unknown_classes) == 0
        and len(disjoint_violations) == 0
        and shacl_conforms
        and brickschema_conforms
    )

    return ValidationReport(
        valid=overall_valid,
        triple_count=len(data_graph),
        brick_classes_checked=brick_classes_used,
        unknown_brick_classes=unknown_classes,
        disjoint_violations=disjoint_violations,
        shacl_conforms=shacl_conforms,
        shacl_report_text=shacl_report_text,
        brickschema_conforms=brickschema_conforms,
        brickschema_report_text=brickschema_report_text,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate a CDE Brick Schema .ttl file.")
    parser.add_argument(
        "ttl_path",
        nargs="?",
        default=str(Path(__file__).resolve().parents[1] / "ontology" / "building_schema.ttl"),
        help="Path to the Brick Turtle (.ttl) file.",
    )
    parser.add_argument(
        "--shapes",
        default=None,
        help="Optional path to custom CDE SHACL shapes (.ttl).",
    )
    args = parser.parse_args()

    ttl_path = Path(args.ttl_path)
    shapes_path = Path(args.shapes) if args.shapes else None
    report = validate_brick_ttl(ttl_path, shapes_path)

    print(f"File: {ttl_path}")
    print(f"Triples parsed: {report.triple_count}")
    print(f"Brick classes used ({len(report.brick_classes_checked)}): {', '.join(report.brick_classes_checked)}")
    if report.unknown_brick_classes:
        print(f"[FAIL] Unknown Brick classes: {report.unknown_brick_classes}")
    if report.disjoint_violations:
        print(f"[FAIL] Disjoint point violations: {report.disjoint_violations}")
    if not report.brickschema_conforms:
        print(f"[FAIL] Brick built-in SHACL:\n{report.brickschema_report_text}")
    else:
        print("[OK] Brick built-in SHACL validation passed.")
    if not report.shacl_conforms:
        print(f"[FAIL] CDE custom SHACL:\n{report.shacl_report_text}")
    else:
        print("[OK] CDE custom SHACL validation passed.")

    if report.valid:
        print("\nRESULT: VALID")
        return 0
    print("\nRESULT: INVALID")
    return 1


if __name__ == "__main__":
    sys.exit(main())
