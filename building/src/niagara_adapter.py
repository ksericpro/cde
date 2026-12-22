"""Niagara Power & Fire Monitoring Adapter (MoE Boys & Girls Schools).

Handles 10-second stateful Niagara snapshots with:
  - Fail-safe normalization of all 8 points (6 electrical phases + 2 fire alarm points)
  - Change-of-Value (COV) filtering so steady-state 10s ticks only update `last_heartbeat_at`
    instead of flooding Bronze/Silver/Gold/iMOPS with duplicate rows
  - Automatic staleness / offline watchdog (`SENSOR_OFFLINE` when heartbeat exceeds threshold)
  - Dual-mode Digital Twin publishing:
      * Retained school snapshot -> `schools/{school_id}/power/status` (QoS 1, retain=True)
      * Per-point COV CloudEvent -> `schools/{school_id}/power/{sensor_id}/events` (QoS 1)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from src.config import Settings
from src.enrichment_worker import EnrichmentWorker
from src.models import (
    AlertType,
    CloudEventPower,
    EventLocation,
    NiagaraAlarmRecord,
    NiagaraIngestResponse,
    NiagaraIngestSchoolResult,
    PowerEventData,
    PowerStatus,
    SchoolPointStatus,
    SchoolPowerStatusResponse,
)
from src.storage import MemoryStore, PostgresStore

logger = logging.getLogger("cde.building.niagara")


@dataclass(frozen=True)
class SchoolDef:
    school_id: str
    school_name: str
    vendor_key: str
    sensor_prefix: str


@dataclass(frozen=True)
class PointSpec:
    field_name: str
    sensor_suffix: str
    subsystem: str
    panel_name: str
    healthy_values: frozenset[str]
    fault_alert: AlertType
    normal_alert: AlertType
    fault_severity: str
    is_fire_point: bool = False


SCHOOL_REGISTRY: dict[str, SchoolDef] = {
    "MOE_BOYS_SCHOOL": SchoolDef(
        school_id="MOE_BOYS_SCHOOL",
        school_name="Boys School",
        vendor_key="Boys_School",
        sensor_prefix="MOE-BOYS",
    ),
    "MOE_GIRLS_SCHOOL": SchoolDef(
        school_id="MOE_GIRLS_SCHOOL",
        school_name="Girls School",
        vendor_key="Girls_School",
        sensor_prefix="MOE-GIRLS",
    ),
}

SCHOOL_ALIASES: dict[str, str] = {
    "boys_school": "MOE_BOYS_SCHOOL",
    "boys school": "MOE_BOYS_SCHOOL",
    "moe_boys_school": "MOE_BOYS_SCHOOL",
    "boys": "MOE_BOYS_SCHOOL",
    "girls_school": "MOE_GIRLS_SCHOOL",
    "girls school": "MOE_GIRLS_SCHOOL",
    "moe_girls_school": "MOE_GIRLS_SCHOOL",
    "girls": "MOE_GIRLS_SCHOOL",
}

NIAGARA_POINT_SPECS: tuple[PointSpec, ...] = (
    PointSpec(
        field_name="Main_SCECO_Input_L1",
        sensor_suffix="SCECO-L1",
        subsystem="niagara_power",
        panel_name="Main SCECO Incomer",
        healthy_values=frozenset({"phase available", "available", "normal", "on", "ok"}),
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="HIGH",
    ),
    PointSpec(
        field_name="Main_SCECO_Input_L2",
        sensor_suffix="SCECO-L2",
        subsystem="niagara_power",
        panel_name="Main SCECO Incomer",
        healthy_values=frozenset({"phase available", "available", "normal", "on", "ok"}),
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="HIGH",
    ),
    PointSpec(
        field_name="Main_SCECO_Input_L3",
        sensor_suffix="SCECO-L3",
        subsystem="niagara_power",
        panel_name="Main SCECO Incomer",
        healthy_values=frozenset({"phase available", "available", "normal", "on", "ok"}),
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="HIGH",
    ),
    PointSpec(
        field_name="UPS_Output_L1",
        sensor_suffix="UPS-L1",
        subsystem="niagara_power",
        panel_name="Main UPS",
        healthy_values=frozenset({"phase available", "available", "normal", "on", "ok"}),
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="CRITICAL",
    ),
    PointSpec(
        field_name="UPS_Output_L2",
        sensor_suffix="UPS-L2",
        subsystem="niagara_power",
        panel_name="Main UPS",
        healthy_values=frozenset({"phase available", "available", "normal", "on", "ok"}),
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="CRITICAL",
    ),
    PointSpec(
        field_name="UPS_Output_L3",
        sensor_suffix="UPS-L3",
        subsystem="niagara_power",
        panel_name="Main UPS",
        healthy_values=frozenset({"phase available", "available", "normal", "on", "ok"}),
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="CRITICAL",
    ),
    PointSpec(
        field_name="Fire_Alarm_Status",
        sensor_suffix="FACP-ALARM",
        subsystem="niagara_fire",
        panel_name="Fire Alarm Panel",
        healthy_values=frozenset({"normal", "ok", "clear", "idle"}),
        fault_alert=AlertType.FIRE_ALARM,
        normal_alert=AlertType.FIRE_NORMAL,
        fault_severity="CRITICAL",
        is_fire_point=True,
    ),
    PointSpec(
        field_name="Fire_Alarm_Panel_Power_Status",
        sensor_suffix="FACP-POWER",
        subsystem="niagara_fire",
        panel_name="Fire Alarm Panel",
        healthy_values=frozenset({"power available", "available", "normal", "on", "ok"}),
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="CRITICAL",
    ),
)

POINT_SPECS_BY_FIELD: dict[str, PointSpec] = {spec.field_name: spec for spec in NIAGARA_POINT_SPECS}
UNKNOWN_STRINGS: frozenset[str] = frozenset({"", "unknown", "offline", "comm fail", "comm_fail", "n/a", "null", "none"})
METADATA_FIELDS: frozenset[str] = frozenset({"timestamp", "simulated", "school_id", "school_name", "sendtime", "sent_at"})
DYNAMIC_POWER_HEALTHY: frozenset[str] = frozenset(
    {"phase available", "power available", "available", "normal", "on", "ok", "healthy", "standby", "ready"}
)
DYNAMIC_FIRE_HEALTHY: frozenset[str] = frozenset({"normal", "ok", "clear", "idle"})
DYNAMIC_SENSOR_MARKER = "-EXT-"


def _normalize_field_key(name: str) -> str:
    """Normalize field names for case/space/hyphen-insensitive core contract lookup."""
    return re.sub(r"[\s\-_]+", "_", name.strip()).strip("_").lower()


POINT_SPECS_BY_NORMALIZED: dict[str, PointSpec] = {
    _normalize_field_key(spec.field_name): spec for spec in NIAGARA_POINT_SPECS
}


def build_dynamic_point_spec(field_name: str) -> PointSpec:
    """Create a PointSpec on the fly for any custom vendor field outside the 8 core points."""
    clean_name = field_name.strip()
    slug = re.sub(r"[^A-Za-z0-9]+", "-", clean_name).strip("-").upper()
    if not slug:
        slug = hashlib.sha1(clean_name.encode("utf-8")).hexdigest()[:8].upper()
    # Keep sensor_id well within VARCHAR(128)
    suffix = f"EXT-{slug[:96]}"
    lowered = clean_name.lower()
    is_fire = any(tok in lowered for tok in ("fire", "smoke", "facp"))
    if is_fire:
        return PointSpec(
            field_name=clean_name,
            sensor_suffix=suffix,
            subsystem="niagara_fire",
            panel_name=clean_name,
            healthy_values=DYNAMIC_FIRE_HEALTHY,
            fault_alert=AlertType.FIRE_ALARM,
            normal_alert=AlertType.FIRE_NORMAL,
            fault_severity="CRITICAL",
            is_fire_point=True,
        )
    return PointSpec(
        field_name=clean_name,
        sensor_suffix=suffix,
        subsystem="niagara_power",
        panel_name=clean_name,
        healthy_values=DYNAMIC_POWER_HEALTHY,
        fault_alert=AlertType.POWER_LOSS,
        normal_alert=AlertType.POWER_RESTORED,
        fault_severity="HIGH",
        is_fire_point=False,
    )


def resolve_point_spec(field_name: str) -> tuple[PointSpec, bool]:
    """Resolve (PointSpec, is_dynamic) matching core 8 points case-insensitively or building dynamically."""
    exact = POINT_SPECS_BY_FIELD.get(field_name)
    if exact is not None:
        return exact, False
    norm = POINT_SPECS_BY_NORMALIZED.get(_normalize_field_key(field_name))
    if norm is not None:
        return norm, False
    return build_dynamic_point_spec(field_name), True


def build_dynamic_brick_mapping(
    school: SchoolDef,
    spec: PointSpec,
    sensor_id: str,
    ontology_version: str,
) -> dict[str, Any]:
    """Synthesize a deterministic Brick fallback mapping so dynamic vendor fields persist to Silver/Gold."""
    uri_slug = re.sub(r"[^A-Za-z0-9_]+", "_", spec.field_name).strip("_") or "Custom_Point"
    equip_class = "brick:Fire_Safety_System" if spec.is_fire_point else "brick:Electrical_Equipment"
    return {
        "school_id": school.school_id,
        "sensor_id": sensor_id,
        "subsystem": spec.subsystem,
        "building_id": f"{school.school_id}_MAIN",
        "building_name": f"{school.school_name} Main Building",
        "level": "1",
        "room_id": "MAIN_ELECTRICAL_ROOM",
        "room_name": "Main Electrical Room",
        "panel_name": spec.field_name,
        "brick_site_uri": f"urn:brick:site:{school.school_id}",
        "brick_building_uri": f"urn:brick:site:{school.school_id}:building:Main_Building",
        "brick_floor_uri": f"urn:brick:site:{school.school_id}:floor:L1",
        "brick_room_uri": f"urn:brick:site:{school.school_id}:room:Main_Electrical_Room",
        "brick_equipment_uri": f"urn:brick:site:{school.school_id}:equip:{uri_slug}",
        "brick_equipment_class": equip_class,
        "alarm_point_uri": f"urn:brick:site:{school.school_id}:point:{sensor_id}_Alarm",
        "status_point_uri": f"urn:brick:site:{school.school_id}:point:{sensor_id}_Status",
        "voltage_point_uri": None,
        "primary_point_uri": f"urn:brick:site:{school.school_id}:point:{sensor_id}_Status",
        "ontology_version": ontology_version,
    }


def _flatten_status_fields(status_obj: dict[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    """Extract scalar (field_name, value) pairs from a Niagara status object (flattens nested dicts)."""
    items: list[tuple[str, Any]] = []
    for raw_key, raw_val in status_obj.items():
        key_str = str(raw_key).strip()
        if not key_str:
            continue
        if not prefix and key_str.lower() in METADATA_FIELDS:
            continue
        full_key = f"{prefix}_{key_str}" if prefix else key_str
        if isinstance(raw_val, dict):
            items.extend(_flatten_status_fields(raw_val, prefix=full_key))
        elif isinstance(raw_val, list):
            items.append((full_key, json.dumps(raw_val, separators=(",", ":"))))
        else:
            items.append((full_key, raw_val))
    return items


POINT_UI_META: dict[str, tuple[str, str, str, str, str]] = {
    # field_name -> (point_label, panel_group, alert_category, location, short_label)
    "Main_SCECO_Input_L1": ("Mains (SCECO) L1", "mains", "MAINS_POWER_LOSS", "GF electrical and server room", "L1"),
    "Main_SCECO_Input_L2": ("Mains (SCECO) L2", "mains", "MAINS_POWER_LOSS", "GF electrical and server room", "L2"),
    "Main_SCECO_Input_L3": ("Mains (SCECO) L3", "mains", "MAINS_POWER_LOSS", "GF electrical and server room", "L3"),
    "UPS_Output_L1": ("UPS output L1", "ups_output", "UPS_OUTPUT_LOSS", "GF electrical and server room", "L1"),
    "UPS_Output_L2": ("UPS output L2", "ups_output", "UPS_OUTPUT_LOSS", "GF electrical and server room", "L2"),
    "UPS_Output_L3": ("UPS output L3", "ups_output", "UPS_OUTPUT_LOSS", "GF electrical and server room", "L3"),
    "Fire_Alarm_Status": ("Fire alarm panel state", "fire_alarm_panel", "FIRE_ALARM", "Fire alarm panel", "FA"),
    "Fire_Alarm_Panel_Power_Status": ("Fire alarm panel power", "fire_alarm_panel", "FACP_POWER_LOSS", "Fire alarm panel", "PWR"),
}

PANEL_GROUP_SOURCES: dict[str, set[str]] = {
    "mains": {"Main_SCECO_Input_L1", "Main_SCECO_Input_L2", "Main_SCECO_Input_L3"},
    "ups_output": {"UPS_Output_L1", "UPS_Output_L2", "UPS_Output_L3"},
    "fire_alarm_panel": {"Fire_Alarm_Status", "Fire_Alarm_Panel_Power_Status"},
}


def classify_niagara_point(source_name: str) -> tuple[str, str, str, str, str]:
    """Return (point_label, panel_group, alert_category, location, short_label) for a Niagara source point."""
    spec, _ = resolve_point_spec(source_name)
    meta = POINT_UI_META.get(spec.field_name)
    if meta is not None:
        return meta
    label = spec.field_name.replace("_", " ")
    if spec.is_fire_point:
        return (label, "fire_alarm_panel", "FIRE_ALARM", "Fire alarm panel", "FA")
    return (label, "other", "CUSTOM", "GF electrical and server room", "PT")


def _summarize_phase_panel(
    keys: list[str],
    points: dict[str, SchoolPointStatus],
    *,
    title: str,
    is_stale: bool,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    lost_phases: list[str] = []
    unknown_phases: list[str] = []
    for k in keys:
        pt = points.get(k)
        label, _, _, _, short_lbl = classify_niagara_point(k)
        st = pt.status if pt else "UNKNOWN"
        raw_val = pt.raw if pt else None
        if st == "OFF":
            lost_phases.append(short_lbl)
        elif st == "UNKNOWN":
            unknown_phases.append(short_lbl)
        items.append(
            {
                "key": k,
                "label": label,
                "short_label": short_lbl,
                "status": st,
                "raw": raw_val,
                "since": pt.last_event_time if pt else None,
                "severity": pt.severity if pt else "HIGH",
                "active_alarm_uuid": pt.active_alarm_uuid if pt else None,
            }
        )
    if is_stale or (len(unknown_phases) == len(keys)):
        summary = "Offline / Unknown"
        state = "OFFLINE"
    elif lost_phases:
        summary = f"Phase Loss {', '.join(lost_phases)}"
        state = "FAULT"
    elif unknown_phases:
        summary = f"Unknown {', '.join(unknown_phases)}"
        state = "WARNING"
    else:
        summary = "Phase Available"
        state = "NORMAL"
    return {"title": title, "state": state, "summary": summary, "points": items}


def build_school_panels(
    points: dict[str, SchoolPointStatus],
    *,
    is_stale: bool,
) -> dict[str, Any]:
    mains = _summarize_phase_panel(
        ["Main_SCECO_Input_L1", "Main_SCECO_Input_L2", "Main_SCECO_Input_L3"],
        points,
        title="MAINS (SCECO)",
        is_stale=is_stale,
    )
    ups = _summarize_phase_panel(
        ["UPS_Output_L1", "UPS_Output_L2", "UPS_Output_L3"],
        points,
        title="UPS OUTPUT",
        is_stale=is_stale,
    )
    fa_pt = points.get("Fire_Alarm_Status")
    pwr_pt = points.get("Fire_Alarm_Panel_Power_Status")
    fa_status = fa_pt.status if fa_pt else "UNKNOWN"
    pwr_status = pwr_pt.status if pwr_pt else "UNKNOWN"
    if is_stale and fa_status == "UNKNOWN" and pwr_status == "UNKNOWN":
        facp_state = "OFFLINE"
        facp_summary = "Offline / Unknown"
    elif fa_status == "ALARM":
        facp_state = "CRITICAL"
        facp_summary = "In Fire"
    elif pwr_status == "OFF":
        facp_state = "WARNING"
        facp_summary = "Power Loss"
    elif fa_status == "NORMAL" and pwr_status == "ON":
        facp_state = "NORMAL"
        facp_summary = "Normal"
    else:
        facp_state = "WARNING"
        facp_summary = fa_pt.raw if (fa_pt and fa_pt.raw) else "Unknown"

    fire_panel = {
        "title": "FIRE ALARM PANEL",
        "state": facp_state,
        "summary": facp_summary,
        "scope_note": "Panel-to-panel single point (does not identify detector or zone).",
        "points": [
            {
                "key": "Fire_Alarm_Status",
                "label": "Panel state",
                "short_label": "FA",
                "status": fa_status,
                "raw": fa_pt.raw if fa_pt else None,
                "since": fa_pt.last_event_time if fa_pt else None,
                "severity": fa_pt.severity if fa_pt else "HIGH",
                "active_alarm_uuid": fa_pt.active_alarm_uuid if fa_pt else None,
            },
            {
                "key": "Fire_Alarm_Panel_Power_Status",
                "label": "Panel power",
                "short_label": "PWR",
                "status": pwr_status,
                "raw": pwr_pt.raw if pwr_pt else None,
                "since": pwr_pt.last_event_time if pwr_pt else None,
                "severity": pwr_pt.severity if pwr_pt else "HIGH",
                "active_alarm_uuid": pwr_pt.active_alarm_uuid if pwr_pt else None,
            },
        ],
    }
    return {"mains": mains, "ups_output": ups, "fire_alarm_panel": fire_panel}


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_utc_ms(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.microsecond:
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc_dt.microsecond // 1000:03d}Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    s = str(val).strip()
    if not s:
        return None
    # Handle ISO-8601 and Niagara Java format e.g. "2026-12-13 21:05:04.648+0300"
    iso_candidate = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f%z",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def parse_niagara_raw_body(raw_body: bytes | str) -> list[dict[str, Any]]:
    """Parse 1 or more JSON objects from a raw HTTP body.

    Supports:
      - Standard single JSON object `{...}`
      - Concatenated dual-JSON stream `{...}{...}` (Niagara Format 4 Combined)
      - NDJSON `{...}\\n{...}`
      - JSON array `[{...}, {...}]`
    """
    text = raw_body.decode("utf-8-sig") if isinstance(raw_body, (bytes, bytearray)) else str(raw_body)
    text = text.strip()
    if not text:
        raise ValueError("Empty Niagara request body.")

    decoder = json.JSONDecoder()
    idx = 0
    length = len(text)
    objects: list[dict[str, Any]] = []

    while idx < length:
        while idx < length and text[idx].isspace():
            idx += 1
        if idx >= length:
            break
        try:
            parsed, end_idx = decoder.raw_decode(text, idx)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in Niagara payload at position {idx}: {exc.msg}") from exc
        if isinstance(parsed, dict):
            objects.append(parsed)
        elif isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict):
                    objects.append(item)
        else:
            raise ValueError("Expected JSON object(s) in Niagara payload.")
        idx = end_idx

    if not objects:
        raise ValueError("Niagara payload contained no JSON objects.")
    return objects


def _alarm_key_map(obj: dict[str, Any]) -> dict[str, Any]:
    return {_normalize_field_key(str(k)): v for k, v in obj.items()}


def is_niagara_alarm_object(obj: dict[str, Any]) -> bool:
    """Return True if a JSON object matches Niagara's 10-field Alarm Record schema."""
    km = _alarm_key_map(obj)
    return "uuid" in km and any(k in km for k in ("source_name", "alarm_message", "source_state"))


