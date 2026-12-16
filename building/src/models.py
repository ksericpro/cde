"""Pydantic v2 contracts for CloudEvents 1.0, Brick Context, KG Traversal & Gold Datamart."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PowerStatus(str, Enum):
    ON = "ON"
    OFF = "OFF"
    UNKNOWN = "UNKNOWN"


class AlertType(str, Enum):
    POWER_LOSS = "POWER_LOSS"
    POWER_RESTORED = "POWER_RESTORED"
    OVERVOLTAGE = "OVERVOLTAGE"
    UNDERVOLTAGE = "UNDERVOLTAGE"
    OVERLOAD = "OVERLOAD"
    SENSOR_OFFLINE = "SENSOR_OFFLINE"
    FIRE_ALARM = "FIRE_ALARM"
    FIRE_NORMAL = "FIRE_NORMAL"


class Granularity(str, Enum):
    HOURLY = "HOURLY"
    DAILY = "DAILY"


class EventLocation(BaseModel):
    building: str | None = None
    level: str | None = None
    room: str | None = None
    panel: str | None = None


class EventMeasurements(BaseModel):
    voltage_v: float | None = None
    current_a: float | None = None
    power_kw: float | None = None


class PowerEventData(BaseModel):
    sensor_id: str = Field(..., min_length=1)
    school_id: str = Field(..., min_length=1)
    power_status: PowerStatus
    alert_type: AlertType
    severity: str = "HIGH"
    location: EventLocation | None = None
    measurements: EventMeasurements | None = None
    vendor_raw_value: str | None = None
    simulated: bool = False


class CloudEventPower(BaseModel):
    """CloudEvents 1.0 JSON envelope for vendor-agnostic building power events."""

    model_config = ConfigDict(extra="allow")

    specversion: Literal["1.0"] = "1.0"
    id: str = Field(..., min_length=1)
    source: str = Field(..., min_length=1)
    type: str = Field(..., min_length=1)
    subject: str | None = None
    time: datetime
    datacontenttype: str = "application/json"
    data: PowerEventData


class BrickPointsContext(BaseModel):
    alarm_uri: str | None = None
    status_uri: str | None = None
    voltage_uri: str | None = None


class BrickContext(BaseModel):
    site_uri: str
    building_uri: str
    floor_uri: str
    room_uri: str
    equipment_uri: str
    equipment_class: str
    points: BrickPointsContext
    ontology_version: str


class EnrichedEventEnvelope(BaseModel):
    """Internal enriched wrapper keeping the raw CloudEvents 1.0 envelope untouched."""

    event: dict[str, Any]
    brick_context: BrickContext | None = None
    quarantined: bool = False
    quarantine_reason: str | None = None
    bronze_object_key: str | None = None


class IngestResponse(BaseModel):
    status: Literal["accepted", "duplicate", "quarantined"]
    deduplicated: bool = False
    event_id: str
    source: str
    sensor_id: str
    is_simulated: bool
    quarantined: bool = False
    quarantine_reason: str | None = None
    brick_context: BrickContext | None = None
    enrichment_latency_ms: float | None = None


class EquipmentMetric(BaseModel):
    level: str
    room_name: str
    brick_room_uri: str
    panel_name: str
    brick_equipment_uri: str
    brick_class: str
    sensor_id: str
    total_events: int
    power_loss_count: int
    power_restored_count: int
    avg_voltage_v: float | None
    min_voltage_v: float | None
    latest_power_status: str
    downtime_seconds: int


class BuildingSummaryResponse(BaseModel):
    school_id: str
    building_name: str
    brick_building_uri: str
    time_bucket: str
    granularity: str
    is_simulated: bool
    metrics_by_equipment: list[EquipmentMetric]


class SchoolPointStatus(BaseModel):
    sensor_id: str
    subsystem: str
    status: str
    alert_type: str
    raw: str | None = None
    severity: str
    brick_equipment_uri: str | None = None
    brick_point_uri: str | None = None
    last_event_time: str | None = None


class SchoolPowerStatusResponse(BaseModel):
    school_id: str
    school_name: str
    overall_status: Literal["NORMAL", "WARNING", "CRITICAL", "OFFLINE"]
    power_mode: Literal["MAINS", "ON_UPS_BATTERY", "UPS_DEGRADED", "POWER_OUTAGE", "UNKNOWN"]
    fire_alarm_active: bool
    is_stale: bool
    last_heartbeat_at: str | None = None
    last_state_change_at: str | None = None
    points: dict[str, SchoolPointStatus]


class NiagaraIngestSchoolResult(BaseModel):
    school_id: str
    school_name: str
    points_received: int
    state_changes_detected: int
    changed_points: list[str]
    overall_status: str
    power_mode: str
    fire_alarm_active: bool
    mqtt_published_topics: list[str] = Field(default_factory=list)


class NiagaraIngestResponse(BaseModel):
    status: Literal["accepted"] = "accepted"
    received_at: str
    is_simulated: bool = False
    schools: list[NiagaraIngestSchoolResult]


class HikvisionDoorControlRequest(BaseModel):
    control_type: int = Field(..., ge=0, le=3, description="0=remain open, 1=close, 2=open, 3=remain closed")
    control_direction: int = Field(default=0, ge=0, le=1, description="0=entry, 1=exit")


class HikvisionEventResult(BaseModel):
    event_id: str
    status: Literal["accepted", "duplicate"]
    school_id: str
    door_id: str
    door_name: str
    event_type: int
    event_name: str
    event_category: str
    door_state: str
    severity: str
    is_history: bool = False
    card_no_masked: str | None = None
    mqtt_published_topics: list[str] = Field(default_factory=list)


class HikvisionWebhookResponse(BaseModel):
    status: Literal["accepted"] = "accepted"
    received_at: str
    processed: int
    deduplicated: int
    is_history: bool = False
    is_simulated: bool = False
    events: list[HikvisionEventResult]
