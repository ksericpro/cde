"""Extract flattened Brick ontology mappings & CDE Knowledge Graph (kg) from .ttl via SPARQL.

Outputs (all derived from building_schema.ttl as single source of truth):
  1. ontology.brick_entity_mapping rows (PostgreSQL or Python dicts)
  2. kg.nodes & kg.edges rows (PostgreSQL Knowledge Graph)
  3. Silver dimensional Parquet (local lake or MinIO s3://lake-curated/building/dim_brick_entities.parquet)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import polars as pl
from rdflib import Graph, Namespace, OWL, RDF, RDFS, URIRef

BRICK = Namespace("https://brickschema.org/schema/Brick#")
REF = Namespace("https://brickschema.org/schema/Brick/ref#")
CDE = Namespace("https://cde.somesolutions.xyz/schema/building#")

SPARQL_SENSOR_MAPPINGS = """
PREFIX brick: <https://brickschema.org/schema/Brick#>
PREFIX ref:   <https://brickschema.org/schema/Brick/ref#>
PREFIX cde:   <https://cde.somesolutions.xyz/schema/building#>
PREFIX rdfs:  <http://www.w3.org/2000/01/rdf-schema#>

SELECT
    ?school_id
    ?site_uri
    ?building_id
    ?building_name
    ?building_uri
    ?level
    ?floor_uri
    ?room_id
    ?room_name
    ?room_uri
    ?panel_name
    ?equipment_uri
    ?equipment_class
    ?point_uri
    ?point_class
    ?point_role
    ?subsystem
    ?bacnet_object_id
    ?sensor_id
