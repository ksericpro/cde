"""Hot-Path Redis Streams -> i-MOPS Incident Bridge (Building Vertical).

Consumes enriched live building power events from Redis Stream `cde:building:power:enriched`
(never consumes `cde:building:power:simulated`) and forwards critical electrical alerts
(POWER_LOSS, OVERLOAD, OVERVOLTAGE, UNDERVOLTAGE, SENSOR_OFFLINE) to i-MOPS.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger("cde.building.hotpath_bridge")

CRITICAL_ALERTS = {"POWER_LOSS", "OVERLOAD", "OVERVOLTAGE", "UNDERVOLTAGE", "SENSOR_OFFLINE", "FIRE_ALARM"}


def build_imops_incident_payload(enriched_envelope: dict[str, Any]) -> dict[str, Any] | None:
    """Translate an enriched Building CloudEvent into an i-MOPS incident payload.

    Returns None for simulated events or non-critical recovery/status events.
    """
    event = enriched_envelope.get("event") or {}
    data = event.get("data") or {}
    brick = enriched_envelope.get("brick_context") or {}

    if data.get("simulated", False):
        return None

    alert_type = str(data.get("alert_type", ""))
    if alert_type not in CRITICAL_ALERTS:
        return None

    location = data.get("location") or {}
    measurements = data.get("measurements") or {}
    panel = location.get("panel") or brick.get("equipment_uri", "Unknown Panel")
    room = location.get("room") or brick.get("room_uri", "Unknown Room")
    building = location.get("building") or "Block A"
    school_id = data.get("school_id", "UNKNOWN")

    return {
        "source_system": "cde-building-vertical",
        "external_event_id": event.get("id"),
        "site_name": school_id,
        "building_name": building,
        "floor_name": f"Level {location.get('level', '1')}",
        "zone_name": room,
        "device_id": data.get("sensor_id"),
        "device_name": panel,
        "incident_type": f"BUILDING_{alert_type}",
        "severity": str(data.get("severity", "HIGH")).lower(),
        "title": f"[{school_id}] {alert_type} detected on {panel} ({room})",
        "description": (
            f"Sensor {data.get('sensor_id')} reported {alert_type} "
            f"(status={data.get('power_status')}, voltage_v={measurements.get('voltage_v')})."
        ),
        "detected_at": event.get("time"),
        "brick_context": brick,
    }


async def run_imops_stream_bridge(
    settings: Settings,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Continuously read `settings.redis_stream_live` and forward critical alerts to i-MOPS."""
    import redis

    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    group = "cde-imops-bridge"
    consumer = "building-bridge-1"
    stream = settings.redis_stream_live

    try:
        client.xgroup_create(stream, group, id="0", mkstream=True)
    except Exception:
        pass

    async with httpx.AsyncClient(timeout=5.0) as http:
        while not (stop_event and stop_event.is_set()):
            try:
                entries = client.xreadgroup(group, consumer, {stream: ">"}, count=10, block=2000)
                for _stream_name, messages in entries:
                    for msg_id, fields in messages:
                        raw = fields.get("payload", "{}")
                        envelope = json.loads(raw)
                        imops_payload = build_imops_incident_payload(envelope)
                        if imops_payload and settings.imops_webhook_url:
                            try:
                                resp = await http.post(settings.imops_webhook_url, json=imops_payload)
                                logger.info(
                                    "Forwarded %s to i-MOPS (%s -> HTTP %s)",
                                    imops_payload["external_event_id"],
                                    settings.imops_webhook_url,
                                    resp.status_code,
                                )
                            except Exception as exc:
                                logger.warning("i-MOPS delivery failed (will ack & rely on audit): %s", exc)
                        client.xack(stream, group, msg_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Redis stream bridge error (%s); retrying in 5s", exc)
                await asyncio.sleep(5)