def _parse_bool(val: Any, default: bool = True) -> bool:
    if isinstance(val, bool):
        return val
    if val is None or val == "":
        return default
    return str(val).strip().lower() in ("true", "1", "yes", "y")


def _default_raw_value_for_alarm(spec: PointSpec, is_normal: bool, alarm_message: str) -> str:
    if is_normal:
        if spec.is_fire_point:
            return "Normal"
        if spec.field_name == "Fire_Alarm_Panel_Power_Status":
            return "Power Available"
        return "Phase Available"
    if spec.is_fire_point:
        return "In Fire"
    if spec.field_name == "Fire_Alarm_Panel_Power_Status":
        return "Power Loss"
    if spec.field_name.startswith(("Main_SCECO_", "UPS_Output_")):
        return "Phase Loss"
    return alarm_message or "Fault"


def resolve_school_def(identifier: str) -> SchoolDef | None:
    norm = identifier.strip().lower()
    canonical = SCHOOL_ALIASES.get(norm)
    if canonical:
        return SCHOOL_REGISTRY[canonical]
    return SCHOOL_REGISTRY.get(identifier.strip().upper())


def sensor_id_for(school: SchoolDef, spec: PointSpec) -> str:
    return f"{school.sensor_prefix}-{spec.sensor_suffix}"


