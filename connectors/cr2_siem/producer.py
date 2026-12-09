"""CR2 SIEM Kafka Producer (SASL_SSL + SCRAM-SHA-512 + PEM CA + acks=all)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

from cr2_siem.schema import CR2LogEvent

CONNECTORS_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class CR2KafkaConfig:
    bootstrap_servers: str
    topic: str
    username: str
    password: str
    ca_location: Path
    acks: str = "all"
    request_timeout_ms: int = 15_000
    message_timeout_ms: int = 20_000

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "CR2KafkaConfig":
        target_env = env_path or (CONNECTORS_DIR / ".env")
        if target_env.exists():
            load_dotenv(dotenv_path=target_env, override=False)

        bootstrap = os.getenv("CR2_KAFKA_BOOTSTRAP", "demo-siem.solution-ai.xyz:9093").strip()
        topic = os.getenv("CR2_KAFKA_TOPIC", "cr2.in.cde-kafka").strip()
        username = os.getenv("CR2_KAFKA_USERNAME", "pub.cde-kafka").strip()
        password = os.getenv("CR2_KAFKA_PASSWORD", "").strip()
        ca_raw = os.getenv("CR2_KAFKA_CA_PATH", "cr2-ca.pem").strip()

        ca_path = Path(ca_raw)
        if not ca_path.is_absolute():
            ca_path = (CONNECTORS_DIR / ca_path).resolve()

        return cls(
            bootstrap_servers=bootstrap,
            topic=topic,
            username=username,
            password=password,
            ca_location=ca_path,
        )

    def to_librdkafka_config(self) -> dict[str, Any]:
        if not self.password:
            raise ValueError(
                "CR2_KAFKA_PASSWORD is not set. Put it in connectors/.env or export CR2_KAFKA_PASSWORD."
            )
        if not self.ca_location.exists():
            raise FileNotFoundError(f"CR2 CA certificate not found at: {self.ca_location}")

        return {
            "bootstrap.servers": self.bootstrap_servers,
            "security.protocol": "SASL_SSL",
            "sasl.mechanisms": "SCRAM-SHA-512",
            "sasl.username": self.username,
            "sasl.password": self.password,
            "ssl.ca.location": str(self.ca_location),
            "acks": self.acks,
            "enable.idempotence": True,
            "request.timeout.ms": self.request_timeout_ms,
            "message.timeout.ms": self.message_timeout_ms,
            "client.id": "cde-cr2-connector",
        }


@dataclass(frozen=True)
class DeliveryResult:
    topic: str
    partition: int
    offset: int
    event_time: str
    log_type: str
    byte_length: int
    dry_run: bool = False


class CR2KafkaProducer:
    """Validates CR2LogEvent records and publishes them reliably to CR2 SIEM Kafka."""

    def __init__(
        self,
        config: CR2KafkaConfig,
        *,
        dry_run: bool = False,
        debug: bool = False,
        producer_factory: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.config = config
        self.dry_run = dry_run
        self.debug = debug
        self.broker_errors: list[str] = []
        self._producer: Any | None = None
        if not dry_run:
            rdkafka_cfg = config.to_librdkafka_config()
            if debug:
                rdkafka_cfg["debug"] = "broker,security,protocol"
            if producer_factory is not None:
                self._producer = producer_factory(rdkafka_cfg)
            else:
                from confluent_kafka import Producer

                def _on_error(err: Any) -> None:
                    self.broker_errors.append(str(err))

                rdkafka_cfg["error_cb"] = _on_error
                self._producer = Producer(rdkafka_cfg)

    def send_event(self, event: CR2LogEvent | dict[str, Any], *, flush_timeout_s: float = 20.0) -> DeliveryResult:
        validated = event if isinstance(event, CR2LogEvent) else CR2LogEvent.model_validate(event)
        line = validated.to_json_line()
        payload = line.encode("utf-8")

        if self.dry_run:
            return DeliveryResult(
                topic=self.config.topic,
                partition=-1,
                offset=-1,
                event_time=validated.time,
                log_type=validated.log_type,
                byte_length=len(payload),
                dry_run=True,
            )

        assert self._producer is not None
        outcome: dict[str, Any] = {}

        def _on_delivery(err: Any, msg: Any) -> None:
            if err is not None:
                outcome["error"] = str(err)
            else:
                outcome["topic"] = msg.topic()
                outcome["partition"] = int(msg.partition())
                outcome["offset"] = int(msg.offset())

        self._producer.produce(
            topic=self.config.topic,
            value=payload,
            key=validated.component.encode("utf-8"),
            callback=_on_delivery,
        )
        remaining = self._producer.flush(timeout=flush_timeout_s)
        if remaining > 0:
            raise TimeoutError(
                f"Timed out after {flush_timeout_s}s flushing CR2 Kafka message to "
                f"{self.config.bootstrap_servers} ({remaining} message(s) still queued)."
            )
        if "error" in outcome:
            detail = f" (broker details: {self.broker_errors[-1]})" if self.broker_errors else ""
            raise RuntimeError(f"CR2 Kafka delivery failed: {outcome['error']}{detail}")

        return DeliveryResult(
            topic=str(outcome.get("topic", self.config.topic)),
            partition=int(outcome.get("partition", -1)),
            offset=int(outcome.get("offset", -1)),
            event_time=validated.time,
            log_type=validated.log_type,
            byte_length=len(payload),
            dry_run=False,
        )

    def send_batch(
        self,
        events: list[CR2LogEvent | dict[str, Any]],
        *,
        flush_timeout_s: float = 30.0,
    ) -> list[DeliveryResult]:
        validated_list = [
            e if isinstance(e, CR2LogEvent) else CR2LogEvent.model_validate(e) for e in events
        ]
        if self.dry_run:
            return [
                DeliveryResult(
                    topic=self.config.topic,
                    partition=-1,
                    offset=-1,
                    event_time=ev.time,
                    log_type=ev.log_type,
                    byte_length=len(ev.to_json_line().encode("utf-8")),
                    dry_run=True,
                )
                for ev in validated_list
            ]

        assert self._producer is not None
        results: list[DeliveryResult] = []
        errors: list[str] = []

        for ev in validated_list:
            payload = ev.to_json_line().encode("utf-8")

            def _make_cb(event_ref: CR2LogEvent, size: int) -> Callable[[Any, Any], None]:
                def _cb(err: Any, msg: Any) -> None:
                    if err is not None:
                        errors.append(str(err))
                    else:
                        results.append(
                            DeliveryResult(
                                topic=msg.topic(),
                                partition=int(msg.partition()),
                                offset=int(msg.offset()),
                                event_time=event_ref.time,
                                log_type=event_ref.log_type,
                                byte_length=size,
                                dry_run=False,
                            )
                        )

                return _cb

            self._producer.produce(
                topic=self.config.topic,
                value=payload,
                key=ev.component.encode("utf-8"),
                callback=_make_cb(ev, len(payload)),
            )

        remaining = self._producer.flush(timeout=flush_timeout_s)
        if remaining > 0:
            raise TimeoutError(f"Timed out flushing batch ({remaining} messages remaining).")
        if errors:
            raise RuntimeError(f"CR2 Kafka batch delivery errors ({len(errors)}): {errors[0]}")
        return results