WHERE {
    ?site_uri a brick:Site ;
              cde:schoolId ?school_id ;
              brick:hasPart ?building_uri .

    ?building_uri a brick:Building ;
                  rdfs:label ?building_name ;
                  brick:hasPart ?floor_uri .
    OPTIONAL { ?building_uri cde:buildingId ?building_id . }

    VALUES ?floor_class { brick:Floor brick:Rooftop brick:Outdoor_Area }
    ?floor_uri a ?floor_class ;
               brick:hasPart ?room_uri .
    OPTIONAL { ?floor_uri cde:level ?level . }

    VALUES ?room_class {
        brick:Room
        brick:Lobby
        brick:Hallway
        brick:Parking_Space
        brick:Entrance
        brick:Outdoor_Area
    }
    ?room_uri a ?room_class ;
              rdfs:label ?room_name .
    OPTIONAL { ?room_uri cde:roomId ?room_id . }

    ?equipment_uri a ?equipment_class ;
                   rdfs:label ?panel_name ;
                   brick:hasLocation ?room_uri .
    FILTER(STRSTARTS(STR(?equipment_class), STR(brick:)))

    ?point_uri a ?point_class ;
               brick:isPointOf ?equipment_uri ;
               ref:hasExternalReference ?ext_ref .
    FILTER(STRSTARTS(STR(?point_class), STR(brick:)))
    OPTIONAL { ?point_uri cde:pointRole ?point_role . }
    OPTIONAL { ?point_uri cde:subsystem ?subsystem . }
    OPTIONAL { ?point_uri cde:bacnetObjectId ?bacnet_object_id . }

    ?ext_ref a ref:TimeseriesReference ;
             ref:hasTimeseriesId ?sensor_id .
}
ORDER BY ?school_id ?sensor_id ?point_uri
"""

RELATION_MAP = {
    str(BRICK.hasPart): "HAS_PART",
    str(BRICK.hasLocation): "LOCATED_IN",
    str(BRICK.feeds): "FEEDS",
    str(BRICK.isPointOf): "IS_POINT_OF",
}

SPATIAL_TYPES = {
    "Site",
    "Building",
    "Floor",
    "Rooftop",
    "Outdoor_Area",
    "Room",
    "Lobby",
    "Hallway",
    "Parking_Space",
    "Entrance",
    "Zone",
}
POINT_TYPES = {
    "Power_Alarm",
    "Status",
    "Voltage_Sensor",
    "Alarm",
    "Sensor",
    "Setpoint",
    "Command",
    "Parameter",
    "Temperature_Sensor",
    "Air_Temperature_Sensor",
    "Relative_Humidity_Sensor",
    "Humidity_Sensor",
    "Air_Quality_Sensor",
    "Motion_Sensor",
    "Occupancy_Sensor",
    "Occupancy_Status",
    "Water_Alarm",
    "Leak_Alarm",
    "Fire_Alarm",
    "Smoke_Detection_Alarm",
    "Smoke_Alarm",
    "Emergency_Alarm",
    "Emergency_Push_Button_Status",
    "Lockout_Status",
}


def discover_ontology_files(path: Path) -> list[Path]:
    """Return a single .ttl file or all site .ttl files in an ontology directory (excluding SHACL shapes)."""
    if path.is_file():
        return [path]
    return sorted(
        p for p in path.glob("*.ttl") if not p.name.endswith("_shacl_shapes.ttl")
    )


def _compact_brick_class(uri: str) -> str:
    prefix = str(BRICK)
    if uri.startswith(prefix):
        return f"brick:{uri[len(prefix):]}"
    return uri


def _get_ontology_version(graph: Graph, default: str = "1.4.0") -> str:
    for _, _, ver in graph.triples((None, OWL.versionInfo, None)):
        return str(ver)
    return default


def extract_brick_mappings(ttl_path: Path) -> list[dict[str, Any]]:
    """Run SPARQL over one or all Brick TTL files and aggregate points per (school_id, sensor_id)."""
    graph = Graph()
    for f in discover_ontology_files(ttl_path):
        graph.parse(str(f), format="turtle")
    ontology_version = _get_ontology_version(graph)

    grouped: dict[tuple[str, str], dict[str, Any]] = {}

    for row in graph.query(SPARQL_SENSOR_MAPPINGS):
        school_id = str(row.school_id)
        sensor_id = str(row.sensor_id)
        key = (school_id, sensor_id)
        point_uri = str(row.point_uri)
        point_class = _compact_brick_class(str(row.point_class))
        subsystem = str(row.subsystem) if row.subsystem else "power"
        bacnet_object_id = str(row.bacnet_object_id) if row.bacnet_object_id else None

        if key not in grouped:
            building_name = str(row.building_name)
            building_id = str(row.building_id) if row.building_id else building_name.replace(" ", "_")
            room_name = str(row.room_name)
            room_id = str(row.room_id) if row.room_id else room_name.replace(" ", "_")

            grouped[key] = {
                "school_id": school_id,
                "sensor_id": sensor_id,
                "ontology_version": ontology_version,
                "subsystem": subsystem,
                "bacnet_object_id": bacnet_object_id,
                "building_id": building_id,
                "building_name": building_name,
                "level": str(row.level) if row.level else "1",
                "room_id": room_id,
                "room_name": room_name,
                "panel_name": str(row.panel_name),
                "brick_site_uri": str(row.site_uri),
                "brick_building_uri": str(row.building_uri),
                "brick_floor_uri": str(row.floor_uri),
                "brick_room_uri": str(row.room_uri),
                "brick_equipment_uri": str(row.equipment_uri),
                "brick_equipment_class": _compact_brick_class(str(row.equipment_class)),
                "primary_point_uri": point_uri,
                "primary_point_class": point_class,
                "alarm_point_uri": None,
                "status_point_uri": None,
                "voltage_point_uri": None,
                "is_active": True,
            }

        entry = grouped[key]
        point_role = str(row.point_role).lower() if row.point_role else ""

        if point_role == "alarm" or "Alarm" in point_class:
            entry["alarm_point_uri"] = point_uri
        elif point_role == "status" or "Status" in point_class:
            entry["status_point_uri"] = point_uri
        elif point_role == "voltage" or "Voltage" in point_class or "Sensor" in point_class:
            entry["voltage_point_uri"] = point_uri

    return list(grouped.values())


def extract_kg_nodes_and_edges(ttl_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract canonical CDE Knowledge Graph nodes (Spatial, Asset, Telemetry) and edges from Brick TTL(s)."""
    graph = Graph()
    for f in discover_ontology_files(ttl_path):
        graph.parse(str(f), format="turtle")

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    for subj, _, obj in graph.triples((None, RDF.type, None)):
        type_str = str(obj)
        if not type_str.startswith(str(BRICK)):
            continue
        node_id = str(subj)
        local_type = type_str[len(str(BRICK)) :]

        if local_type in SPATIAL_TYPES:
            category = "Spatial"
        elif local_type in POINT_TYPES:
            category = "Telemetry"
        else:
            category = "Asset"

        label = next((str(lbl) for lbl in graph.objects(subj, RDFS.label)), node_id)
        props: dict[str, Any] = {}
        for pred, key_name in [
            (CDE.schoolId, "school_id"),
            (CDE.buildingId, "building_id"),
            (CDE.level, "level"),
            (CDE.roomId, "room_id"),
            (CDE.pointRole, "point_role"),
        ]:
            val = next((str(v) for v in graph.objects(subj, pred)), None)
            if val is not None:
                props[key_name] = val

        for ext_ref in graph.objects(subj, REF.hasExternalReference):
            ts_id = next((str(v) for v in graph.objects(ext_ref, REF.hasTimeseriesId)), None)
            if ts_id:
                props["sensor_id"] = ts_id

        nodes[node_id] = {
            "node_id": node_id,
            "entity_category": category,
            "entity_type": f"brick:{local_type}",
            "label": label,
            "properties": props,
        }

    for pred_uri, rel_name in RELATION_MAP.items():
        for subj, _, obj in graph.triples((None, URIRef(pred_uri), None)):
            src = str(subj)
            dst = str(obj)
            if src in nodes and dst in nodes:
                edges.append(
                    {
                        "source_id": src,
                        "relation_type": rel_name,
                        "target_id": dst,
                        "properties": {},
                    }
                )
                # Mirror Point -> Equipment as Equipment HAS_MEASUREMENT Point for KG traversal
                if rel_name == "IS_POINT_OF":
                    edges.append(
                        {
                            "source_id": dst,
                            "relation_type": "HAS_MEASUREMENT",
                            "target_id": src,
                            "properties": {},
                        }
                    )

    return list(nodes.values()), edges


