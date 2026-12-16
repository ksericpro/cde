"""HikCentral Professional (Hikvision) Access Control Webhook Adapter & DT Publisher.

Processes `OnEventNotify` webhooks (`ability: event_acs`), deduplicates retries by
`events[].eventId`, masks PII (`cardNo`), resolves Brick ontology metadata, persists
to Bronze/Silver/Gold Data Mart tables, suppresses live alerts when `isHistory == 1`,
and publishes retained door snapshots + live access events to Mosquitto MQ.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.config import Settings
from src.hikvision_client import HikCentralClient
from src.models import HikvisionEventResult, HikvisionWebhookResponse
from src.niagara_adapter import MqttPublisher, resolve_school_def
from src.storage import BronzeLakeWriter, MemoryStore, PostgresStore

logger = logging.getLogger("cde.building.hikvision")


@dataclass(frozen=True)
class HikEventMeta:
    name: str
    category: str      # ACCESS_GRANTED | ACCESS_DENIED | DOOR_ALARM | DOOR_STATUS
    door_state: str    # OPEN | CLOSED | FORCED_OPEN | TAILGATING | ACCESS_DENIED | NORMAL
    severity: str      # INFO | WARNING | HIGH | CRITICAL


HIK_EVENT_CATALOG: dict[int, HikEventMeta] = {
    # Section A.3.1 — Card / Biometric Swiping Events
    196893: HikEventMeta("Access Granted by Face", "ACCESS_GRANTED", "OPEN", "INFO"),
    198914: HikEventMeta("Access Granted by Card", "ACCESS_GRANTED", "OPEN", "INFO"),
    110025: HikEventMeta("Access Granted via QR Code", "ACCESS_GRANTED", "OPEN", "INFO"),
    110026: HikEventMeta("Access Granted by Palm", "ACCESS_GRANTED", "OPEN", "INFO"),
    80001:  HikEventMeta("Access Granted by Valid Card", "ACCESS_GRANTED", "OPEN", "INFO"),
    197151: HikEventMeta("Access Denied by Face", "ACCESS_DENIED", "ACCESS_DENIED", "WARNING"),
    197635: HikEventMeta("No Access Level Assigned", "ACCESS_DENIED", "ACCESS_DENIED", "WARNING"),
    # Section A.3.2 — Door Alarms & Status
    80005:  HikEventMeta("Exit Button Pressed", "DOOR_STATUS", "OPEN", "INFO"),
    80121:  HikEventMeta("Tailgating Detected", "DOOR_ALARM", "TAILGATING", "HIGH"),
    198657: HikEventMeta("Force Accessing (Door Forced Open)", "DOOR_ALARM", "FORCED_OPEN", "CRITICAL"),
    198913: HikEventMeta("Door Open", "DOOR_STATUS", "OPEN", "INFO"),
    199169: HikEventMeta("Door Closed", "DOOR_STATUS", "CLOSED", "INFO"),
}


def classify_hikvision_event(event_type: int) -> HikEventMeta:
    return HIK_EVENT_CATALOG.get(
        event_type,
        HikEventMeta(
            name=f"Access Control Event ({event_type})",
            category="DOOR_STATUS",
            door_state="NORMAL",
            severity="INFO",
        ),
    )


def mask_card_no(card_no: Any) -> str | None:
    if card_no is None:
        return None
    s = str(card_no).strip()
    if not s:
        return None
    if len(s) <= 4:
        return "****"
    return f"****{s[-4:]}"


def _parse_iso(val: Any, fallback: datetime) -> datetime:
    if not val:
        return fallback
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return fallback


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class HikvisionService:
    """HikCentral Pro webhook ingestion, Brick enrichment, Data Mart & MQ delivery."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: MemoryStore | PostgresStore,
        bronze_writer: BronzeLakeWriter,
        mqtt_publisher: MqttPublisher,
        hcp_client: HikCentralClient | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.bronze_writer = bronze_writer
        self.mqtt = mqtt_publisher
        self.client = hcp_client or HikCentralClient(settings)

    def _resolve_door_mapping(
        self,
        *,
        src_index: str,
        src_name: str,
        school_override: str | None = None,
    ) -> tuple[str, str, dict[str, Any] | None]:
        """Resolve (school_id, canonical_door_id, brick_mapping)."""
        candidate_id = f"HIK-DOOR-{src_index}" if src_index else src_name
        override_school = None
        if school_override:
            sdef = resolve_school_def(school_override)
            override_school = sdef.school_id if sdef else school_override

        # 1. Exact lookup by HIK-DOOR-<srcIndex> or srcName
        for m in self.store.list_all_mappings():
            if m.get("subsystem") != "hikvision_access":
                continue
            if override_school and m["school_id"] != override_school:
                continue
            if m["sensor_id"] == candidate_id or m["panel_name"].lower() == src_name.lower():
                return m["school_id"], m["sensor_id"], m

        # 2. Fallback: infer school from override or door name (e.g., "Girls Door ...")
        if override_school:
            return override_school, candidate_id, None
        if "girl" in src_name.lower():
            return "MOE_GIRLS_SCHOOL", candidate_id, None
        return self.settings.hikvision_default_school_id, candidate_id, None

    def build_school_doors_snapshot(self, school_id: str) -> dict[str, Any]:
        rows = self.store.list_door_latest_statuses(school_id=school_id)
        active_alarms = sum(1 for r in rows if r["severity"] in ("HIGH", "CRITICAL"))
        overall = "CRITICAL" if any(r["severity"] == "CRITICAL" for r in rows) else (
            "WARNING" if any(r["severity"] in ("HIGH", "WARNING") for r in rows) else "NORMAL"
        )
        return {
            "school_id": school_id,
            "overall_status": overall,
            "door_count": len(rows),
            "active_alarm_count": active_alarms,
            "updated_at": _iso_utc(datetime.now(timezone.utc)),
            "doors": [
                {
                    "door_id": r["door_id"],
                    "door_name": r["door_name"],
                    "door_state": r["door_state"],
                    "last_event_id": r["last_event_id"],
                    "last_event_type": int(r["last_event_type"]),
                    "last_event_name": r["last_event_name"],
                    "event_category": r["event_category"],
                    "severity": r["severity"],
                    "last_reader_name": r.get("last_reader_name"),
                    "brick_equipment_uri": r.get("brick_equipment_uri"),
                    "last_event_time": _iso_utc(_parse_iso(r.get("last_event_time"), datetime.now(timezone.utc))),
                }
                for r in rows
            ],
        }

    async def ingest_webhook(
        self,
        payload: dict[str, Any],
        *,
        school_override: str | None = None,
        simulated: bool = False,
        token_header: str | None = None,
    ) -> HikvisionWebhookResponse:
        if self.settings.hikvision_webhook_token:
            if token_header != self.settings.hikvision_webhook_token:
                raise PermissionError("Invalid HikCentral webhook token header.")

        received_at = datetime.now(timezone.utc)
        method = str(payload.get("method") or "OnEventNotify")
        params = payload.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("events"), list):
            raise ValueError("Invalid HikCentral payload: expected 'params.events' array.")

        ability = str(params.get("ability") or "event_acs")
        send_time = _parse_iso(params.get("sendTime"), received_at)
        is_history = bool(int(payload.get("isHistory", 0)))

        results: list[HikvisionEventResult] = []
        processed = 0
        deduplicated = 0
        touched_schools: set[str] = set()

        for raw_ev in params["events"]:
            if not isinstance(raw_ev, dict):
                continue
            event_id = str(raw_ev.get("eventId") or "").strip()
            if not event_id:
                raise ValueError("Each event in params.events must include 'eventId'.")

            src_index = str(raw_ev.get("srcIndex") or "").strip()
            src_type = str(raw_ev.get("srcType") or "door").strip()
            src_name = str(raw_ev.get("srcName") or f"Door {src_index}").strip()
            event_type = int(raw_ev.get("eventType", 0))
            happen_time = _parse_iso(raw_ev.get("happenTime"), send_time)
            data = raw_ev.get("data") if isinstance(raw_ev.get("data"), dict) else {}

            meta = classify_hikvision_event(event_type)
            school_id, door_id, mapping = self._resolve_door_mapping(
                src_index=src_index,
                src_name=src_name,
                school_override=school_override,
            )
            card_masked = mask_card_no(data.get("cardNo"))

            bronze_key = self.bronze_writer.write_hikvision_raw_event(raw_ev, happen_time, event_id)
            inserted = self.store.insert_hikvision_raw(
                {
                    "event_id": event_id,
                    "method": method,
                    "ability": ability,
                    "src_index": src_index,
                    "src_type": src_type,
                    "src_name": src_name,
                    "event_type": event_type,
                    "is_history": is_history,
                    "is_simulated": simulated,
                    "send_time": send_time,
                    "happen_time": happen_time,
                    "s3_object_key": bronze_key,
                    "raw_payload": raw_ev,
                    "is_quarantined": False,
                    "quarantine_reason": None,
                }
            )
            if not inserted:
                deduplicated += 1
                results.append(
                    HikvisionEventResult(
                        event_id=event_id,
                        status="duplicate",
                        school_id=school_id,
                        door_id=door_id,
                        door_name=src_name,
                        event_type=event_type,
                        event_name=meta.name,
                        event_category=meta.category,
                        door_state=meta.door_state,
                        severity=meta.severity,
                        is_history=is_history,
                        card_no_masked=card_masked,
                    )
                )
                continue

            silver_rec = {
                "event_id": event_id,
                "school_id": school_id,
                "door_id": door_id,
                "door_name": src_name,
                "reader_index": str(data.get("readerIndexCode")) if data.get("readerIndexCode") is not None else None,
                "reader_name": data.get("readerName"),
                "event_type": event_type,
                "event_name": meta.name,
                "event_category": meta.category,
                "severity": meta.severity,
                "door_state": meta.door_state,
                "person_id": str(data.get("personId")) if data.get("personId") is not None else None,
                "person_code": str(data.get("personCode")) if data.get("personCode") is not None else None,
                "person_type": str(data.get("personType")) if data.get("personType") is not None else None,
                "card_no_masked": card_masked,
                "check_in_out_type": (
                    int(data["checkInAndOutType"])
                    if data.get("checkInAndOutType") not in (None, "")
                    else None
                ),
                "pic_uri": data.get("picUri"),
                "is_history": is_history,
                "is_simulated": simulated,
                "happen_time": happen_time,
                "building_id": mapping["building_id"] if mapping else "Main_Building",
                "building_name": mapping["building_name"] if mapping else f"{school_id} Main Building",
                "level": mapping["level"] if mapping else "1",
                "room_name": mapping["room_name"] if mapping else "Main Entrance Lobby",
                "brick_building_uri": mapping["brick_building_uri"] if mapping else None,
                "brick_room_uri": mapping["brick_room_uri"] if mapping else None,
                "brick_equipment_uri": mapping["brick_equipment_uri"] if mapping else None,
                "brick_equipment_class": mapping["brick_equipment_class"] if mapping else "brick:Access_Control_Equipment",
                "brick_point_uri": (
                    mapping.get("alarm_point_uri") if meta.category in ("DOOR_ALARM", "ACCESS_DENIED") else mapping.get("status_point_uri")
                )
                if mapping
                else None,
                "brick_point_class": (
                    "brick:Alarm" if meta.category in ("DOOR_ALARM", "ACCESS_DENIED") else "brick:Status"
                ),
                "subsystem": "hikvision_access",
            }
            self.store.insert_hikvision_silver(silver_rec)
            self.store.upsert_door_latest_status(
                {
                    "door_id": door_id,
                    "school_id": school_id,
                    "door_name": src_name,
                    "last_event_id": event_id,
                    "last_event_type": event_type,
                    "last_event_name": meta.name,
                    "event_category": meta.category,
                    "door_state": meta.door_state,
                    "severity": meta.severity,
                    "last_person_code": silver_rec["person_code"],
                    "last_reader_name": silver_rec["reader_name"],
                    "is_simulated": simulated,
                    "last_event_time": happen_time,
                    "building_id": silver_rec["building_id"],
                    "building_name": silver_rec["building_name"],
                    "level": silver_rec["level"],
                    "room_name": silver_rec["room_name"],
                    "brick_building_uri": silver_rec["brick_building_uri"],
                    "brick_room_uri": silver_rec["brick_room_uri"],
                    "brick_equipment_uri": silver_rec["brick_equipment_uri"],
                    "brick_equipment_class": silver_rec["brick_equipment_class"],
                }
            )
            self.store.refresh_hikvision_gold_rollups(school_id, door_id)
            touched_schools.add(school_id)
            processed += 1

            mqtt_topics: list[str] = []
            # Guard: never emit live MQ alarms or popups for cached historical replays (isHistory == 1)
            if not is_history:
                ev_topic = f"schools/{school_id}/access/{door_id}/events"
                # PII-safe payload: masked cardNo, no raw Base64 photo
                mq_event_payload = {
                    "specversion": "1.0",
                    "id": event_id,
                    "source": f"//hikcentral/schools/{school_id}",
                    "type": f"sg.cde.access.{meta.category.lower()}.v1",
                    "subject": door_id,
                    "time": _iso_utc(happen_time),
                    "datacontenttype": "application/json",
                    "data": {
                        "school_id": school_id,
                        "door_id": door_id,
                        "door_name": src_name,
                        "reader_name": silver_rec["reader_name"],
                        "event_type": event_type,
                        "event_name": meta.name,
                        "event_category": meta.category,
                        "door_state": meta.door_state,
                        "severity": meta.severity,
                        "person_type": silver_rec["person_type"],
                        "card_no_masked": card_masked,
                        "has_picture": bool(silver_rec["pic_uri"]),
                        "brick_equipment_uri": silver_rec["brick_equipment_uri"],
                        "simulated": simulated,
                    },
                }
                await self.mqtt.publish(ev_topic, mq_event_payload, qos=1, retain=False)
                mqtt_topics.append(ev_topic)

            results.append(
                HikvisionEventResult(
                    event_id=event_id,
                    status="accepted",
                    school_id=school_id,
                    door_id=door_id,
                    door_name=src_name,
                    event_type=event_type,
                    event_name=meta.name,
                    event_category=meta.category,
                    door_state=meta.door_state,
                    severity=meta.severity,
                    is_history=is_history,
                    card_no_masked=card_masked,
                    mqtt_published_topics=mqtt_topics,
                )
            )

        # Publish updated retained door status snapshot per affected school (only for live events)
        if not is_history:
            for sid in touched_schools:
                status_topic = f"schools/{sid}/access/status"
                snapshot = self.build_school_doors_snapshot(sid)
                await self.mqtt.publish(status_topic, snapshot, qos=1, retain=True)
                for res in results:
                    if res.school_id == sid and res.status == "accepted" and status_topic not in res.mqtt_published_topics:
                        res.mqtt_published_topics.append(status_topic)

        return HikvisionWebhookResponse(
            status="accepted",
            received_at=_iso_utc(received_at) or "",
            processed=processed,
            deduplicated=deduplicated,
            is_history=is_history,
            is_simulated=simulated,
            events=results,
        )