def normalize_point_value(spec: PointSpec, raw_value: Any) -> tuple[PowerStatus, AlertType, str, str, str | None]:
    """Fail-safe normalization of a raw Niagara string value.

    Returns:
        (power_status_enum, alert_type_enum, severity, dt_display_status, raw_str)
    """
    if raw_value is None:
        return PowerStatus.UNKNOWN, AlertType.SENSOR_OFFLINE, "HIGH", "UNKNOWN", None

    raw_str = str(raw_value).strip()
    lowered = raw_str.lower()

    if lowered in UNKNOWN_STRINGS:
        return PowerStatus.UNKNOWN, AlertType.SENSOR_OFFLINE, "HIGH", "UNKNOWN", raw_str or None

    if lowered in spec.healthy_values:
        dt_status = "NORMAL" if spec.is_fire_point else "ON"
        return PowerStatus.ON, spec.normal_alert, "INFO", dt_status, raw_str

    # Fail-safe: any unexpected non-healthy string is treated as a fault/alarm
    dt_status = "ALARM" if spec.is_fire_point else "OFF"
    return PowerStatus.OFF, spec.fault_alert, spec.fault_severity, dt_status, raw_str


def _dt_status_from_stored(spec: PointSpec, power_status: str) -> str:
    ps = str(power_status).upper()
    if ps == "UNKNOWN":
        return "UNKNOWN"
    if spec.is_fire_point:
        return "NORMAL" if ps == "ON" else "ALARM"
    return ps


def compute_derived_school_state(
    points: dict[str, SchoolPointStatus],
    *,
    is_stale: bool,
) -> tuple[str, str, bool]:
    """Compute (overall_status, power_mode, fire_alarm_active) from normalized points."""
    fire_alarm_active = any(
        pt.subsystem == "niagara_fire" and pt.status == "ALARM"
        for pt in points.values()
    )

    if is_stale or not points:
        return "OFFLINE", "UNKNOWN", fire_alarm_active

    sceco_statuses = [
        points[k].status
        for k in ("Main_SCECO_Input_L1", "Main_SCECO_Input_L2", "Main_SCECO_Input_L3")
        if k in points
    ]
    ups_statuses = [
        points[k].status
        for k in ("UPS_Output_L1", "UPS_Output_L2", "UPS_Output_L3")
        if k in points
    ]
    facp_power = points.get("Fire_Alarm_Panel_Power_Status")
    extra_fault = any(
        name not in POINT_SPECS_BY_FIELD and pt.status in ("OFF", "ALARM")
        for name, pt in points.items()
    )

    if not sceco_statuses and not ups_statuses:
        power_mode = "UNKNOWN"
    elif ups_statuses and all(s == "OFF" for s in ups_statuses):
        power_mode = "POWER_OUTAGE"
    elif any(s == "OFF" for s in ups_statuses):
        power_mode = "UPS_DEGRADED"
    elif any(s == "OFF" for s in sceco_statuses) and ups_statuses and all(s == "ON" for s in ups_statuses):
        power_mode = "ON_UPS_BATTERY"
    elif all(s == "ON" for s in sceco_statuses) and all(s == "ON" for s in ups_statuses):
        power_mode = "MAINS"
    else:
        power_mode = "UNKNOWN"

    if fire_alarm_active or power_mode in ("POWER_OUTAGE", "UPS_DEGRADED") or (
        facp_power is not None and facp_power.status == "OFF"
    ):
        overall_status = "CRITICAL"
    elif (
        power_mode == "ON_UPS_BATTERY"
        or extra_fault
        or (facp_power is not None and facp_power.status != "ON")
        or any(p.status == "UNKNOWN" for p in points.values())
    ):
        overall_status = "WARNING"
    else:
        overall_status = "NORMAL"

    return overall_status, power_mode, fire_alarm_active