def export_mappings_to_parquet(mappings: list[dict[str, Any]], output_path: Path) -> Path:
    """Write Brick dimensional mapping table to Parquet for DuckDB/Polars ETL joins."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    df = pl.DataFrame(mappings)
    df.write_parquet(output_path)
    return output_path


def sync_to_postgres(
    database_url: str,
    mappings: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> None:
    """Upsert ontology.brick_entity_mapping, kg.nodes, and kg.edges into PostgreSQL."""
    import psycopg

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            for m in mappings:
                cur.execute(
                    """
                    INSERT INTO ontology.brick_entity_mapping (
                        school_id, sensor_id, ontology_version,
                        subsystem, bacnet_object_id,
                        building_id, building_name, level, room_id, room_name, panel_name,
                        brick_site_uri, brick_building_uri, brick_floor_uri,
                        brick_room_uri, brick_equipment_uri, brick_equipment_class,
                        primary_point_uri, primary_point_class,
                        alarm_point_uri, status_point_uri, voltage_point_uri, is_active
                    ) VALUES (
                        %(school_id)s, %(sensor_id)s, %(ontology_version)s,
                        %(subsystem)s, %(bacnet_object_id)s,
                        %(building_id)s, %(building_name)s, %(level)s, %(room_id)s, %(room_name)s, %(panel_name)s,
                        %(brick_site_uri)s, %(brick_building_uri)s, %(brick_floor_uri)s,
                        %(brick_room_uri)s, %(brick_equipment_uri)s, %(brick_equipment_class)s,
                        %(primary_point_uri)s, %(primary_point_class)s,
                        %(alarm_point_uri)s, %(status_point_uri)s, %(voltage_point_uri)s, %(is_active)s
                    )
                    ON CONFLICT (school_id, sensor_id, ontology_version) DO UPDATE SET
                        subsystem = EXCLUDED.subsystem,
                        bacnet_object_id = EXCLUDED.bacnet_object_id,
                        building_id = EXCLUDED.building_id,
                        building_name = EXCLUDED.building_name,
                        level = EXCLUDED.level,
                        room_id = EXCLUDED.room_id,
                        room_name = EXCLUDED.room_name,
                        panel_name = EXCLUDED.panel_name,
                        brick_site_uri = EXCLUDED.brick_site_uri,
                        brick_building_uri = EXCLUDED.brick_building_uri,
                        brick_floor_uri = EXCLUDED.brick_floor_uri,
                        brick_room_uri = EXCLUDED.brick_room_uri,
                        brick_equipment_uri = EXCLUDED.brick_equipment_uri,
                        brick_equipment_class = EXCLUDED.brick_equipment_class,
                        primary_point_uri = EXCLUDED.primary_point_uri,
                        primary_point_class = EXCLUDED.primary_point_class,
                        alarm_point_uri = EXCLUDED.alarm_point_uri,
                        status_point_uri = EXCLUDED.status_point_uri,
                        voltage_point_uri = EXCLUDED.voltage_point_uri,
                        is_active = EXCLUDED.is_active,
                        updated_at = NOW()
                    """,
                    m,
                )

            for n in nodes:
                cur.execute(
                    """
                    INSERT INTO kg.nodes (node_id, entity_category, entity_type, label, properties)
                    VALUES (%s, %s, %s, %s, %s::jsonb)
                    ON CONFLICT (node_id) DO UPDATE SET
                        entity_category = EXCLUDED.entity_category,
                        entity_type = EXCLUDED.entity_type,
                        label = EXCLUDED.label,
                        properties = EXCLUDED.properties,
                        updated_at = NOW()
                    """,
                    (
                        n["node_id"],
                        n["entity_category"],
                        n["entity_type"],
                        n["label"],
                        json.dumps(n["properties"]),
                    ),
                )

            for e in edges:
                cur.execute(
                    """
                    INSERT INTO kg.edges (source_id, relation_type, target_id, properties)
                    VALUES (%s, %s, %s, %s::jsonb)
                    ON CONFLICT (source_id, relation_type, target_id) DO UPDATE SET
                        properties = EXCLUDED.properties,
                        updated_at = NOW()
                    """,
                    (
                        e["source_id"],
                        e["relation_type"],
                        e["target_id"],
                        json.dumps(e["properties"]),
                    ),
                )
        conn.commit()


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Brick .ttl to Parquet, Postgres ontology, and KG.")
    base_dir = Path(__file__).resolve().parents[1]
    parser.add_argument(
        "--ttl",
        default=str(base_dir / "ontology"),
        help="Path to a Brick .ttl ontology file or directory of .ttl files.",
    )
    parser.add_argument(
        "--parquet-out",
        default=str(base_dir / ".lake" / "lake-curated" / "building" / "dim_brick_entities.parquet"),
        help="Path to write Silver Brick dimension Parquet.",
    )
    parser.add_argument(
        "--postgres",
        action="store_true",
        help="Upsert into PostgreSQL using DATABASE_URL env var.",
    )
    parser.add_argument(
        "--minio",
        action="store_true",
        help="Upload dim_brick_entities.parquet directly to MinIO s3://lake-curated/building/.",
    )
    args = parser.parse_args()

    ttl_path = Path(args.ttl)
    mappings = extract_brick_mappings(ttl_path)
    nodes, edges = extract_kg_nodes_and_edges(ttl_path)
    parquet_path = export_mappings_to_parquet(mappings, Path(args.parquet_out))

    print(f"Extracted {len(mappings)} sensor mapping(s), {len(nodes)} KG node(s), {len(edges)} KG edge(s).")
    print(f"Exported Brick dimension Parquet: {parquet_path}")

    if args.minio or os.environ.get("MINIO_ENABLED", "").lower() == "true":
        sys.path.insert(0, str(base_dir))
        from etl.lake_io import LakeIO

        lake = LakeIO(
            minio_enabled=True,
            endpoint=os.environ.get("MINIO_ENDPOINT", "http://localhost:9000"),
            access_key=os.environ.get("MINIO_ACCESS_KEY", "cdeadmin"),
            secret_key=os.environ.get("MINIO_SECRET_KEY", "cdepassword123"),
        )
        bucket = os.environ.get("MINIO_BUCKET_CURATED", "lake-curated")
        uri = lake.write_parquet(pl.DataFrame(mappings), bucket, "building/dim_brick_entities.parquet")
        print(f"Uploaded Brick dimension Parquet to MinIO: {uri}")

    if args.postgres:
        db_url = os.environ.get("DATABASE_URL")
        if not db_url:
            print("ERROR: DATABASE_URL must be set when using --postgres", file=sys.stderr)
            return 1
        sync_to_postgres(db_url, mappings, nodes, edges)
        print("Synced ontology.brick_entity_mapping, kg.nodes, and kg.edges to PostgreSQL.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
