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
