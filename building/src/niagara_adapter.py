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
        fault_severity="HIGH",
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


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    s = str(val).replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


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

    if fire_alarm_active or power_mode in ("POWER_OUTAGE", "UPS_DEGRADED"):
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

    async def ingest_payload(
        self,
        payload: dict[str, Any],
        *,
        school_override: str | None = None,
        simulated: bool = False,
        now: datetime | None = None,
    ) -> NiagaraIngestResponse:
        received_at = now or datetime.now(timezone.utc)
        if received_at.tzinfo is None:
            received_at = received_at.replace(tzinfo=timezone.utc)

        blocks = self._extract_school_blocks(payload, school_override=school_override)
        school_results: list[NiagaraIngestSchoolResult] = []

        for school, status_obj in blocks:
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

            if changed_points or was_stale:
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
        )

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

        points: dict[str, SchoolPointStatus] = {}
        latest_hb = self._last_heartbeat.get(school.school_id)
        latest_change = self._last_state_change.get(school.school_id)

        core_sids: set[str] = set()
        for spec in NIAGARA_POINT_SPECS:
            sid = sensor_id_for(school, spec)
            core_sids.add(sid)
            rec = by_sensor.get(sid)
            mapping = self.store.get_mapping(school.school_id, sid)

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
                )

        # Include any dynamically ingested extra vendor points stored for this school
        dyn_prefix = f"{school.sensor_prefix}{DYNAMIC_SENSOR_MARKER}"
        for sid, rec in by_sensor.items():
            if sid in core_sids or not sid.startswith(dyn_prefix):
                continue
            field_name = str(rec.get("panel_name") or sid[len(dyn_prefix):]).strip()
            spec = build_dynamic_point_spec(field_name)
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

        return SchoolPowerStatusResponse(
            school_id=school.school_id,
            school_name=school.school_name,
            overall_status=overall_status,
            power_mode=power_mode,
            fire_alarm_active=fire_alarm_active,
            is_stale=is_stale,
            last_heartbeat_at=_iso_utc(latest_hb),
            last_state_change_at=_iso_utc(latest_change),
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
