"""FastAPI OpenAPI 3.1 service for CDE Building Vertical (Ingestion, Serving & Knowledge Graph)."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import ValidationError

from src.config import Settings, get_settings
from src.cr2_audit import CR2AuditEmitter
from src.enrichment_worker import EnrichmentWorker
from src.hikvision_adapter import HikvisionService
from src.models import (
    BrickContext,
    BrickPointsContext,
    BuildingSummaryResponse,
    CloudEventPower,
    EquipmentMetric,
    Granularity,
    HikvisionDoorControlRequest,
    HikvisionWebhookResponse,
    IngestResponse,
    NiagaraAlarmAckAllRequest,
    NiagaraAlarmAckRequest,
    NiagaraIngestResponse,
    SchoolPowerStatusResponse,
    SignageAlertAckRequest,
    SignageFleetSnapshot,
    SignagePlayerMetadataRequest,
    SignageTriggerRequest,
)
from src.navori_adapter import NavoriSignageService
from src.niagara_adapter import NiagaraService
from src.security import WebhookVerificationError, verify_webhook_signature
from src.storage import BronzeLakeWriter, MemoryStore, PostgresStore


def _format_utc(val: Any) -> str:
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(val)


def create_app(
    settings: Settings | None = None,
    store: MemoryStore | PostgresStore | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    if store is None:
        if cfg.storage_backend.lower() == "postgres":
            store = PostgresStore(cfg.database_url)
        else:
            store = MemoryStore(ttl_path=Path(cfg.ontology_ttl_path))

    worker = EnrichmentWorker(
        settings=cfg,
        store=store,
        bronze_writer=BronzeLakeWriter(cfg),
    )
    niagara = NiagaraService(
        settings=cfg,
        store=store,
        worker=worker,
    )
    hikvision = HikvisionService(
        settings=cfg,
        store=store,
        bronze_writer=worker.bronze_writer,
        mqtt_publisher=niagara.mqtt,
    )
    signage = NavoriSignageService(
        settings=cfg,
        store=store,
        bronze_writer=worker.bronze_writer,
        mqtt_publisher=niagara.mqtt,
    )
    cr2_audit = CR2AuditEmitter(
        enabled=cfg.cr2_audit_enabled,
        host=cfg.cr2_audit_host,
        port=cfg.cr2_audit_port,
        timeout_s=cfg.cr2_audit_timeout_s,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        if cfg.sync_on_startup:
            import polars as pl
            from scripts.sync_brick_mapping import (
                extract_brick_mappings,
                extract_kg_nodes_and_edges,
                sync_to_postgres,
            )

            ttl_path = Path(cfg.ontology_ttl_path)
            if isinstance(store, PostgresStore):
                schema_sql = Path(__file__).resolve().parents[1] / "db" / "schema.sql"
                if schema_sql.exists():
                    store.apply_schema(schema_sql)
            mappings = extract_brick_mappings(ttl_path)
            nodes, edges = extract_kg_nodes_and_edges(ttl_path)
            if isinstance(store, PostgresStore):
                sync_to_postgres(cfg.database_url, mappings, nodes, edges)
            worker.bronze_writer.lake.write_parquet(
                pl.DataFrame(mappings),
                cfg.minio_bucket_curated,
                "building/dim_brick_entities.parquet",
            )

        stop_event = asyncio.Event()
        bg_tasks: list[asyncio.Task[None]] = []
        if cfg.mqtt_enabled:
            bg_tasks.append(asyncio.create_task(worker.run_mqtt_consumer(stop_event)))
        if cfg.niagara_watchdog_enabled:
            bg_tasks.append(asyncio.create_task(niagara.run_staleness_watchdog(stop_event)))
        if cfg.navori_enabled:
            bg_tasks.append(asyncio.create_task(signage.run_poller(stop_event)))
        if cfg.redis_enabled and cfg.imops_webhook_url:
            from src.hotpath_bridge import run_imops_stream_bridge

            bg_tasks.append(asyncio.create_task(run_imops_stream_bridge(cfg, stop_event)))
        try:
            yield
        finally:
            stop_event.set()
            for task in bg_tasks:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title="CDE Building Vertical — Power Monitoring, Brick Ontology & KG API",
        version="1.0.0",
        description=(
            "Vendor-agnostic CloudEvents 1.0 ingestion, Standard Webhooks HMAC-SHA256 verification, "
            "Brick Schema semantic enrichment, PostgreSQL Knowledge Graph traversal, and Gold Datamart API."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    app.state.settings = cfg
    app.state.store = store
    app.state.worker = worker
    app.state.niagara = niagara
    app.state.hikvision = hikvision
    app.state.signage = signage
    app.state.cr2_audit = cr2_audit

    @app.get("/health", tags=["Health"])
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "cde-building-vertical",
            "storage_backend": cfg.storage_backend,
            "ontology_version": cfg.ontology_version,
            "mqtt_enabled": cfg.mqtt_enabled,
            "mqtt_publish_enabled": cfg.mqtt_publish_enabled,
            "hikvision_outbound_enabled": hikvision.client.is_configured,
            "navori_signage_enabled": signage.client.is_configured,
        }

    @app.post(
        "/v1/power-events",
        response_model=IngestResponse,
        tags=["Ingestion"],
        summary="Ingest a signed CloudEvents 1.0 power event",
    )
    async def ingest_power_event(
        request: Request,
        webhook_id: str | None = Header(default=None, alias="webhook-id"),
        webhook_timestamp: str | None = Header(default=None, alias="webhook-timestamp"),
        webhook_signature: str | None = Header(default=None, alias="webhook-signature"),
    ) -> IngestResponse:
        raw_body = await request.body()

        try:
            verify_webhook_signature(
                secret=cfg.webhook_secret,
                raw_body=raw_body,
                webhook_id=webhook_id,
                webhook_timestamp=webhook_timestamp,
                webhook_signature=webhook_signature,
                tolerance_seconds=cfg.webhook_tolerance_seconds,
            )
        except WebhookVerificationError as exc:
            cr2_audit.emit(
                log_type="error",
                action="verify_webhook_hmac",
                target="/v1/power-events",
                result="failure",
                request=request,
                reason="invalid_or_expired_hmac_signature",
                http_status=401,
                message=f"Standard Webhooks verification rejected: {exc}",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc

        try:
            event = CloudEventPower.model_validate_json(raw_body)
        except ValidationError as exc:
            cr2_audit.emit(
                log_type="error",
                action="validate_power_cloudevent",
                target="/v1/power-events",
                result="failure",
                request=request,
                reason="invalid_cloudevent_schema",
                http_status=422,
                message="CloudEvents 1.0 schema validation failed",
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=exc.errors(),
            ) from exc

        res = await worker.process_event(event, webhook_id=webhook_id)
        if res.quarantined:
            cr2_audit.emit(
                log_type="error",
                action="enrich_power_event",
                target=f"/v1/power-events/{event.data.sensor_id}",
                result="failure",
                request=request,
                reason="unmapped_brick_sensor_quarantined",
                http_status=200,
                message=f"Quarantined unmapped sensor {event.data.sensor_id}",
            )
        elif event.data.alert_type == "POWER_LOSS" and not event.data.simulated and not res.deduplicated:
            cr2_audit.emit(
                log_type="alert_sent",
                action="dispatch_power_loss_alert",
                target=f"/v1/power-events/{event.data.sensor_id}",
                result="success",
                request=request,
                http_status=200,
                message=f"POWER_LOSS on {event.data.sensor_id} ({event.data.school_id}) enriched & published",
            )
        else:
            cr2_audit.emit(
                log_type="api_call",
                action="ingest_power_event",
                target=f"/v1/power-events/{event.data.sensor_id}",
                result="success",
                request=request,
                http_status=200,
                message=f"Processed {event.data.alert_type} ({res.status}) for {event.data.sensor_id}",
            )
        return res

    @app.get(
        "/v1/sensors",
        tags=["Inventory"],
        summary="List registered building sensors with Brick hierarchy mappings",
    )
    async def list_sensors(
        school_id: str | None = Query(default=None),
        subsystem: str | None = Query(default=None),
    ) -> dict[str, Any]:
        sensors = store.list_sensors(school_id=school_id, subsystem=subsystem)
        return {
            "count": len(sensors),
            "sensors": sensors,
        }

    @app.get(
        "/v1/sensors/{sensor_id}/status",
        tags=["Inventory"],
        summary="Get latest power status for a sensor enriched with Brick context",
    )
    async def get_sensor_status(sensor_id: str) -> dict[str, Any]:
        record = store.get_sensor_status(sensor_id)
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No telemetry recorded yet for sensor '{sensor_id}'.",
            )

        brick_ctx = BrickContext(
            site_uri=record["brick_site_uri"],
            building_uri=record["brick_building_uri"],
            floor_uri=record["brick_floor_uri"],
            room_uri=record["brick_room_uri"],
            equipment_uri=record["brick_equipment_uri"],
            equipment_class=record["brick_equipment_class"],
            points=BrickPointsContext(
                alarm_uri=record.get("alarm_point_uri"),
                status_uri=record.get("status_point_uri"),
                voltage_uri=record.get("voltage_point_uri"),
            ),
            ontology_version=record.get("ontology_version", cfg.ontology_version),
        )

        return {
            "sensor_id": record["sensor_id"],
            "school_id": record["school_id"],
            "power_status": record["power_status"],
            "alert_type": record["alert_type"],
            "severity": record["severity"],
            "voltage_v": record.get("voltage_v"),
            "is_simulated": bool(record["is_simulated"]),
            "last_event_id": record["last_event_id"],
            "last_event_time": _format_utc(record["last_event_time"]),
            "location": {
                "building_id": record.get("building_id"),
                "building_name": record.get("building_name"),
                "level": record.get("level"),
                "room_name": record.get("room_name"),
                "panel_name": record.get("panel_name"),
            },
            "brick_context": brick_ctx.model_dump(),
        }

    @app.get(
        "/v1/power-events",
        tags=["Historical Telemetry"],
        summary="Query historical enriched power events with cursor pagination",
    )
    async def list_power_events(
        school_id: str | None = Query(default=None),
        from_ts: datetime | None = Query(default=None, alias="from"),
        to_ts: datetime | None = Query(default=None, alias="to"),
        simulated: bool | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=500),
        cursor: str | None = Query(default=None),
    ) -> dict[str, Any]:
        rows, next_cursor = store.query_power_events(
            school_id=school_id,
            from_dt=from_ts,
            to_dt=to_ts,
            simulated=simulated,
            limit=limit,
            cursor=cursor,
        )
        return {
            "count": len(rows),
            "next_cursor": next_cursor,
            "events": [
                {
                    **r,
                    "event_time": _format_utc(r["event_time"]),
                }
                for r in rows
            ],
        }

    def _build_summary_response(
        rows: list[dict[str, Any]],
        granularity: Granularity,
        include_simulated: bool,
    ) -> BuildingSummaryResponse:
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No Gold datamart rollups found for the requested scope.",
            )
        # Group by the latest time_bucket matching the scope
        latest_bucket = _format_utc(rows[0]["time_bucket"])
        bucket_rows = [r for r in rows if _format_utc(r["time_bucket"]) == latest_bucket]
        first = bucket_rows[0]

        metrics = [
            EquipmentMetric(
                level=str(r["level"]),
                room_name=str(r["room_name"]),
                brick_room_uri=str(r["brick_room_uri"]),
                panel_name=str(r["panel_name"]),
                brick_equipment_uri=str(r["brick_equipment_uri"]),
                brick_class=str(r["brick_class"]),
                sensor_id=str(r["sensor_id"]),
                total_events=int(r["total_events"]),
                power_loss_count=int(r["power_loss_count"]),
                power_restored_count=int(r["power_restored_count"]),
                avg_voltage_v=round(float(r["avg_voltage_v"]), 2) if r.get("avg_voltage_v") is not None else None,
                min_voltage_v=round(float(r["min_voltage_v"]), 2) if r.get("min_voltage_v") is not None else None,
                latest_power_status=str(r["latest_power_status"]),
                downtime_seconds=int(r["downtime_seconds"]),
            )
            for r in bucket_rows
        ]

        return BuildingSummaryResponse(
            school_id=str(first["school_id"]),
            building_name=str(first["building_name"]),
            brick_building_uri=str(first["brick_building_uri"]),
            time_bucket=latest_bucket,
            granularity=granularity.value,
            is_simulated=bool(first["is_simulated"]) if include_simulated else False,
            metrics_by_equipment=metrics,
        )

    @app.get(
        "/v1/datamart/schools/{school_id}/summary",
        response_model=BuildingSummaryResponse,
        tags=["Gold Datamart"],
        summary="Query smart_building Gold rollups for a school (optionally filtered by building_id)",
    )
    async def get_school_datamart_summary(
        school_id: str,
        request: Request,
        building_id: str | None = Query(default=None),
        granularity: Granularity = Query(default=Granularity.HOURLY),
        include_simulated: bool = Query(default=False),
    ) -> BuildingSummaryResponse:
        rows = store.query_gold_rollups(
            school_id=school_id,
            building_id=building_id,
            granularity=granularity.value,
            include_simulated=include_simulated,
        )
        cr2_audit.emit(
            log_type="data_access",
            action="query_power_datamart",
            target=f"smart_building.gold_building_telemetry_rollups/{school_id}",
            result="success",
            request=request,
            http_status=200,
            message=f"Queried {granularity.value} power rollups for {school_id} ({len(rows)} rows)",
        )
        return _build_summary_response(rows, granularity, include_simulated)

    @app.get(
        "/v1/datamart/buildings/{building_id}/summary",
        response_model=BuildingSummaryResponse,
        tags=["Gold Datamart"],
        summary="Alias: query smart_building Gold rollups by building_id (or school_id)",
    )
    async def get_building_datamart_summary(
        building_id: str,
        request: Request,
        granularity: Granularity = Query(default=Granularity.HOURLY),
        include_simulated: bool = Query(default=False),
    ) -> BuildingSummaryResponse:
        rows = store.query_gold_rollups(
            building_id=building_id,
            granularity=granularity.value,
            include_simulated=include_simulated,
        )
        if not rows:
            rows = store.query_gold_rollups(
                school_id=building_id,
                granularity=granularity.value,
                include_simulated=include_simulated,
            )
        cr2_audit.emit(
            log_type="data_access",
            action="query_building_datamart",
            target=f"smart_building.gold_building_telemetry_rollups/{building_id}",
            result="success",
            request=request,
            http_status=200,
            message=f"Queried {granularity.value} building rollups for {building_id} ({len(rows)} rows)",
        )
        return _build_summary_response(rows, granularity, include_simulated)

    @app.get(
        "/v1/kg/assets/{asset_uri:path}/impact",
        tags=["Knowledge Graph"],
        summary="Traverse downstream blast radius (FEEDS*) from an asset in the CDE Knowledge Graph",
    )
    async def get_asset_impact(
        asset_uri: str,
        request: Request,
        relation_type: str = Query(default="FEEDS"),
        max_hops: int = Query(default=6, ge=1, le=12),
    ) -> dict[str, Any]:
        impacted = store.traverse_kg(
            asset_uri,
            direction="downstream",
            relation_type=relation_type,
            max_hops=max_hops,
        )
        cr2_audit.emit(
            log_type="data_access",
            action="query_kg_impact",
            target=asset_uri,
            result="success",
            request=request,
            http_status=200,
            message=f"Traversed downstream {relation_type} impact ({len(impacted)} assets)",
        )
        return {
            "asset_uri": asset_uri,
            "direction": "downstream",
            "relation_type": relation_type,
            "impacted_count": len(impacted),
            "impacted_assets": impacted,
        }

    @app.get(
        "/v1/kg/assets/{asset_uri:path}/root-cause",
        tags=["Knowledge Graph"],
        summary="Traverse upstream dependencies (FEEDS*) to trace probable root cause in the CDE Knowledge Graph",
    )
    async def get_asset_root_cause(
        asset_uri: str,
        request: Request,
        relation_type: str = Query(default="FEEDS"),
        max_hops: int = Query(default=6, ge=1, le=12),
    ) -> dict[str, Any]:
        upstream = store.traverse_kg(
            asset_uri,
            direction="upstream",
            relation_type=relation_type,
            max_hops=max_hops,
        )
        cr2_audit.emit(
            log_type="data_access",
            action="query_kg_root_cause",
            target=asset_uri,
            result="success",
            request=request,
            http_status=200,
            message=f"Traversed upstream {relation_type} root-cause ({len(upstream)} assets)",
        )
        return {
            "asset_uri": asset_uri,
            "direction": "upstream",
            "relation_type": relation_type,
            "upstream_count": len(upstream),
            "upstream_assets": upstream,
        }

    @app.post(
        "/v1/etl/run",
        tags=["Lakehouse ETL"],
        summary="Trigger on-demand Medallion ETL (Brick Dim -> Bronze -> Silver -> Gold)",
    )
    async def trigger_medallion_etl() -> dict[str, Any]:
        import polars as pl
        from etl.bronze_to_silver import run_bronze_to_silver_lake
        from etl.silver_to_gold import run_silver_to_gold_lake
        from scripts.sync_brick_mapping import extract_brick_mappings

        lake = worker.bronze_writer.lake
        mappings = extract_brick_mappings(Path(cfg.ontology_ttl_path))
        dim_uri = lake.write_parquet(
            pl.DataFrame(mappings),
            cfg.minio_bucket_curated,
            "building/dim_brick_entities.parquet",
        )
        b2s_stats = run_bronze_to_silver_lake(
            lake,
            bucket_raw=cfg.minio_bucket_raw,
            bucket_curated=cfg.minio_bucket_curated,
        )
        db_url = cfg.database_url if isinstance(store, PostgresStore) else None
        gold_rows = run_silver_to_gold_lake(
            lake,
            bucket_curated=cfg.minio_bucket_curated,
            bucket_publish=cfg.minio_bucket_publish,
            database_url=db_url,
        )
        if isinstance(store, MemoryStore) and gold_rows:
            store.upsert_gold_rollups(gold_rows)

        return {
            "status": "completed",
            "minio_enabled": cfg.minio_enabled,
            "storage_backend": cfg.storage_backend,
            "dim_parquet_uri": dim_uri,
            "bronze_to_silver": b2s_stats,
            "gold_rollups_written": len(gold_rows),
        }

    @app.post(
        "/v1/etl/run-bacnet",
        tags=["Lakehouse ETL"],
        summary="Enrich Optergy BACnet silver.bacnet_sensor_history with Brick ontology into smart_building Gold",
    )
    async def trigger_bacnet_brick_etl() -> dict[str, Any]:
        from etl.bacnet_to_smart_building import (
            compute_bacnet_gold_rollups,
            sync_bacnet_silver_to_smart_building,
        )

        if isinstance(store, PostgresStore):
            stats = sync_bacnet_silver_to_smart_building(
                database_url=cfg.database_url,
                lake=worker.bronze_writer.lake,
                bucket_publish=cfg.minio_bucket_publish,
            )
            return {"status": "completed", "storage_backend": "postgres", **stats}

        gold_rows = compute_bacnet_gold_rollups(store.bacnet_readings, list(store.mappings.values()))
        written = store.upsert_bacnet_gold_rollups(gold_rows)
        return {
            "status": "completed",
            "storage_backend": "memory",
            "readings_read": len(store.bacnet_readings),
            "gold_rollups_written": written,
        }

    @app.get(
        "/v1/datamart/bacnet/{site_code}/summary",
        tags=["Gold Datamart"],
        summary="Query Brick-enriched Optergy BACnet Gold rollups from smart_building",
    )
    async def get_bacnet_datamart_summary(
        site_code: str,
        granularity: Granularity = Query(default=Granularity.HOURLY),
    ) -> dict[str, Any]:
        rows = store.query_bacnet_gold_rollups(
            site_code=site_code,
            granularity=granularity.value,
        )
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No Brick-enriched BACnet Gold rollups found for site '{site_code}'.",
            )
        latest_bucket = _format_utc(rows[0]["time_bucket"])
        bucket_rows = [r for r in rows if _format_utc(r["time_bucket"]) == latest_bucket]
        first = bucket_rows[0]

        return {
            "site_code": str(first["site_code"]),
            "site_name": str(first["site_name"]),
            "building_name": str(first["building_name"]),
            "brick_building_uri": str(first["brick_building_uri"]),
            "time_bucket": latest_bucket,
            "granularity": granularity.value,
            "sensor_count": len(bucket_rows),
            "metrics_by_point": [
                {
                    "sensor_id": str(r["sensor_id"]),
                    "sensor_name": r.get("sensor_name"),
                    "bacnet_object_id": r.get("bacnet_object_id"),
                    "subsystem": str(r["subsystem"]),
                    "equipment_name": str(r["equipment_name"]),
                    "brick_equipment_uri": str(r["brick_equipment_uri"]),
                    "brick_equipment_class": str(r["brick_equipment_class"]),
                    "brick_point_uri": str(r["brick_point_uri"]),
                    "brick_point_class": str(r["brick_point_class"]),
                    "metric": r.get("metric"),
                    "unit": r.get("unit"),
                    "reading_count": int(r["reading_count"]),
                    "avg_value": r.get("avg_value"),
                    "min_value": r.get("min_value"),
                    "max_value": r.get("max_value"),
                    "latest_value": r.get("latest_value"),
                    "latest_display_text": r.get("latest_display_text"),
                    "latest_severity": str(r["latest_severity"]),
                    "alarm_count": int(r["alarm_count"]),
                    "triggered_count": int(r["triggered_count"]),
                }
                for r in bucket_rows
            ],
        }

    @app.post(
        "/v1/proscalar/events",
        tags=["Proscalar Access & Fire"],
        summary="Ingest native Proscalar webhook (event.publish / alarm.publish), enrich with Brick & correlate faults",
    )
    async def ingest_proscalar_event(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        from etl.proscalar_to_smart_building import normalize_proscalar_webhook

        mappings = store.list_all_mappings()
        norm = normalize_proscalar_webhook(payload, mappings)

        bronze_key = worker.bronze_writer.write_proscalar_raw_event(
            payload, norm["event_time"], norm["event_id"]
        )
        inserted = store.insert_proscalar_raw(
            {
                "event_id": norm["event_id"],
                "webhook_type": norm["webhook_type"],
                "event_code": norm["event_code"],
                "event_source_name": norm["event_source_name"],
                "event_point_name": norm["event_point_name"],
                "event_time": norm["event_time"],
                "s3_object_key": bronze_key,
                "raw_payload": payload,
                "is_quarantined": norm["is_quarantined"],
                "quarantine_reason": norm["quarantine_reason"],
            }
        )
        if not inserted:
            return {
                "status": "duplicate",
                "deduplicated": True,
                "event_id": norm["event_id"],
                "event_code": norm["event_code"],
            }

        if norm["is_quarantined"]:
            cr2_audit.emit(
                log_type="error",
                action="enrich_proscalar_event",
                target=f"/v1/proscalar/events/{norm['event_code']}",
                result="failure",
                request=request,
                reason="unmapped_proscalar_point_quarantined",
                http_status=200,
                message=str(norm["quarantine_reason"]),
            )
            return {
                "status": "quarantined",
                "deduplicated": False,
                "event_id": norm["event_id"],
                "event_code": norm["event_code"],
                "quarantined": True,
                "quarantine_reason": norm["quarantine_reason"],
            }

        store.insert_proscalar_silver(norm)
        refresh_stats = (
            store.refresh_proscalar_and_correlations(
                lake=worker.bronze_writer.lake,
                bucket_publish=cfg.minio_bucket_publish,
            )
            if isinstance(store, PostgresStore)
            else store.refresh_proscalar_and_correlations()
        )
        related_corrs = [
            c
            for c in store.query_cross_vertical_correlations(limit=20)
            if c["symptom_event_id"] == norm["event_id"]
        ]
        is_alert = len(related_corrs) > 0 or norm["severity"] == "critical"
        cr2_audit.emit(
            log_type="alert_sent" if is_alert else "api_call",
            action="correlate_proscalar_alarm" if related_corrs else "ingest_proscalar_event",
            target=f"/v1/proscalar/events/{norm['sensor_id']}",
            result="success",
            request=request,
            http_status=200,
            message=f"Proscalar code {norm['event_code']} on {norm['equipment_name']} (correlations={len(related_corrs)})",
        )

        return {
            "status": "accepted",
            "deduplicated": False,
            "event_id": norm["event_id"],
            "event_code": norm["event_code"],
            "event_category": norm["event_category"],
            "severity": norm["severity"],
            "state": norm["state"],
            "brick_context": {
                "building_uri": norm["brick_building_uri"],
                "room_uri": norm["brick_room_uri"],
                "equipment_uri": norm["brick_equipment_uri"],
                "equipment_class": norm["brick_equipment_class"],
                "point_uri": norm["brick_point_uri"],
                "point_class": norm["brick_point_class"],
                "subsystem": norm["subsystem"],
            },
            "correlations_detected": len(related_corrs),
            "root_cause_correlations": related_corrs,
            "refresh": refresh_stats,
        }

    @app.post(
        "/v1/etl/run-proscalar",
        tags=["Lakehouse ETL"],
        summary="Recompute Proscalar Brick Gold rollups and cross-vertical fault correlations",
    )
    async def trigger_proscalar_brick_etl(
        window_seconds: int = Query(default=900, ge=60, le=86400),
    ) -> dict[str, Any]:
        if isinstance(store, PostgresStore):
            stats = store.refresh_proscalar_and_correlations(
                lake=worker.bronze_writer.lake,
                bucket_publish=cfg.minio_bucket_publish,
                window_seconds=window_seconds,
            )
            return {"status": "completed", "storage_backend": "postgres", **stats}

        stats = store.refresh_proscalar_and_correlations(window_seconds=window_seconds)
        return {"status": "completed", "storage_backend": "memory", **stats}

    @app.get(
        "/v1/datamart/proscalar/{school_id}/summary",
        tags=["Gold Datamart"],
        summary="Query Brick-enriched Proscalar Access & Fire Gold rollups from smart_building",
    )
    async def get_proscalar_datamart_summary(
        school_id: str,
        granularity: Granularity = Query(default=Granularity.HOURLY),
    ) -> dict[str, Any]:
        rows = store.query_proscalar_gold_rollups(
            school_id=school_id,
            granularity=granularity.value,
        )
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No Brick-enriched Proscalar Gold rollups found for '{school_id}'.",
            )
        latest_bucket = _format_utc(rows[0]["time_bucket"])
        bucket_rows = [r for r in rows if _format_utc(r["time_bucket"]) == latest_bucket]
        first = bucket_rows[0]
        return {
            "school_id": str(first["school_id"]),
            "building_name": str(first["building_name"]),
            "brick_building_uri": str(first["brick_building_uri"]),
            "time_bucket": latest_bucket,
            "granularity": granularity.value,
            "point_count": len(bucket_rows),
            "metrics_by_point": [
                {
                    "sensor_id": str(r["sensor_id"]),
                    "subsystem": str(r["subsystem"]),
                    "equipment_name": str(r["equipment_name"]),
                    "brick_equipment_uri": str(r["brick_equipment_uri"]),
                    "brick_equipment_class": str(r["brick_equipment_class"]),
                    "brick_point_uri": str(r["brick_point_uri"]),
                    "brick_point_class": str(r["brick_point_class"]),
                    "total_events": int(r["total_events"]),
                    "active_alarm_count": int(r["active_alarm_count"]),
                    "door_forced_count": int(r["door_forced_count"]),
                    "tamper_count": int(r["tamper_count"]),
                    "fire_alarm_count": int(r["fire_alarm_count"]),
                    "power_fail_count": int(r["power_fail_count"]),
                    "emergency_release_count": int(r["emergency_release_count"]),
                    "latest_event_code": r.get("latest_event_code"),
                    "latest_state": r.get("latest_state"),
                    "latest_severity": r.get("latest_severity"),
                }
                for r in bucket_rows
            ],
        }

    @app.get(
        "/v1/kg/correlations",
        tags=["Knowledge Graph"],
        summary="Query cross-vertical Building Power -> Proscalar Security/Fire root-cause correlations",
    )
    async def list_cross_vertical_correlations(
        confidence: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        rows = store.query_cross_vertical_correlations(confidence=confidence, limit=limit)
        formatted = []
        for r in rows:
            formatted.append(
                {
                    **r,
                    "root_cause_time": _format_utc(r["root_cause_time"]),
                    "symptom_time": _format_utc(r["symptom_time"]),
                }
            )
        return {
            "count": len(formatted),
            "correlations": formatted,
        }

    @app.post(
        "/v1/sicc/events",
        tags=["SICC Video Analytics"],
        summary="Ingest native SICC (SOV @ 38ALT) Video Analytics payload, enrich with Brick & correlate faults",
    )
    async def ingest_sicc_va_event(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        from etl.sicc_to_smart_building import normalize_sicc_va_event

        mappings = store.list_all_mappings()
        norm = normalize_sicc_va_event(payload, mappings)

        bronze_key = worker.bronze_writer.write_sicc_raw_event(
            payload, norm["event_time"], norm["event_id"]
        )
        inserted = store.insert_sicc_raw(
            {
                "event_id": norm["event_id"],
                "site_name": norm["site_name"],
                "incident_type": norm["incident_type"],
                "device_name": norm["device_name"],
                "camera_name": norm["camera_name"],
                "webhook_id": norm["webhook_id"],
                "mode": norm["mode"],
                "event_time": norm["event_time"],
                "s3_object_key": bronze_key,
                "raw_payload": payload,
                "is_quarantined": norm["is_quarantined"],
                "quarantine_reason": norm["quarantine_reason"],
            }
        )
        if not inserted:
            return {
                "status": "duplicate",
                "deduplicated": True,
                "event_id": norm["event_id"],
                "incident_type": norm["incident_type"],
            }

        if norm["is_quarantined"]:
            cr2_audit.emit(
                log_type="error",
                action="enrich_sicc_va_event",
                target=f"/v1/sicc/events/{norm['incident_type']}",
                result="failure",
                request=request,
                reason="unmapped_sicc_va_webhook_quarantined",
                http_status=200,
                message=str(norm["quarantine_reason"]),
            )
            return {
                "status": "quarantined",
                "deduplicated": False,
                "event_id": norm["event_id"],
                "incident_type": norm["incident_type"],
                "quarantined": True,
                "quarantine_reason": norm["quarantine_reason"],
            }

        store.insert_sicc_silver(norm)
        refresh_stats = (
            store.refresh_sicc_and_correlations(
                lake=worker.bronze_writer.lake,
                bucket_publish=cfg.minio_bucket_publish,
            )
            if isinstance(store, PostgresStore)
            else store.refresh_sicc_and_correlations()
        )
        related_corrs = [
            c
            for c in store.query_cross_vertical_correlations(limit=25)
            if c["symptom_event_id"] == norm["event_id"] or c["root_cause_event_id"] == norm["event_id"]
        ]
        is_alert = len(related_corrs) > 0 or norm["incident_type"] in ("FIRE", "SMOKING", "INTRUSION", "CAMERA_OFFLINE")
        cr2_audit.emit(
            log_type="alert_sent" if is_alert else "api_call",
            action="correlate_sicc_va_alert" if related_corrs else "ingest_sicc_va_event",
            target=f"/v1/sicc/events/{norm['sensor_id']}",
            result="success",
            request=request,
            http_status=200,
            message=f"SICC VA {norm['incident_type']} on {norm['camera_name']} (correlations={len(related_corrs)})",
        )

        return {
            "status": "accepted",
            "deduplicated": False,
            "event_id": norm["event_id"],
            "site_code": norm["site_code"],
            "incident_type": norm["incident_type"],
            "event_category": norm["event_category"],
            "severity": norm["severity"],
            "camera_name": norm["camera_name"],
            "brick_context": {
                "building_uri": norm["brick_building_uri"],
                "room_uri": norm["brick_room_uri"],
                "equipment_uri": norm["brick_equipment_uri"],
                "equipment_class": norm["brick_equipment_class"],
                "point_uri": norm["brick_point_uri"],
                "point_class": norm["brick_point_class"],
                "subsystem": norm["subsystem"],
            },
            "correlations_detected": len(related_corrs),
            "root_cause_correlations": related_corrs,
            "refresh": refresh_stats,
        }

    @app.post(
        "/v1/etl/run-sicc",
        tags=["Lakehouse ETL"],
        summary="Recompute SICC Video Analytics Brick Gold rollups and cross-vertical correlations",
    )
    async def trigger_sicc_brick_etl(
        window_seconds: int = Query(default=900, ge=60, le=86400),
    ) -> dict[str, Any]:
        if isinstance(store, PostgresStore):
            stats = store.refresh_sicc_and_correlations(
                lake=worker.bronze_writer.lake,
                bucket_publish=cfg.minio_bucket_publish,
                window_seconds=window_seconds,
            )
            return {"status": "completed", "storage_backend": "postgres", **stats}

        stats = store.refresh_sicc_and_correlations(window_seconds=window_seconds)
        return {"status": "completed", "storage_backend": "memory", **stats}

    @app.get(
        "/v1/datamart/sicc/{site_code}/summary",
        tags=["Gold Datamart"],
        summary="Query Brick-enriched SICC Video Analytics Gold rollups from smart_building",
    )
    async def get_sicc_datamart_summary(
        site_code: str,
        granularity: Granularity = Query(default=Granularity.HOURLY),
    ) -> dict[str, Any]:
        rows = store.query_sicc_gold_rollups(
            site_code=site_code,
            granularity=granularity.value,
        )
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No Brick-enriched SICC VA Gold rollups found for '{site_code}'.",
            )
        latest_bucket = _format_utc(rows[0]["time_bucket"])
        bucket_rows = [r for r in rows if _format_utc(r["time_bucket"]) == latest_bucket]
        first = bucket_rows[0]
        return {
            "site_code": str(first["site_code"]),
            "site_name": str(first["site_name"]),
            "building_name": str(first["building_name"]),
            "brick_building_uri": str(first["brick_building_uri"]),
            "time_bucket": latest_bucket,
            "granularity": granularity.value,
            "point_count": len(bucket_rows),
            "metrics_by_point": [
                {
                    "sensor_id": str(r["sensor_id"]),
                    "subsystem": str(r["subsystem"]),
                    "level": str(r["level"]),
                    "room_name": str(r["room_name"]),
                    "brick_room_uri": str(r["brick_room_uri"]),
                    "camera_name": str(r["camera_name"]),
                    "brick_equipment_uri": str(r["brick_equipment_uri"]),
                    "brick_equipment_class": str(r["brick_equipment_class"]),
                    "brick_point_uri": str(r["brick_point_uri"]),
                    "brick_point_class": str(r["brick_point_class"]),
                    "total_events": int(r["total_events"]),
                    "fire_count": int(r["fire_count"]),
                    "smoking_count": int(r["smoking_count"]),
                    "intrusion_count": int(r["intrusion_count"]),
                    "crowding_count": int(r["crowding_count"]),
                    "loitering_count": int(r["loitering_count"]),
                    "illegal_parking_count": int(r["illegal_parking_count"]),
                    "latest_incident_type": r.get("latest_incident_type"),
                    "latest_severity": r.get("latest_severity"),
                }
                for r in bucket_rows
            ],
        }

    # -------------------------------------------------------------------------
    # Niagara Power & Fire Monitoring (MoE Boys & Girls Schools) + Digital Twin
    # -------------------------------------------------------------------------

    async def _handle_niagara_ingest(
        request: Request,
        school_override: str | None = None,
        x_simulated: bool = False,
        x_school_id: str | None = None,
    ) -> NiagaraIngestResponse:
        raw_body = await request.body()
        effective_school = school_override or x_school_id
        try:
            res = await niagara.ingest_raw_body(
                raw_body,
                school_override=effective_school,
                simulated=bool(x_simulated),
            )
        except ValueError as exc:
            cr2_audit.emit(
                log_type="error",
                action="ingest_niagara_power_status",
                target=request.url.path,
                result="failure",
                request=request,
                reason="invalid_niagara_payload",
                http_status=422,
                message=str(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        for s_res in res.schools:
            is_alert = s_res.overall_status in ("CRITICAL", "WARNING") and s_res.state_changes_detected > 0 and not res.is_simulated
            cr2_audit.emit(
                log_type="alert_sent" if is_alert else "api_call",
                action="niagara_power_alert" if is_alert else "ingest_niagara_power_status",
                target=f"/v1/niagara/power-status/{s_res.school_id}",
                result="success",
                request=request,
                http_status=200,
                message=(
                    f"Niagara {s_res.school_id}: status={s_res.overall_status}, "
                    f"power_mode={s_res.power_mode}, cov_changes={s_res.state_changes_detected}"
                ),
            )
        for al in res.alarms:
            if al.deduplicated:
                continue
            is_active = al.lifecycle_status == "ACTIVE" and not res.is_simulated
            cr2_audit.emit(
                log_type="alert_sent" if is_active else "api_call",
                action="niagara_alarm_raised" if is_active else "niagara_alarm_cleared",
                target=f"/v1/niagara/alarms/{al.uuid}",
                result="success",
                request=request,
                http_status=200,
                message=(
                    f"Niagara Alarm {al.school_id}/{al.sensor_id} ({al.source_state}, "
                    f"uuid={al.uuid}): {al.alarm_message}"
                ),
            )
        return res

    @app.post(
        "/v1/niagara/power-status",
        response_model=NiagaraIngestResponse,
        tags=["Niagara Power Monitoring"],
        summary="Ingest Niagara real-time snapshot, 10-field alarm, or combined {RealTime}{Alarm} stream",
    )
    async def ingest_niagara_power_status(
        request: Request,
        x_simulated: bool = Header(default=False, alias="X-Simulated"),
        x_school_id: str | None = Header(default=None, alias="X-School-Id"),
    ) -> NiagaraIngestResponse:
        return await _handle_niagara_ingest(
            request,
            x_simulated=x_simulated,
            x_school_id=x_school_id,
        )

    @app.post(
        "/v1/niagara/power-status/{school_id}",
        response_model=NiagaraIngestResponse,
        tags=["Niagara Power Monitoring"],
        summary="Ingest Niagara real-time snapshot, standalone alarm, or combined payload for one school",
    )
    async def ingest_niagara_power_status_for_school(
        school_id: str,
        request: Request,
        x_simulated: bool = Header(default=False, alias="X-Simulated"),
    ) -> NiagaraIngestResponse:
        return await _handle_niagara_ingest(
            request,
            school_override=school_id,
            x_simulated=x_simulated,
        )

    @app.get(
        "/v1/niagara/alarms",
        tags=["Niagara Power Monitoring", "Digital Twin"],
        summary="List correlated Niagara alarm lifecycles & D15.1.3 grouped open_sources for Digital Twin",
    )
    async def list_niagara_alarms(
        request: Request,
        school_id: str | None = Query(default=None),
        sensor_id: str | None = Query(default=None),
        active_only: bool = Query(default=False),
        source_state: str | None = Query(default=None),
        ack_state: str | None = Query(default=None),
        panel_group: str | None = Query(default=None, description="Filter by panel_group: mains, ups_output, fire_alarm_panel, other"),
        alert_category: str | None = Query(default=None, description="Filter by MAINS_POWER_LOSS, UPS_OUTPUT_LOSS, FIRE_ALARM, FACP_POWER_LOSS"),
        simulated: bool | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        alarms = niagara.list_alarms(
            school_id=school_id,
            sensor_id=sensor_id,
            active_only=active_only,
            source_state=source_state,
            ack_state=ack_state,
            panel_group=panel_group,
            alert_category=alert_category,
            simulated=simulated,
            limit=limit,
        )
        active_count = sum(1 for a in alarms if a.lifecycle_status == "ACTIVE")
        summary = niagara.summarize_open_alarm_sources(alarms)
        cr2_audit.emit(
            log_type="data_access",
            action="query_niagara_alarms",
            target="/v1/niagara/alarms",
            result="success",
            request=request,
            http_status=200,
            message=(
                f"Served {len(alarms)} correlated Niagara alarms "
                f"(active={active_count}, open_sources={summary['open_sources_count']}, unacked={summary['unacked_count']})"
            ),
        )
        return {
            "count": len(alarms),
            "active_count": active_count,
            "open_sources_count": summary["open_sources_count"],
            "open_alarms_count": summary["open_alarms_count"],
            "unacked_count": summary["unacked_count"],
            "open_sources": summary["open_sources"],
            "alarms": [a.model_dump(mode="json", exclude={"deduplicated", "mqtt_published_topics"}) for a in alarms],
        }

    @app.post(
        "/v1/niagara/alarms/ack-all",
        tags=["Niagara Power Monitoring", "Digital Twin"],
        summary="Acknowledge all unacknowledged Niagara alarms for a school or panel group (D15.1.3 Acknowledge all)",
    )
    async def ack_all_niagara_alarms_endpoint(
        body: NiagaraAlarmAckAllRequest,
        request: Request,
    ) -> dict[str, Any]:
        res = await niagara.ack_all_alarms(
            school_id=body.school_id,
            panel_group=body.panel_group,
            acked_by=body.acked_by,
            note=body.note,
        )
        cr2_audit.emit(
            log_type="admin_change",
            action="ack_all_niagara_alarms",
            target="/v1/niagara/alarms/ack-all",
            result="success",
            request=request,
            http_status=200,
            message=(
                f"Acknowledged {res['acknowledged_count']} Niagara alarm(s) "
                f"(school={res['school_id']}, panel_group={body.panel_group}, by={body.acked_by})"
            ),
        )
        return res

    @app.post(
        "/v1/niagara/alarms/{alarm_uuid}/ack",
        tags=["Niagara Power Monitoring", "Digital Twin"],
        summary="Acknowledge a single correlated Niagara alarm by uuid (D15.1.3 / D15.2.1 / D15.3.1)",
    )
    async def ack_niagara_alarm_endpoint(
        alarm_uuid: str,
        body: NiagaraAlarmAckRequest,
        request: Request,
    ) -> dict[str, Any]:
        try:
            res = await niagara.ack_alarm(
                alarm_uuid,
                acked_by=body.acked_by,
                note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        cr2_audit.emit(
            log_type="admin_change",
            action="ack_niagara_alarm",
            target=f"/v1/niagara/alarms/{alarm_uuid}/ack",
            result="success",
            request=request,
            http_status=200,
            message=f"Acknowledged Niagara alarm uuid={alarm_uuid} by {body.acked_by}",
        )
        return res

    @app.get(
        "/v1/schools/power-status",
        tags=["Niagara Power Monitoring", "Digital Twin"],
        summary="Get latest aggregated power & fire status for all MoE Niagara schools (Digital Twin reconciliation)",
    )
    async def list_all_schools_power_status(request: Request) -> dict[str, Any]:
        schools = niagara.list_all_school_statuses()
        cr2_audit.emit(
            log_type="data_access",
            action="query_all_schools_power_status",
            target="/v1/schools/power-status",
            result="success",
            request=request,
            http_status=200,
            message=f"Served aggregated power status for {len(schools)} schools",
        )
        return {
            "count": len(schools),
            "schools": [s.model_dump(mode="json") for s in schools],
        }

    @app.get(
        "/v1/schools/{school_id}/power-status",
        response_model=SchoolPowerStatusResponse,
        tags=["Niagara Power Monitoring", "Digital Twin"],
        summary="Get latest aggregated 8-point power & fire status for one school (Digital Twin snapshot)",
    )
    async def get_school_power_status(school_id: str, request: Request) -> SchoolPowerStatusResponse:
        try:
            snapshot = niagara.get_school_status(school_id)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc

        cr2_audit.emit(
            log_type="data_access",
            action="query_school_power_status",
            target=f"/v1/schools/{snapshot.school_id}/power-status",
            result="success",
            request=request,
            http_status=200,
            message=f"Served power status for {snapshot.school_id} ({snapshot.overall_status})",
        )
        return snapshot

    # -------------------------------------------------------------------------
    # HikCentral Pro (Hikvision) Access Control — Webhook, DT, Data Mart & HCP
    # -------------------------------------------------------------------------

    async def _handle_hikvision_webhook(
        payload: dict[str, Any],
        request: Request,
        school_override: str | None = None,
        x_simulated: bool = False,
        token: str | None = None,
    ) -> HikvisionWebhookResponse:
        simulated = bool(x_simulated or payload.get("simulated", False))
        try:
            res = await hikvision.ingest_webhook(
                payload,
                school_override=school_override,
                simulated=simulated,
                token_header=token,
            )
        except PermissionError as exc:
            cr2_audit.emit(
                log_type="error",
                action="verify_hikvision_token",
                target=request.url.path,
                result="failure",
                request=request,
                reason="invalid_hikvision_webhook_token",
                http_status=401,
                message=str(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            cr2_audit.emit(
                log_type="error",
                action="ingest_hikvision_events",
                target=request.url.path,
                result="failure",
                request=request,
                reason="invalid_hikvision_payload",
                http_status=422,
                message=str(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        has_critical = any(
            e.status == "accepted" and not e.is_history and e.severity in ("HIGH", "CRITICAL")
            for e in res.events
        )
        cr2_audit.emit(
            log_type="alert_sent" if (has_critical and not simulated) else "api_call",
            action="hikvision_access_alarm" if has_critical else "ingest_hikvision_events",
            target=request.url.path,
            result="success",
            request=request,
            http_status=200,
            message=f"HikCentral webhook: processed={res.processed}, deduplicated={res.deduplicated}, is_history={res.is_history}",
        )
        return res

    @app.post(
        "/v1/hikvision/events",
        response_model=HikvisionWebhookResponse,
        tags=["Hikvision Access Control"],
        summary="Receive HikCentral Pro OnEventNotify webhook (event_acs), persist to Data Mart & push to MQ",
    )
    async def ingest_hikvision_events(
        payload: dict[str, Any],
        request: Request,
        x_simulated: bool = Header(default=False, alias="X-Simulated"),
        token: str | None = Header(default=None, alias="token"),
    ) -> HikvisionWebhookResponse:
        return await _handle_hikvision_webhook(
            payload, request, x_simulated=x_simulated, token=token
        )

    @app.post(
        "/v1/hikvision/events/{school_id}",
        response_model=HikvisionWebhookResponse,
        tags=["Hikvision Access Control"],
        summary="Receive HikCentral Pro webhook scoped to a specific school (MOE_BOYS_SCHOOL / MOE_GIRLS_SCHOOL)",
    )
    async def ingest_hikvision_events_for_school(
        school_id: str,
        payload: dict[str, Any],
        request: Request,
        x_simulated: bool = Header(default=False, alias="X-Simulated"),
        token: str | None = Header(default=None, alias="token"),
    ) -> HikvisionWebhookResponse:
        return await _handle_hikvision_webhook(
            payload,
            request,
            school_override=school_id,
            x_simulated=x_simulated,
            token=token,
        )

    @app.get(
        "/v1/hikvision/doors/status",
        tags=["Hikvision Access Control", "Digital Twin"],
        summary="Get latest HikCentral door status snapshot (optionally filtered by school_id)",
    )
    async def get_hikvision_doors_status(
        request: Request,
        school_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        if school_id:
            snap = hikvision.build_school_doors_snapshot(school_id)
            cr2_audit.emit(
                log_type="data_access",
                action="query_hikvision_doors_status",
                target=f"/v1/hikvision/doors/status?school_id={school_id}",
                result="success",
                request=request,
                http_status=200,
                message=f"Served door status for {school_id} ({snap['door_count']} doors)",
            )
            return snap

        rows = store.list_door_latest_statuses()
        school_ids = sorted({r["school_id"] for r in rows} | {"MOE_BOYS_SCHOOL", "MOE_GIRLS_SCHOOL"})
        schools = [hikvision.build_school_doors_snapshot(sid) for sid in school_ids]
        return {"count": len(schools), "schools": schools}

    @app.get(
        "/v1/hikvision/events",
        tags=["Hikvision Access Control", "Historical Telemetry"],
        summary="Query historical HikCentral access swipes and door alarms from Silver Data Mart",
    )
    async def list_hikvision_events(
        school_id: str | None = Query(default=None),
        door_id: str | None = Query(default=None),
        event_category: str | None = Query(default=None),
        simulated: bool | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        rows = store.query_hikvision_events(
            school_id=school_id,
            door_id=door_id,
            event_category=event_category,
            simulated=simulated,
            limit=limit,
        )
        return {
            "count": len(rows),
            "events": [
                {
                    **r,
                    "happen_time": _format_utc(r["happen_time"]),
                }
                for r in rows
            ],
        }

    @app.get(
        "/v1/datamart/hikvision/{school_id}/summary",
        tags=["Hikvision Access Control", "Gold Datamart"],
        summary="Query Gold HikCentral access & door alarm KPI rollups from smart_building",
    )
    async def get_hikvision_datamart_summary(
        school_id: str,
        granularity: Granularity = Query(default=Granularity.HOURLY),
        include_simulated: bool = Query(default=False),
    ) -> dict[str, Any]:
        rows = store.query_hikvision_gold_rollups(
            school_id=school_id,
            granularity=granularity.value,
            include_simulated=include_simulated,
        )
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No Hikvision Access Gold rollups found for school '{school_id}'.",
            )
        latest_bucket = _format_utc(rows[0]["time_bucket"])
        bucket_rows = [r for r in rows if _format_utc(r["time_bucket"]) == latest_bucket]
        return {
            "school_id": school_id,
            "time_bucket": latest_bucket,
            "granularity": granularity.value,
            "door_count": len(bucket_rows),
            "metrics_by_door": [
                {
                    "door_id": str(r["door_id"]),
                    "door_name": str(r["door_name"]),
                    "brick_equipment_uri": r.get("brick_equipment_uri"),
                    "total_events": int(r["total_events"]),
                    "granted_count": int(r["granted_count"]),
                    "denied_count": int(r["denied_count"]),
                    "forced_open_count": int(r["forced_open_count"]),
                    "tailgating_count": int(r["tailgating_count"]),
                    "door_alarm_count": int(r["door_alarm_count"]),
                    "latest_door_state": str(r["latest_door_state"]),
                    "latest_event_type": r.get("latest_event_type"),
                    "latest_severity": str(r["latest_severity"]),
                }
                for r in bucket_rows
            ],
        }

    @app.post(
        "/v1/hikvision/doors/{door_id}/control",
        tags=["Hikvision Access Control"],
        summary="Proxy remote door control command to HikCentral OpenAPI (/acs/v1/door/doControl)",
    )
    async def control_hikvision_door(
        door_id: str,
        body: HikvisionDoorControlRequest,
        request: Request,
    ) -> dict[str, Any]:
        if not hikvision.client.is_configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="HikCentral outbound OpenAPI client is not configured (set HIKVISION_ENABLED=true & HCP credentials).",
            )
        index_code = door_id.replace("HIK-DOOR-", "")
        resp = await hikvision.client.control_door(
            [index_code],
            control_type=body.control_type,
            control_direction=body.control_direction,
        )
        cr2_audit.emit(
            log_type="admin_change",
            action="hikvision_door_control",
            target=f"/v1/hikvision/doors/{door_id}/control",
            result="success",
            request=request,
            http_status=200,
            message=f"Door {door_id} controlType={body.control_type}, direction={body.control_direction}",
        )
        return {"door_id": door_id, "hcp_response": resp}

    @app.get(
        "/v1/hikvision/events/{event_id}/picture",
        tags=["Hikvision Access Control"],
        summary="Fetch Base64 capture snapshot from HikCentral OpenAPI for an event's picUri",
    )
    async def get_hikvision_event_picture(
        event_id: str,
        domain_id: str = Query(default="0"),
    ) -> dict[str, Any]:
        ev = store.get_hikvision_event(event_id)
        if not ev:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Event '{event_id}' not found.")
        pic_uri = ev.get("pic_uri")
        if not pic_uri:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Event '{event_id}' has no picUri.")
        if not hikvision.client.is_configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="HikCentral outbound OpenAPI client is not configured.",
            )
        resp = await hikvision.client.fetch_event_picture(pic_uri, domain_id=domain_id)
        return {"event_id": event_id, "pic_uri": pic_uri, "hcp_response": resp}

    # -------------------------------------------------------------------------
    # Navori QL SaaS Digital Signage (Fleet-Wide Inventory, Playlists & Control)
    # -------------------------------------------------------------------------

    @app.get(
        "/v1/signage/players",
        response_model=SignageFleetSnapshot,
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Get fleet-wide signage inventory, D16.1.1 KPIs (online/offline/alert/routine) & floor filter",
    )
    async def list_signage_players(
        request: Request,
        group_id: int | None = Query(default=None),
        mapped_only: bool = Query(default=False),
        floor: str | None = Query(default=None, description="Optional LLD floor filter (e.g. Compound, GF, FF, SF, Roof)"),
    ) -> SignageFleetSnapshot:
        snap = signage.build_fleet_snapshot(group_id=group_id, mapped_only=mapped_only, floor=floor)
        cr2_audit.emit(
            log_type="data_access",
            action="query_signage_players",
            target="/v1/signage/players",
            result="success",
            request=request,
            http_status=200,
            message=(
                f"Served signage fleet: total={snap.total_count}, online={snap.online_count}, "
                f"alerting={snap.showing_alert_count}, routine={snap.routine_content_count}"
            ),
        )
        return snap

    @app.get(
        "/v1/signage/players/{player_id}",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Single-click node detail (D16.2.1–D16.2.4): live state, playlist loop, alerts, LLD metadata & playback",
    )
    async def get_signage_player_detail(
        player_id: int,
        request: Request,
        include_playback: bool = Query(default=True),
    ) -> dict[str, Any]:
        try:
            detail = await signage.get_player_detail(player_id, include_playback=include_playback)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        cr2_audit.emit(
            log_type="data_access",
            action="query_signage_player_detail",
            target=f"/v1/signage/players/{player_id}",
            result="success",
            request=request,
            http_status=200,
            message=f"Served signage detail for player {player_id} (source={detail['source']})",
        )
        return detail

    @app.put(
        "/v1/signage/players/{player_id}/metadata",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Upsert optional LLD / as-built metadata (screen_code, floor, location, zone, nearest_camera_id, 2D plan x/y)",
    )
    async def upsert_signage_player_metadata(
        player_id: int,
        body: SignagePlayerMetadataRequest,
        request: Request,
    ) -> dict[str, Any]:
        res = await signage.set_player_metadata(player_id, body.model_dump(exclude_none=True))
        cr2_audit.emit(
            log_type="admin_change",
            action="upsert_signage_player_metadata",
            target=f"/v1/signage/players/{player_id}/metadata",
            result="success",
            request=request,
            http_status=200,
            message=f"Updated LLD metadata for signage player {player_id} (code={body.screen_code}, floor={body.floor})",
        )
        return res

    @app.post(
        "/v1/signage/playlists/{playlist_id}/preview",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Upload & cache slide preview image in MinIO (raw image/* body or JSON image_base64)",
    )
    async def upload_signage_playlist_preview(
        playlist_id: int,
        request: Request,
        caption: str | None = Query(default=None),
    ) -> dict[str, Any]:
        import base64 as _b64
        import json as _json

        raw_bytes = await request.body()
        req_ct = (request.headers.get("content-type") or "image/png").split(";")[0].strip().lower()
        img_bytes: bytes
        img_ct = req_ct
        img_caption = caption

        if req_ct == "application/json":
            try:
                parsed = _json.loads(raw_bytes.decode("utf-8-sig"))
                b64_str = str(parsed.get("image_base64") or "")
                if "," in b64_str and b64_str.lower().startswith("data:"):
                    header_part, b64_str = b64_str.split(",", 1)
                    if ";" in header_part:
                        img_ct = header_part[5:].split(";", 1)[0].strip().lower()
                img_bytes = _b64.b64decode(b64_str)
                img_ct = str(parsed.get("content_type") or img_ct or "image/png")
                img_caption = parsed.get("caption") or img_caption
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid JSON preview payload (expected image_base64): {exc}",
                ) from exc
        else:
            img_bytes = raw_bytes
            if not img_ct.startswith("image/"):
                img_ct = "image/png"

        try:
            res = await signage.save_playlist_preview(
                playlist_id=playlist_id,
                data=img_bytes,
                content_type=img_ct,
                caption=img_caption,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

        cr2_audit.emit(
            log_type="admin_change",
            action="upload_signage_playlist_preview",
            target=f"/v1/signage/playlists/{playlist_id}/preview",
            result="success",
            request=request,
            http_status=200,
            message=f"Cached preview for playlist {playlist_id} ({res['file_size_bytes']} bytes, {res['content_type']})",
        )
        return res

    @app.get(
        "/v1/signage/playlists/{playlist_id}/preview",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Serve cached playlist slide preview image from MinIO lake-publish",
    )
    async def get_signage_playlist_preview(playlist_id: int) -> Response:
        try:
            data, content_type, _rec = signage.get_playlist_preview(playlist_id)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return Response(
            content=data,
            media_type=content_type,
            headers={"Cache-Control": "public, max-age=300"},
        )

    @app.get(
        "/v1/signage/players/{player_id}/playback-today",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Get today's playback history in Riyadh timezone (GetReportingDetails)",
    )
    async def get_signage_playback_today(player_id: int, request: Request) -> dict[str, Any]:
        try:
            report = await signage.get_playback_today(player_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        cr2_audit.emit(
            log_type="data_access",
            action="query_signage_playback_today",
            target=f"/v1/signage/players/{player_id}/playback-today",
            result="success",
            request=request,
            http_status=200,
            message=f"Served Riyadh playback log for player {player_id} (source={report['source']})",
        )
        return report

    @app.get(
        "/v1/signage/playlists",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="List signage playlists cached from Navori QL (optional group_id filter)",
    )
    async def list_signage_playlists(
        request: Request,
        group_id: int | None = Query(default=None),
    ) -> dict[str, Any]:
        playlists = signage.list_playlists(group_id=group_id)
        cr2_audit.emit(
            log_type="data_access",
            action="query_signage_playlists",
            target="/v1/signage/playlists",
            result="success",
            request=request,
            http_status=200,
            message=f"Served {len(playlists)} signage playlists (group_id={group_id})",
        )
        return {
            "count": len(playlists),
            "playlists": [p.model_dump(mode="json") for p in playlists],
        }

    @app.post(
        "/v1/signage/players/{player_id}/trigger",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Guarded TriggerContent (Once / Release) on allowlisted test player & approved playlist",
    )
    async def trigger_signage_playback(
        player_id: int,
        body: SignageTriggerRequest,
        request: Request,
        x_simulated: bool = Header(default=False, alias="X-Simulated"),
    ) -> dict[str, Any]:
        try:
            res = await signage.trigger_playback(
                player_id=player_id,
                action=body.action,
                playlist_id=body.playlist_id,
                operator=body.operator or "operator",
                simulated=bool(x_simulated),
            )
        except PermissionError as exc:
            cr2_audit.emit(
                log_type="error",
                action="signage_trigger_denied",
                target=f"/v1/signage/players/{player_id}/trigger",
                result="failure",
                request=request,
                reason="signage_trigger_forbidden",
                http_status=403,
                message=str(exc),
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

        cr2_audit.emit(
            log_type="admin_change",
            action="signage_trigger_content",
            target=f"/v1/signage/players/{player_id}/trigger",
            result="success",
            request=request,
            http_status=200,
            message=f"Navori TriggerContent({body.action}) accepted for player={player_id}, playlist={body.playlist_id}",
        )
        return res

    @app.post(
        "/v1/signage/players/{player_id}/ack-alert",
        tags=["Digital Signage (Navori QL)", "Digital Twin"],
        summary="Record Digital Twin-local alert acknowledgement (not pushed back to Navori)",
    )
    async def ack_signage_alert(
        player_id: int,
        body: SignageAlertAckRequest,
        request: Request,
    ) -> dict[str, Any]:
        try:
            res = await signage.ack_player_alert(
                player_id=player_id,
                acked_by=body.acked_by,
                note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        cr2_audit.emit(
            log_type="admin_change",
            action="signage_ack_alert_local",
            target=f"/v1/signage/players/{player_id}/ack-alert",
            result="success",
            request=request,
            http_status=200,
            message=f"Local signage alert ack on player={player_id} by {body.acked_by}",
        )
        return res

    @app.post(
        "/v1/signage/sync",
        tags=["Digital Signage (Navori QL)"],
        summary="Trigger immediate sync from Navori SaaS (or ingest a test snapshot JSON body for UAT)",
    )
    async def sync_signage(
        request: Request,
        force_publish: bool = Query(default=False),
    ) -> dict[str, Any]:
        raw_bytes = await request.body()
        if raw_bytes.strip():
            import json as _json

            try:
                body = _json.loads(raw_bytes.decode("utf-8-sig"))
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid JSON body for /v1/signage/sync: {exc}",
                ) from exc
            if not isinstance(body, dict):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Expected JSON object with 'PlayerList'/'players' and/or 'PlaylistList'/'playlists'.",
                )
            players_raw = body.get("PlayerList") or body.get("players") or []
            groups_raw = body.get("GroupList") or body.get("groups") or []
            playlists_raw = (
                body.get("PlaylistList")
                if "PlaylistList" in body
                else body.get("playlists")
            )
            res = await signage.ingest_sync_data(
                players_raw=list(players_raw),
                groups_raw=list(groups_raw),
                playlists_raw=list(playlists_raw) if playlists_raw is not None else None,
                force_publish=force_publish,
            )
        else:
            try:
                res = await signage.sync_from_navori(force_publish=force_publish)
            except RuntimeError as exc:
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

        cr2_audit.emit(
            log_type="api_call",
            action="sync_signage_fleet",
            target="/v1/signage/sync",
            result="success",
            request=request,
            http_status=200,
            message=(
                f"Signage sync: total={res['total_players']}, changed={res['players_changed']}, "
                f"playlists={res['playlists_count']}"
            ),
        )
        return res

    @app.get(
        "/v1/signage/events",
        tags=["Digital Signage (Navori QL)", "Historical Telemetry"],
        summary="Query signage COV status/alert/playlist/trigger audit events",
    )
    async def list_signage_events(
        player_id: int | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        rows = store.query_signage_events(player_id=player_id, limit=limit)
        return {
            "count": len(rows),
            "events": [
                {
                    **r,
                    "event_time": _format_utc(r.get("event_time")),
                }
                for r in rows
            ],
        }

    return app


app = create_app()