class MqttPublisher:
    """Non-blocking Mosquitto MQTT publisher with in-memory capture for tests & diagnostics."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.published_messages: list[dict[str, Any]] = []

    async def publish(
        self,
        topic: str,
        payload: dict[str, Any],
        *,
        qos: int = 1,
        retain: bool = False,
    ) -> bool:
        encoded = json.dumps(payload, separators=(",", ":"), default=str)
        self.published_messages.append(
            {
                "topic": topic,
                "payload": payload,
                "qos": qos,
                "retain": retain,
                "published_at": _iso_utc(datetime.now(timezone.utc)),
            }
        )

        if not self.settings.mqtt_publish_enabled:
            return False

        import aiomqtt

        username = self.settings.mqtt_pub_username or self.settings.mqtt_username
        password = self.settings.mqtt_pub_password or self.settings.mqtt_password
        try:
            async with aiomqtt.Client(
                hostname=self.settings.mqtt_host,
                port=self.settings.mqtt_port,
                username=username,
                password=password,
                timeout=3.0,
            ) as client:
                await client.publish(topic, payload=encoded, qos=qos, retain=retain)
            logger.info("Published MQTT message to %s (qos=%s, retain=%s)", topic, qos, retain)
            return True
        except Exception as exc:
            logger.warning("MQTT publish failed for topic %s: %s", topic, exc)
            return False


class NiagaraService:
    """Stateful Niagara ingestion, COV deduplication, staleness watchdog & DT delivery engine."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: MemoryStore | PostgresStore,
        worker: EnrichmentWorker,
        mqtt_publisher: MqttPublisher | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.worker = worker
        self.mqtt = mqtt_publisher or MqttPublisher(settings)
        # In-memory cache of last normalized signature per (school_id, field_name)
        self._last_point_state: dict[str, dict[str, tuple[str, str, str | None]]] = {}
        self._dynamic_specs: dict[str, dict[str, PointSpec]] = {}
        self._last_heartbeat: dict[str, datetime] = {}
        self._last_state_change: dict[str, datetime] = {}
        self._stale_schools: set[str] = set()
        self._transition_seq: int = 0

    def _hydrate_school_cache(self, school: SchoolDef) -> None:
        if school.school_id in self._last_point_state:
            return
        rows = self.store.list_latest_statuses_by_school(school.school_id)
        if not rows:
            return
        by_sensor = {r["sensor_id"]: r for r in rows}
        state_map: dict[str, tuple[str, str, str | None]] = {}
        dyn_map = self._dynamic_specs.setdefault(school.school_id, {})
        latest_hb: datetime | None = None
        latest_ev: datetime | None = None
        core_sids: set[str] = set()

        for spec in NIAGARA_POINT_SPECS:
            sid = sensor_id_for(school, spec)
            core_sids.add(sid)
            rec = by_sensor.get(sid)
            if not rec:
                continue
            state_map[spec.field_name] = (
                str(rec["power_status"]),
                str(rec["alert_type"]),
                rec.get("vendor_raw_value"),
            )
            hb = _parse_dt(rec.get("last_heartbeat_at") or rec.get("last_event_time"))
            ev = _parse_dt(rec.get("last_event_time"))
            if hb and (latest_hb is None or hb > latest_hb):
                latest_hb = hb
            if ev and (latest_ev is None or ev > latest_ev):
                latest_ev = ev

        dyn_prefix = f"{school.sensor_prefix}{DYNAMIC_SENSOR_MARKER}"
        for sid, rec in by_sensor.items():
            if sid in core_sids or not sid.startswith(dyn_prefix):
                continue
            field_name = str(rec.get("panel_name") or sid[len(dyn_prefix):]).strip()
            spec = build_dynamic_point_spec(field_name)
            dyn_map[spec.field_name] = spec
            state_map[spec.field_name] = (
                str(rec["power_status"]),
                str(rec["alert_type"]),
                rec.get("vendor_raw_value"),
            )
            hb = _parse_dt(rec.get("last_heartbeat_at") or rec.get("last_event_time"))
            ev = _parse_dt(rec.get("last_event_time"))
            if hb and (latest_hb is None or hb > latest_hb):
                latest_hb = hb
            if ev and (latest_ev is None or ev > latest_ev):
                latest_ev = ev

        if state_map:
            self._last_point_state[school.school_id] = state_map
        if latest_hb:
            self._last_heartbeat[school.school_id] = latest_hb
        if latest_ev:
            self._last_state_change[school.school_id] = latest_ev

    def _extract_school_blocks(
        self,
        payload: dict[str, Any],
        school_override: str | None = None,
    ) -> list[tuple[SchoolDef, dict[str, Any]]]:
        """Extract [(SchoolDef, system_status_dict), ...] from vendor JSON."""
        blocks: list[tuple[SchoolDef, dict[str, Any]]] = []

        if school_override is not None:
            school = resolve_school_def(school_override)
            if school is None:
                raise ValueError(f"Unknown Niagara school identifier '{school_override}'.")
            inner = payload.get(school.vendor_key, payload)
            if isinstance(inner, dict):
                status_obj = inner.get("System Status") or inner.get("system_status") or inner
                if isinstance(status_obj, dict):
                    blocks.append((school, status_obj))
            if not blocks:
                raise ValueError("Payload must contain a 'System Status' JSON object.")
            return blocks

        for top_key, top_val in payload.items():
            school = resolve_school_def(top_key)
            if school is None or not isinstance(top_val, dict):
                continue
            status_obj = top_val.get("System Status") or top_val.get("system_status") or top_val
            if isinstance(status_obj, dict):
                blocks.append((school, status_obj))

        if not blocks:
            raise ValueError(
                "Unsupported Niagara payload: expected top-level key 'Boys_School' or 'Girls_School' "
                "containing a 'System Status' object."
            )
        return blocks

    def _serialize_alarm_row(
        self,
        row: dict[str, Any],
        *,
        deduplicated: bool = False,
        mqtt_published_topics: list[str] | None = None,
    ) -> NiagaraAlarmRecord:
        src_name = str(row["source_name"])
        pt_label, panel_grp, alert_cat, location, _ = classify_niagara_point(src_name)
        sev_str = str(row.get("alarm_severity") or "Critical")
        priority = "P1" if sev_str.lower() in ("critical", "high") else "P2"
        return NiagaraAlarmRecord(
            uuid=str(row["alarm_uuid"]),
            school_id=str(row["school_id"]),
            school_name=str(row["school_name"]),
            sensor_id=str(row["sensor_id"]),
            subsystem=str(row.get("subsystem") or "niagara_power"),
            source_name=src_name,
            point_label=pt_label,
            panel_group=panel_grp,  # type: ignore[arg-type]
            alert_category=alert_cat,  # type: ignore[arg-type]
            priority=priority,
            detected_by="Niagara",
            location=location,
            lifecycle_status="CLEARED" if str(row.get("lifecycle_status")).upper() == "CLEARED" else "ACTIVE",
            source_state=str(row["source_state"]),
            alarm_severity=sev_str,
            alarm_message=str(row["alarm_message"]),
            raised_message=row.get("raised_message"),
            cleared_message=row.get("cleared_message"),
            timestamp=_iso_utc_ms(_parse_dt(row["raised_time"])) or "",
            normal_time=_iso_utc_ms(_parse_dt(row.get("normal_time"))),
            duration_seconds=(
                float(row["duration_seconds"]) if row.get("duration_seconds") is not None else None
            ),
            ack_state=str(row.get("ack_state") or "Unacked"),
            ack_required=bool(row.get("ack_required", True)),
            ack_time=_iso_utc_ms(_parse_dt(row.get("ack_time"))),
            brick_equipment_uri=row.get("brick_equipment_uri"),
            brick_point_uri=row.get("brick_point_uri"),
            simulated=bool(row.get("is_simulated", False)),
            transition_count=int(row.get("transition_count", 1)),
            deduplicated=deduplicated,
            mqtt_published_topics=list(mqtt_published_topics or []),
        )

    async def _ingest_alarm_object(
        self,
        raw_alarm: dict[str, Any],
        *,
        school: SchoolDef,
        simulated: bool,
        received_at: datetime,
    ) -> tuple[NiagaraAlarmRecord, PointSpec, str]:
        km = _alarm_key_map(raw_alarm)
        alarm_uuid = str(km.get("uuid") or "").strip()
        if not alarm_uuid:
            raise ValueError("Niagara alarm record must include a non-empty 'uuid'.")

        raw_source_name = str(km.get("source_name") or "").strip()
        if not raw_source_name:
            raise ValueError("Niagara alarm record must include 'source Name'.")

        spec, is_dynamic = resolve_point_spec(raw_source_name)
        sid = sensor_id_for(school, spec)
        if is_dynamic:
            self._dynamic_specs.setdefault(school.school_id, {})[spec.field_name] = spec

        source_state = str(km.get("source_state") or "Offnormal").strip() or "Offnormal"
        alarm_severity = str(km.get("alarm_severity") or spec.fault_severity.title()).strip() or "Critical"
        alarm_message = str(km.get("alarm_message") or f"{spec.field_name}: {source_state}").strip()
        ack_state = str(km.get("ack_state") or "Unacked").strip() or "Unacked"
        ack_required = _parse_bool(km.get("ack_required"), default=True)

        raised_dt = _parse_dt(km.get("timestamp")) or received_at
        normal_time_raw = str(km.get("normal_time") or "").strip()
        normal_dt = _parse_dt(normal_time_raw) if normal_time_raw else None
        ack_time_raw = str(km.get("ack_time") or "").strip()
        ack_dt = _parse_dt(ack_time_raw) if ack_time_raw else None

        is_normal = source_state.lower() in ("normal", "ok", "clear", "cleared") or normal_dt is not None
        lifecycle_status = "CLEARED" if is_normal else "ACTIVE"
        duration_seconds: float | None = None
        if normal_dt is not None:
            duration_seconds = round(max(0.0, (normal_dt - raised_dt).total_seconds()), 2)

        mapping = self.store.get_mapping(school.school_id, sid)
        if mapping is None and is_dynamic:
            mapping = build_dynamic_brick_mapping(school, spec, sid, self.settings.ontology_version)
        equip_uri = mapping.get("brick_equipment_uri") if mapping else None
        point_uri = (
            (mapping.get("alarm_point_uri") or mapping.get("status_point_uri") or mapping.get("primary_point_uri"))
            if mapping
            else None
        )

        bronze_key = self.worker.bronze_writer.write_niagara_alarm_raw(
            raw_alarm,
            normal_dt or raised_dt,
            f"{alarm_uuid}_{source_state}_{ack_state}",
        )
        inserted = self.store.insert_niagara_alarm_raw(
            {
                "alarm_uuid": alarm_uuid,
                "school_id": school.school_id,
                "sensor_id": sid,
                "source_name": spec.field_name,
                "source_state": source_state,
                "alarm_severity": alarm_severity,
                "alarm_message": alarm_message,
                "alarm_timestamp": raised_dt,
                "normal_time_raw": normal_time_raw,
                "normal_time": normal_dt,
                "ack_state": ack_state,
                "ack_required": ack_required,
                "ack_time": ack_dt,
                "is_simulated": simulated,
                "s3_object_key": bronze_key,
                "raw_payload": raw_alarm,
            }
        )

        if not inserted:
            existing = self.store.get_niagara_alarm(alarm_uuid)
            if existing is not None:
                return self._serialize_alarm_row(existing, deduplicated=True), spec, source_state

        merged = self.store.upsert_niagara_alarm(
            {
                "alarm_uuid": alarm_uuid,
                "school_id": school.school_id,
                "school_name": school.school_name,
                "sensor_id": sid,
                "subsystem": spec.subsystem,
                "source_name": spec.field_name,
                "lifecycle_status": lifecycle_status,
                "source_state": source_state,
                "alarm_severity": alarm_severity,
                "alarm_message": alarm_message,
                "raised_message": None if is_normal else alarm_message,
                "cleared_message": alarm_message if is_normal else None,
                "raised_time": raised_dt,
                "normal_time": normal_dt,
                "duration_seconds": duration_seconds,
                "ack_state": ack_state,
                "ack_required": ack_required,
                "ack_time": ack_dt,
                "brick_equipment_uri": equip_uri,
                "brick_point_uri": point_uri,
                "is_simulated": simulated,
            }
        )

        record = self._serialize_alarm_row(merged, deduplicated=False)
        alarm_topic = f"schools/{school.school_id}/power/alarms"
        mqtt_payload = record.model_dump(mode="json", exclude={"deduplicated", "mqtt_published_topics"})
        await self.mqtt.publish(alarm_topic, mqtt_payload, qos=1, retain=False)
        record.mqtt_published_topics.append(alarm_topic)
        return record, spec, source_state

    async def ingest_raw_body(
        self,
        raw_body: bytes | str,
        *,
        school_override: str | None = None,
        simulated: bool = False,
        now: datetime | None = None,
    ) -> NiagaraIngestResponse:
        objects = parse_niagara_raw_body(raw_body)
        if not simulated:
            simulated = any(bool(obj.get("simulated", False)) for obj in objects)
        return await self.ingest_objects(
            objects,
            school_override=school_override,
            simulated=simulated,
            now=now,
        )

    async def ingest_payload(
        self,
        payload: dict[str, Any],
        *,
        school_override: str | None = None,
        simulated: bool = False,
        now: datetime | None = None,
    ) -> NiagaraIngestResponse:
        return await self.ingest_objects(
            [payload],
            school_override=school_override,
            simulated=simulated,
            now=now,
        )

    async def ingest_objects(
        self,
        objects: list[dict[str, Any]],
        *,
        school_override: str | None = None,
        simulated: bool = False,
        now: datetime | None = None,
    ) -> NiagaraIngestResponse:
        received_at = now or datetime.now(timezone.utc)
        if received_at.tzinfo is None:
            received_at = received_at.replace(tzinfo=timezone.utc)

        snapshot_blocks: list[tuple[SchoolDef, dict[str, Any]]] = []
        alarm_objects: list[dict[str, Any]] = []

        for obj in objects:
            if is_niagara_alarm_object(obj):
                alarm_objects.append(obj)
            else:
                snapshot_blocks.extend(self._extract_school_blocks(obj, school_override=school_override))

        if not snapshot_blocks and not alarm_objects:
            raise ValueError(
                "Unsupported Niagara payload: expected 'Boys_School'/'Girls_School' snapshot "
                "and/or 10-field Niagara alarm record."
            )

        # Determine inferred school for combined {RealTime}{Alarm} payloads
        snapshot_schools_by_id: dict[str, SchoolDef] = {s.school_id: s for s, _ in snapshot_blocks}
        inferred_alarm_school: SchoolDef | None = None
        if school_override:
            inferred_alarm_school = resolve_school_def(school_override)
            if inferred_alarm_school is None:
                raise ValueError(f"Unknown Niagara school identifier '{school_override}'.")
        elif len(snapshot_schools_by_id) == 1:
            inferred_alarm_school = next(iter(snapshot_schools_by_id.values()))

        # 1. Process all 10-field Niagara Alarm records first so active_alarm_count/uuid
        #    are already up to date when building the school state snapshot below
        alarm_results: list[NiagaraAlarmRecord] = []
        schools_with_alarm_updates: set[str] = set()
        standalone_synth_blocks: dict[str, tuple[SchoolDef, dict[str, Any]]] = {}

        for raw_alarm in alarm_objects:
            km = _alarm_key_map(raw_alarm)
            explicit_school_raw = km.get("school_id") or km.get("school")
            alarm_school = (
                resolve_school_def(str(explicit_school_raw))
                if explicit_school_raw
                else inferred_alarm_school
            )
            if alarm_school is None:
                raise ValueError(
                    "Standalone Niagara alarm record has no school identifier. "
                    "POST to /v1/niagara/power-status/MOE_BOYS_SCHOOL or /MOE_GIRLS_SCHOOL, "
                    "or send combined with a Boys_School / Girls_School snapshot."
                )

            alarm_rec, spec, _state = await self._ingest_alarm_object(
                raw_alarm,
                school=alarm_school,
                simulated=simulated,
                received_at=received_at,
            )
            alarm_results.append(alarm_rec)
            if not alarm_rec.deduplicated:
                schools_with_alarm_updates.add(alarm_school.school_id)

            # If this alarm arrived standalone (no paired RealTime snapshot for this school),
            # also synthesize a single-point state update so power-status stays in sync
            if alarm_school.school_id not in snapshot_schools_by_id:
                synth_school, synth_map = standalone_synth_blocks.setdefault(
                    alarm_school.school_id,
                    (alarm_school, {}),
                )
                synth_map[spec.field_name] = _default_raw_value_for_alarm(
                    spec,
                    is_normal=(alarm_rec.lifecycle_status == "CLEARED"),
                    alarm_message=alarm_rec.alarm_message,
                )

        all_blocks = list(snapshot_blocks) + list(standalone_synth_blocks.values())
        school_results: list[NiagaraIngestSchoolResult] = []

        for school, status_obj in all_blocks:
            self._hydrate_school_cache(school)
            prev_map = self._last_point_state.setdefault(school.school_id, {})
            dyn_map = self._dynamic_specs.setdefault(school.school_id, {})
            was_stale = school.school_id in self._stale_schools

            changed_points: list[str] = []
            changed_events: list[tuple[str, CloudEventPower]] = []
            unchanged_sensor_ids: list[str] = []

            # Resolve all fields: core 8 points (case/space/hyphen-insensitive) + any dynamic extra vendor fields
            resolved_items: dict[str, tuple[PointSpec, bool, Any]] = {}
            for raw_field, raw_val in _flatten_status_fields(status_obj):
                spec, is_dynamic = resolve_point_spec(raw_field)
                resolved_items[spec.field_name] = (spec, is_dynamic, raw_val)

            received_count = len(resolved_items)

            for spec, is_dynamic, raw_val in resolved_items.values():
                if is_dynamic:
                    dyn_map[spec.field_name] = spec
                power_status, alert_type, severity, _dt_status, raw_str = normalize_point_value(spec, raw_val)
                sig = (power_status.value, alert_type.value, raw_str)
                sid = sensor_id_for(school, spec)
                prev_sig = prev_map.get(spec.field_name)

                if was_stale or prev_sig is None or prev_sig != sig:
                    changed_points.append(spec.field_name)
                    prev_map[spec.field_name] = sig

                    self._transition_seq += 1
                    digest = hashlib.sha1(
                        f"{school.school_id}:{sid}:{received_at.isoformat()}:{self._transition_seq}:{power_status.value}:{alert_type.value}:{raw_str}".encode(
                            "utf-8"
                        )
                    ).hexdigest()[:12]
                    event_id = f"niagara-{sid.lower()}-{received_at.strftime('%Y%m%dT%H%M%S')}-{digest}"
                    event_type = (
                        "sg.cde.fire.alarm.v1"
                        if spec.is_fire_point
                        else (
                            "sg.cde.power.alert.raised.v1"
                            if power_status != PowerStatus.ON
                            else "sg.cde.power.status.changed.v1"
                        )
                    )
                    cloud_event = CloudEventPower(
                        specversion="1.0",
                        id=event_id,
                        source=f"//niagara/schools/{school.school_id}",
                        type=event_type,
                        subject=sid,
                        time=received_at,
                        datacontenttype="application/json",
                        data=PowerEventData(
                            sensor_id=sid,
                            school_id=school.school_id,
                            power_status=power_status,
                            alert_type=alert_type,
                            severity=severity,
                            location=EventLocation(
                                building=f"{school.school_name} Main Building",
                                level="1",
                                room="Main Electrical Room",
                                panel=spec.field_name if is_dynamic else f"{spec.panel_name} ({school.school_name})",
                            ),
                            vendor_raw_value=raw_str,
                            simulated=simulated,
                        ),
                    )
                    fallback = (
                        build_dynamic_brick_mapping(school, spec, sid, self.settings.ontology_version)
                        if is_dynamic
                        else None
                    )
                    await self.worker.process_event(cloud_event, fallback_mapping=fallback)
                    changed_events.append((sid, cloud_event))
                else:
                    unchanged_sensor_ids.append(sid)

            # Always refresh heartbeat timestamp even when 0 points changed
            if unchanged_sensor_ids:
                self.store.touch_heartbeat(unchanged_sensor_ids, received_at)
            self._last_heartbeat[school.school_id] = received_at
            self._stale_schools.discard(school.school_id)
            if changed_points:
                self._last_state_change[school.school_id] = received_at

            snapshot = self.get_school_status(school.school_id, now=received_at)
            mqtt_topics: list[str] = []

            if changed_points or was_stale or (school.school_id in schools_with_alarm_updates):
                status_topic = f"schools/{school.school_id}/power/status"
                await self.mqtt.publish(
                    status_topic,
                    snapshot.model_dump(mode="json"),
                    qos=1,
                    retain=True,
                )
                mqtt_topics.append(status_topic)

                for sid, ev in changed_events:
                    ev_topic = f"schools/{school.school_id}/power/{sid}/events"
                    await self.mqtt.publish(
                        ev_topic,
                        ev.model_dump(mode="json"),
                        qos=1,
                        retain=False,
                    )
                    mqtt_topics.append(ev_topic)

            school_results.append(
                NiagaraIngestSchoolResult(
                    school_id=school.school_id,
                    school_name=school.school_name,
                    points_received=received_count,
                    state_changes_detected=len(changed_points),
                    changed_points=changed_points,
                    overall_status=snapshot.overall_status,
                    power_mode=snapshot.power_mode,
                    fire_alarm_active=snapshot.fire_alarm_active,
                    mqtt_published_topics=mqtt_topics,
                )
            )

        return NiagaraIngestResponse(
            status="accepted",
            received_at=_iso_utc(received_at) or "",
            is_simulated=simulated,
            schools=school_results,
            alarms=alarm_results,
        )

    def list_alarms(
        self,
        *,
        school_id: str | None = None,
        sensor_id: str | None = None,
        active_only: bool = False,
        source_state: str | None = None,
        ack_state: str | None = None,
        panel_group: str | None = None,
        alert_category: str | None = None,
        simulated: bool | None = None,
        limit: int = 50,
    ) -> list[NiagaraAlarmRecord]:
        resolved_school_id = school_id
        if school_id:
            sdef = resolve_school_def(school_id)
            resolved_school_id = sdef.school_id if sdef else school_id
        rows = self.store.query_niagara_alarms(
            school_id=resolved_school_id,
            sensor_id=sensor_id,
            active_only=active_only,
            source_state=source_state,
            ack_state=ack_state,
            simulated=simulated,
            limit=limit * 3 if (panel_group or alert_category) else limit,
        )
        records = [self._serialize_alarm_row(r) for r in rows]
        if panel_group:
            pg = panel_group.strip().lower()
            records = [r for r in records if r.panel_group.lower() == pg]
        if alert_category:
            ac = alert_category.strip().upper()
            records = [r for r in records if r.alert_category.upper() == ac]
        return records[:limit]

    @staticmethod
    def summarize_open_alarm_sources(alarms: list[NiagaraAlarmRecord]) -> dict[str, Any]:
        """Group open/unacknowledged alarms by (school_id, source_name) for D15.1.3 Open Alarm Sources."""
        open_alarms = [
            a
            for a in alarms
            if a.lifecycle_status == "ACTIVE" or (a.ack_required and a.ack_state.lower() != "acked")
        ]
        grouped: dict[tuple[str, str], list[NiagaraAlarmRecord]] = {}
        for a in open_alarms:
            grouped.setdefault((a.school_id, a.source_name), []).append(a)

        open_sources: list[dict[str, Any]] = []
        for (_sid, _src), items in grouped.items():
            # Sort earliest first for `since`
            items_sorted = sorted(items, key=lambda x: x.timestamp)
            latest = items_sorted[-1]
            unacked = [x for x in items_sorted if x.ack_state.lower() != "acked"]
            has_active = any(x.lifecycle_status == "ACTIVE" for x in items_sorted)
            open_sources.append(
                {
                    "school_id": latest.school_id,
                    "school_name": latest.school_name,
                    "point_label": latest.point_label or latest.source_name,
                    "source_name": latest.source_name,
                    "sensor_id": latest.sensor_id,
                    "panel_group": latest.panel_group,
                    "alert_category": latest.alert_category,
                    "state": "Off normal" if has_active else "Normal",
                    "lifecycle_status": "ACTIVE" if has_active else "CLEARED",
                    "since": items_sorted[0].timestamp,
                    "alarm_count": len(items_sorted),
                    "unacked_count": len(unacked),
                    "ack_state": "To acknowledge" if unacked else "Acknowledged",
                    "alarm_uuids": [x.uuid for x in items_sorted],
                    "latest_alarm_uuid": latest.uuid,
                    "latest_message": latest.alarm_message,
                }
            )
        order_idx = {spec.field_name: i for i, spec in enumerate(NIAGARA_POINT_SPECS)}
        open_sources.sort(key=lambda x: (x["school_id"], order_idx.get(x["source_name"], 99), x["source_name"]))
        unacked_total = sum(1 for a in open_alarms if a.ack_state.lower() != "acked")
        return {
            "open_sources_count": len(open_sources),
            "open_alarms_count": len(open_alarms),
            "unacked_count": unacked_total,
            "open_sources": open_sources,
        }

    async def ack_alarm(
        self,
        alarm_uuid: str,
        *,
        acked_by: str = "operator",
        note: str | None = None,
    ) -> dict[str, Any]:
        ts = datetime.now(timezone.utc)
        updated = self.store.ack_niagara_alarm(alarm_uuid, ack_time=ts)
        if updated is None:
            raise KeyError(f"Niagara alarm '{alarm_uuid}' not found.")

        alarm_topic = f"schools/{updated['school_id']}/power/alarms"
        status_topic = f"schools/{updated['school_id']}/power/status"
        record = self._serialize_alarm_row(updated, mqtt_published_topics=[alarm_topic, status_topic])
        await self.mqtt.publish(
            alarm_topic,
            {
                **record.model_dump(mode="json", exclude={"deduplicated", "mqtt_published_topics"}),
                "acked_by": acked_by,
                "ack_note": note,
            },
            qos=1,
            retain=False,
        )
        try:
            snap = self.get_school_status(str(updated["school_id"]), now=ts)
            await self.mqtt.publish(status_topic, snap.model_dump(mode="json"), qos=1, retain=True)
        except KeyError:
            pass
        return {
            "status": "acknowledged",
            "acked_by": acked_by,
            "note": note,
            "note_scope": "Acknowledged in CDE & broadcast to Digital Twin (does not push back to Niagara JACE).",
            "alarm": record.model_dump(mode="json", exclude={"deduplicated"}),
            "mqtt_published_topics": [alarm_topic, status_topic],
        }

    async def ack_all_alarms(
        self,
        *,
        school_id: str | None = None,
        panel_group: str | None = None,
        acked_by: str = "operator",
        note: str | None = None,
    ) -> dict[str, Any]:
        resolved_school_id = school_id
        if school_id:
            sdef = resolve_school_def(school_id)
            resolved_school_id = sdef.school_id if sdef else school_id

        source_names: set[str] | None = None
        if panel_group:
            pg = panel_group.strip().lower()
            if pg in PANEL_GROUP_SOURCES:
                source_names = PANEL_GROUP_SOURCES[pg]

        ts = datetime.now(timezone.utc)
        updated_rows = self.store.ack_all_niagara_alarms(
            school_id=resolved_school_id,
            source_names=source_names,
            ack_time=ts,
        )
        mqtt_topics: list[str] = []
        touched_schools: set[str] = set()
        serialized: list[NiagaraAlarmRecord] = []

        for row in updated_rows:
            sid = str(row["school_id"])
            touched_schools.add(sid)
            alarm_topic = f"schools/{sid}/power/alarms"
            rec = self._serialize_alarm_row(row, mqtt_published_topics=[alarm_topic])
            serialized.append(rec)
            await self.mqtt.publish(
                alarm_topic,
                {
                    **rec.model_dump(mode="json", exclude={"deduplicated", "mqtt_published_topics"}),
                    "acked_by": acked_by,
                    "ack_note": note,
                },
                qos=1,
                retain=False,
            )
            if alarm_topic not in mqtt_topics:
                mqtt_topics.append(alarm_topic)

        for sid in sorted(touched_schools):
            status_topic = f"schools/{sid}/power/status"
            try:
                snap = self.get_school_status(sid, now=ts)
                await self.mqtt.publish(status_topic, snap.model_dump(mode="json"), qos=1, retain=True)
                mqtt_topics.append(status_topic)
            except KeyError:
                pass

        return {
            "status": "acknowledged_all",
            "acknowledged_count": len(serialized),
            "school_id": resolved_school_id,
            "panel_group": panel_group,
            "acked_by": acked_by,
            "note": note,
            "note_scope": "Acknowledged in CDE & broadcast to Digital Twin (does not push back to Niagara JACE).",
            "alarms": [r.model_dump(mode="json", exclude={"deduplicated", "mqtt_published_topics"}) for r in serialized],
            "mqtt_published_topics": mqtt_topics,
        }

    def get_school_status(
        self,
        school_identifier: str,
        *,
        now: datetime | None = None,
    ) -> SchoolPowerStatusResponse:
        school = resolve_school_def(school_identifier)
        if school is None:
            raise KeyError(f"Unknown Niagara school '{school_identifier}'.")

        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone.utc)

        latest_rows = self.store.list_latest_statuses_by_school(school.school_id)
        by_sensor = {r["sensor_id"]: r for r in latest_rows}

        active_alarms = self.store.query_niagara_alarms(
            school_id=school.school_id,
            active_only=True,
            limit=100,
        )
        active_alarm_by_sensor: dict[str, dict[str, Any]] = {}
        for al in active_alarms:
            active_alarm_by_sensor.setdefault(str(al["sensor_id"]), al)

        points: dict[str, SchoolPointStatus] = {}
        latest_hb = self._last_heartbeat.get(school.school_id)
        latest_change = self._last_state_change.get(school.school_id)

        core_sids: set[str] = set()
        for spec in NIAGARA_POINT_SPECS:
            sid = sensor_id_for(school, spec)
            core_sids.add(sid)
            rec = by_sensor.get(sid)
            mapping = self.store.get_mapping(school.school_id, sid)
            act_al = active_alarm_by_sensor.get(sid)

            if rec:
                hb = _parse_dt(rec.get("last_heartbeat_at") or rec.get("last_event_time"))
                ev_t = _parse_dt(rec.get("last_event_time"))
                if hb and (latest_hb is None or hb > latest_hb):
                    latest_hb = hb
                if ev_t and (latest_change is None or ev_t > latest_change):
                    latest_change = ev_t

                points[spec.field_name] = SchoolPointStatus(
                    sensor_id=sid,
                    subsystem=spec.subsystem,
                    status=_dt_status_from_stored(spec, rec["power_status"]),
                    alert_type=str(rec["alert_type"]),
                    raw=rec.get("vendor_raw_value"),
                    severity=str(rec["severity"]),
                    brick_equipment_uri=rec.get("brick_equipment_uri")
                    or (mapping.get("brick_equipment_uri") if mapping else None),
                    brick_point_uri=rec.get("status_point_uri")
                    or rec.get("alarm_point_uri")
                    or (mapping.get("primary_point_uri") if mapping else None),
                    last_event_time=_iso_utc(ev_t),
                    active_alarm_uuid=str(act_al["alarm_uuid"]) if act_al else None,
                    active_alarm_message=str(act_al["alarm_message"]) if act_al else None,
                )
            else:
                points[spec.field_name] = SchoolPointStatus(
                    sensor_id=sid,
                    subsystem=spec.subsystem,
                    status="UNKNOWN",
                    alert_type=AlertType.SENSOR_OFFLINE.value,
                    raw=None,
                    severity="HIGH",
                    brick_equipment_uri=mapping.get("brick_equipment_uri") if mapping else None,
                    brick_point_uri=mapping.get("primary_point_uri") if mapping else None,
                    last_event_time=None,
                    active_alarm_uuid=str(act_al["alarm_uuid"]) if act_al else None,
                    active_alarm_message=str(act_al["alarm_message"]) if act_al else None,
                )

        # Include any dynamically ingested extra vendor points stored for this school
        dyn_prefix = f"{school.sensor_prefix}{DYNAMIC_SENSOR_MARKER}"
        for sid, rec in by_sensor.items():
            if sid in core_sids or not sid.startswith(dyn_prefix):
                continue
            field_name = str(rec.get("panel_name") or sid[len(dyn_prefix):]).strip()
            spec = build_dynamic_point_spec(field_name)
            act_al = active_alarm_by_sensor.get(sid)
            hb = _parse_dt(rec.get("last_heartbeat_at") or rec.get("last_event_time"))
            ev_t = _parse_dt(rec.get("last_event_time"))
            if hb and (latest_hb is None or hb > latest_hb):
                latest_hb = hb
            if ev_t and (latest_change is None or ev_t > latest_change):
                latest_change = ev_t

            points[spec.field_name] = SchoolPointStatus(
                sensor_id=sid,
                subsystem=spec.subsystem,
                status=_dt_status_from_stored(spec, rec["power_status"]),
                alert_type=str(rec["alert_type"]),
                raw=rec.get("vendor_raw_value"),
                severity=str(rec["severity"]),
                brick_equipment_uri=rec.get("brick_equipment_uri"),
                brick_point_uri=rec.get("status_point_uri") or rec.get("alarm_point_uri"),
                last_event_time=_iso_utc(ev_t),
                active_alarm_uuid=str(act_al["alarm_uuid"]) if act_al else None,
                active_alarm_message=str(act_al["alarm_message"]) if act_al else None,
            )

        threshold = timedelta(seconds=self.settings.niagara_stale_threshold_seconds)
        is_stale = (
            school.school_id in self._stale_schools
            or latest_hb is None
            or (current_time - latest_hb) > threshold
        )
        overall_status, power_mode, fire_alarm_active = compute_derived_school_state(
            points, is_stale=is_stale
        )

        # Build recent COV status changes feed (D15.2.3 / D15.3.3 STATUS CHANGES timeline)
        sensor_to_field = {sensor_id_for(school, sp): sp.field_name for sp in NIAGARA_POINT_SPECS}
        recent_rows, _ = self.store.query_power_events(school_id=school.school_id, limit=12)
        recent_changes: list[dict[str, Any]] = []
        for ev in recent_rows:
            ev_sid = str(ev.get("sensor_id") or "")
            field_k = sensor_to_field.get(ev_sid) or str(ev.get("panel_name") or ev_sid)
            pt_label, panel_grp, _, _, _ = classify_niagara_point(field_k)
            raw_txt = ev.get("vendor_raw_value") or str(ev.get("power_status") or "UNKNOWN")
            recent_changes.append(
                {
                    "event_time": _iso_utc(_parse_dt(ev.get("event_time"))),
                    "point_key": field_k,
                    "point_label": pt_label,
                    "panel_group": panel_grp,
                    "sensor_id": ev_sid,
                    "status": str(ev.get("power_status") or "UNKNOWN"),
                    "raw": ev.get("vendor_raw_value"),
                    "severity": str(ev.get("severity") or "INFO"),
                    "summary": f"{pt_label}: {raw_txt}",
                }
            )

        return SchoolPowerStatusResponse(
            school_id=school.school_id,
            school_name=school.school_name,
            overall_status=overall_status,
            power_mode=power_mode,
            fire_alarm_active=fire_alarm_active,
            active_alarm_count=len(active_alarms),
            is_stale=is_stale,
            last_heartbeat_at=_iso_utc(latest_hb),
            last_state_change_at=_iso_utc(latest_change),
            data_room={
                "sensor_code": "PMS01",
                "location": "GF electrical and server room",
                "note": "Status only, no meter readings",
            },
            panels=build_school_panels(points, is_stale=is_stale),
            recent_status_changes=recent_changes,
            points=points,
        )

    def list_all_school_statuses(self, *, now: datetime | None = None) -> list[SchoolPowerStatusResponse]:
        return [self.get_school_status(sid, now=now) for sid in SCHOOL_REGISTRY]

    async def check_stale_schools(self, *, now: datetime | None = None) -> list[str]:
        """Detect Niagara schools that stopped reporting and emit SENSOR_OFFLINE + retained MQTT update."""
        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone.utc)

        threshold = timedelta(seconds=self.settings.niagara_stale_threshold_seconds)
        newly_stale: list[str] = []

        for school in SCHOOL_REGISTRY.values():
            self._hydrate_school_cache(school)
            last_hb = self._last_heartbeat.get(school.school_id)
            if last_hb is None or school.school_id in self._stale_schools:
                continue
            if (current_time - last_hb) <= threshold:
                continue

            self._stale_schools.add(school.school_id)
            newly_stale.append(school.school_id)

            prev_map = self._last_point_state.setdefault(school.school_id, {})
            all_specs: list[tuple[PointSpec, bool]] = [(s, False) for s in NIAGARA_POINT_SPECS] + [
                (s, True) for s in self._dynamic_specs.get(school.school_id, {}).values()
            ]
            for spec, is_dynamic in all_specs:
                sid = sensor_id_for(school, spec)
                prev_map[spec.field_name] = (PowerStatus.UNKNOWN.value, AlertType.SENSOR_OFFLINE.value, None)
                self._transition_seq += 1
                digest = hashlib.sha1(
                    f"{school.school_id}:{sid}:{current_time.isoformat()}:{self._transition_seq}:OFFLINE".encode("utf-8")
                ).hexdigest()[:12]
                ev = CloudEventPower(
                    specversion="1.0",
                    id=f"niagara-offline-{sid.lower()}-{current_time.strftime('%Y%m%dT%H%M%S')}-{digest}",
                    source=f"//niagara/schools/{school.school_id}",
                    type="sg.cde.power.sensor.offline.v1",
                    subject=sid,
                    time=current_time,
                    datacontenttype="application/json",
                    data=PowerEventData(
                        sensor_id=sid,
                        school_id=school.school_id,
                        power_status=PowerStatus.UNKNOWN,
                        alert_type=AlertType.SENSOR_OFFLINE,
                        severity="HIGH",
                        location=EventLocation(
                            building=f"{school.school_name} Main Building",
                            level="1",
                            room="Main Electrical Room",
                            panel=spec.field_name if is_dynamic else f"{spec.panel_name} ({school.school_name})",
                        ),
                        vendor_raw_value=None,
                        simulated=False,
                    ),
                )
                fallback = (
                    build_dynamic_brick_mapping(school, spec, sid, self.settings.ontology_version)
                    if is_dynamic
                    else None
                )
                await self.worker.process_event(ev, fallback_mapping=fallback)

            snapshot = self.get_school_status(school.school_id, now=current_time)
            await self.mqtt.publish(
                f"schools/{school.school_id}/power/status",
                snapshot.model_dump(mode="json"),
                qos=1,
                retain=True,
            )

        return newly_stale

    async def run_staleness_watchdog(self, stop_event: asyncio.Event | None = None) -> None:
        while not (stop_event and stop_event.is_set()):
            try:
                await self.check_stale_schools()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Niagara staleness watchdog error: %s", exc)
            await asyncio.sleep(self.settings.niagara_watchdog_interval_seconds)
