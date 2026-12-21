"""In-flight Brick semantic enrichment, hot-path Redis Streams publisher & MQTT subscriber.

Design guarantees:
  - < 50ms Brick lookup via in-memory / optional Redis cache backed by ontology.brick_entity_mapping
  - Raw CloudEvents 1.0 payload is NEVER mutated with non-standard top-level underscore extensions
  - Unmapped sensors are archived to Bronze with is_quarantined=True (never silently dropped)
  - Simulated events (data.simulated=True) are routed to a dedicated demo stream, never production alerts
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from src.config import Settings
from src.models import (
    BrickContext,
    BrickPointsContext,
    CloudEventPower,
    EnrichedEventEnvelope,
    IngestResponse,
)
from src.storage import BronzeLakeWriter, MemoryStore, PostgresStore

logger = logging.getLogger("cde.building.enrichment")


class BrickLookupCache:
    """Two-tier lookup cache: local memory dict + optional Redis cache backed by ontology store."""

    def __init__(self, store: MemoryStore | PostgresStore, settings: Settings, ttl_seconds: int = 300) -> None:
        self.store = store
        self.settings = settings
        self.ttl_seconds = ttl_seconds
        self._mem_cache: dict[tuple[str, str], tuple[float, dict[str, Any] | None]] = {}
        self._redis = None
        if settings.redis_enabled:
            try:
                import redis

                self._redis = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.1, socket_timeout=0.1)
            except Exception as exc:
                logger.warning("Redis unavailable for Brick cache; falling back to in-memory cache: %s", exc)

    def resolve(self, school_id: str, sensor_id: str) -> dict[str, Any] | None:
        now = time.monotonic()
        cache_key = (school_id, sensor_id)
        cached = self._mem_cache.get(cache_key)
        if cached and (now - cached[0]) < self.ttl_seconds:
            return cached[1]

        redis_key = f"cde:ontology:brick:{school_id}:{sensor_id}"
        if self._redis is not None:
            try:
                raw = self._redis.get(redis_key)
                if raw:
                    val = json.loads(raw)
                    self._mem_cache[cache_key] = (now, val)
                    return val
            except Exception:
                pass

        mapping = self.store.get_mapping(school_id, sensor_id)
        self._mem_cache[cache_key] = (now, mapping)

        if self._redis is not None and mapping is not None:
            try:
                self._redis.setex(redis_key, self.ttl_seconds, json.dumps(mapping, default=str))
            except Exception:
                pass

        return mapping

    def invalidate(self) -> None:
        self._mem_cache.clear()


class EnrichmentWorker:
    """Shared CloudEvents 1.0 ingestion & semantic enrichment engine (Webhook + MQTT)."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: MemoryStore | PostgresStore,
        bronze_writer: BronzeLakeWriter | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.bronze_writer = bronze_writer or BronzeLakeWriter(settings)
        self.cache = BrickLookupCache(store, settings)
        self.published_hot_path: list[tuple[str, dict[str, Any]]] = []
        self._redis = None
        if settings.redis_enabled:
            try:
                import redis

                self._redis = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.1, socket_timeout=0.1)
            except Exception as exc:
                logger.warning("Redis Streams disabled; unavailable: %s", exc)

    def _build_brick_context(self, mapping: dict[str, Any]) -> BrickContext:
        return BrickContext(
            site_uri=mapping["brick_site_uri"],
            building_uri=mapping["brick_building_uri"],
            floor_uri=mapping["brick_floor_uri"],
            room_uri=mapping["brick_room_uri"],
            equipment_uri=mapping["brick_equipment_uri"],
            equipment_class=mapping["brick_equipment_class"],
            points=BrickPointsContext(
                alarm_uri=mapping.get("alarm_point_uri"),
                status_uri=mapping.get("status_point_uri"),
                voltage_uri=mapping.get("voltage_point_uri"),
            ),
            ontology_version=mapping.get("ontology_version", self.settings.ontology_version),
        )

    def _publish_hot_path(self, envelope: EnrichedEventEnvelope, is_simulated: bool) -> None:
        stream = (
            self.settings.redis_stream_simulated
            if is_simulated
            else self.settings.redis_stream_live
        )
        payload = envelope.model_dump(mode="json")
        self.published_hot_path.append((stream, payload))

        if self._redis is not None:
            try:
                self._redis.xadd(stream, {"payload": json.dumps(payload)})
            except Exception as exc:
                logger.warning("Failed to publish to Redis Stream %s: %s", stream, exc)

    async def process_event(
        self,
        event: CloudEventPower,
        *,
        webhook_id: str | None = None,
        fallback_mapping: dict[str, Any] | None = None,
    ) -> IngestResponse:
        """Process a validated CloudEvents 1.0 power event end-to-end (idempotent & non-blocking)."""
        started = time.perf_counter()
        raw_payload = event.model_dump(mode="json")
        data = event.data

        # 1. Event-level idempotency check on (source, id)
        if self.store.has_raw_event(event.source, event.id):
            existing_mapping = self.cache.resolve(data.school_id, data.sensor_id) or fallback_mapping
            return IngestResponse(
                status="duplicate",
                deduplicated=True,
                event_id=event.id,
                source=event.source,
                sensor_id=data.sensor_id,
                is_simulated=data.simulated,
                brick_context=self._build_brick_context(existing_mapping) if existing_mapping else None,
                enrichment_latency_ms=round((time.perf_counter() - started) * 1000, 3),
            )

        # 2. Fast in-flight Brick ontology resolution (< 50ms)
        mapping = self.cache.resolve(data.school_id, data.sensor_id) or fallback_mapping
        is_quarantined = mapping is None
        quarantine_reason = (
            f"Unmapped sensor_id '{data.sensor_id}' for school '{data.school_id}' in ontology.brick_entity_mapping"
            if is_quarantined
            else None
        )

        # 3. Immutable Bronze archival (always persisted, even for quarantined sensors)
        bronze_key = self.bronze_writer.write_raw_event(raw_payload, event.time, event.id)
        inserted = self.store.insert_raw_event(
            {
                "source": event.source,
                "event_id": event.id,
                "webhook_id": webhook_id,
                "specversion": event.specversion,
                "event_type": event.type,
                "subject": event.subject or data.sensor_id,
                "event_time": event.time,
                "s3_object_key": bronze_key,
                "raw_payload": raw_payload,
                "is_simulated": data.simulated,
                "is_quarantined": is_quarantined,
                "quarantine_reason": quarantine_reason,
            }
        )
        if not inserted:
            return IngestResponse(
                status="duplicate",
                deduplicated=True,
                event_id=event.id,
                source=event.source,
                sensor_id=data.sensor_id,
                is_simulated=data.simulated,
                enrichment_latency_ms=round((time.perf_counter() - started) * 1000, 3),
            )

        if is_quarantined or mapping is None:
            return IngestResponse(
                status="quarantined",
                deduplicated=False,
                event_id=event.id,
                source=event.source,
                sensor_id=data.sensor_id,
                is_simulated=data.simulated,
                quarantined=True,
                quarantine_reason=quarantine_reason,
                brick_context=None,
                enrichment_latency_ms=round((time.perf_counter() - started) * 1000, 3),
            )

        brick_ctx = self._build_brick_context(mapping)
        voltage_v = data.measurements.voltage_v if data.measurements else None

        # 4. Curated Silver persistence + O(1) latest sensor state
        silver_record = {
            "source": event.source,
            "event_id": event.id,
            "school_id": data.school_id,
            "sensor_id": data.sensor_id,
            "event_time": event.time,
            "event_type": event.type,
            "power_status": data.power_status.value,
            "alert_type": data.alert_type.value,
            "severity": data.severity,
            "voltage_v": voltage_v,
            "vendor_raw_value": data.vendor_raw_value,
            "is_simulated": data.simulated,
            "building_id": mapping["building_id"],
            "building_name": mapping["building_name"],
            "level": mapping["level"],
            "room_id": mapping["room_id"],
            "room_name": mapping["room_name"],
            "panel_name": mapping["panel_name"],
            "brick_site_uri": mapping["brick_site_uri"],
            "brick_building_uri": mapping["brick_building_uri"],
            "brick_floor_uri": mapping["brick_floor_uri"],
            "brick_room_uri": mapping["brick_room_uri"],
            "brick_equipment_uri": mapping["brick_equipment_uri"],
            "brick_equipment_class": mapping["brick_equipment_class"],
            "alarm_point_uri": mapping.get("alarm_point_uri"),
            "status_point_uri": mapping.get("status_point_uri"),
            "voltage_point_uri": mapping.get("voltage_point_uri"),
            "ontology_version": mapping.get("ontology_version", self.settings.ontology_version),
        }
        self.store.insert_silver_event(silver_record)

        self.store.upsert_latest_status(
            {
                "sensor_id": data.sensor_id,
                "school_id": data.school_id,
                "last_event_id": event.id,
                "last_source": event.source,
                "power_status": data.power_status.value,
                "alert_type": data.alert_type.value,
                "severity": data.severity,
                "voltage_v": voltage_v,
                "vendor_raw_value": data.vendor_raw_value,
                "is_simulated": data.simulated,
                "last_event_time": event.time,
                "last_heartbeat_at": event.time,
                "building_id": mapping["building_id"],
                "building_name": mapping["building_name"],
                "level": mapping["level"],
                "room_id": mapping["room_id"],
                "room_name": mapping["room_name"],
                "panel_name": mapping["panel_name"],
                "brick_site_uri": mapping["brick_site_uri"],
                "brick_building_uri": mapping["brick_building_uri"],
                "brick_floor_uri": mapping["brick_floor_uri"],
                "brick_room_uri": mapping["brick_room_uri"],
                "brick_equipment_uri": mapping["brick_equipment_uri"],
                "brick_equipment_class": mapping["brick_equipment_class"],
                "alarm_point_uri": mapping.get("alarm_point_uri"),
                "status_point_uri": mapping.get("status_point_uri"),
                "voltage_point_uri": mapping.get("voltage_point_uri"),
                "ontology_version": mapping.get("ontology_version", self.settings.ontology_version),
            }
        )

        # 4b. Near-real-time Gold rollup refresh in smart_building.gold_building_telemetry_rollups
        if self.settings.auto_refresh_gold:
            try:
                self.store.refresh_gold_rollups_for_sensor(data.school_id, data.sensor_id)
            except Exception as exc:
                logger.warning("Auto Gold rollup refresh failed for %s: %s", data.sensor_id, exc)

        # 5. Hot-path Redis Streams fan-out (isolated stream for simulated=True)
        enriched = EnrichedEventEnvelope(
            event=raw_payload,
            brick_context=brick_ctx,
            quarantined=False,
            bronze_object_key=bronze_key,
        )
        self._publish_hot_path(enriched, is_simulated=data.simulated)

        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        return IngestResponse(
            status="accepted",
            deduplicated=False,
            event_id=event.id,
            source=event.source,
            sensor_id=data.sensor_id,
            is_simulated=data.simulated,
            quarantined=False,
            brick_context=brick_ctx,
            enrichment_latency_ms=latency_ms,
        )

    async def run_mqtt_consumer(self, stop_event: asyncio.Event | None = None) -> None:
        """Optional background MQTT subscriber connecting to cde-mosquitto."""
        import aiomqtt

        while not (stop_event and stop_event.is_set()):
            try:
                async with aiomqtt.Client(
                    hostname=self.settings.mqtt_host,
                    port=self.settings.mqtt_port,
                    username=self.settings.mqtt_username,
                    password=self.settings.mqtt_password,
                ) as client:
                    await client.subscribe(self.settings.mqtt_topic, qos=1)
                    logger.info(
                        "MQTT consumer subscribed to %s on %s:%s",
                        self.settings.mqtt_topic,
                        self.settings.mqtt_host,
                        self.settings.mqtt_port,
                    )
                    async for message in client.messages:
                        if stop_event and stop_event.is_set():
                            break
                        try:
                            payload = json.loads(message.payload.decode("utf-8"))
                            event = CloudEventPower.model_validate(payload)
                            await self.process_event(event)
                        except Exception as exc:
                            logger.error("Failed to process MQTT event on %s: %s", message.topic, exc)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("MQTT connection interrupted (%s); retrying in 5s", exc)
                await asyncio.sleep(5)
