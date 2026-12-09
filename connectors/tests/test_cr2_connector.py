"""Automated unit tests for CDE CR2 SIEM connector, schema validator & sample generator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from cr2_siem.producer import CR2KafkaConfig, CR2KafkaProducer
from cr2_siem.samples import build_masked_cde_samples, write_masked_samples
from cr2_siem.schema import ALLOWED_LOG_TYPES, CR2LogEvent, MAX_EVENT_BYTES
from send_cr2_log import build_cr2_test_event, load_and_validate_jsonl, main


class _FakeKafkaMessage:
    def __init__(self, topic: str, partition: int = 0, offset: int = 42) -> None:
        self._topic = topic
        self._partition = partition
        self._offset = offset

    def topic(self) -> str:
        return self._topic

    def partition(self) -> int:
        return self._partition

    def offset(self) -> int:
        return self._offset


class _FakeProducer:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.produced: list[tuple[str, bytes, bytes | None]] = []
        self._callbacks: list[Any] = []

    def produce(self, *, topic: str, value: bytes, key: bytes | None = None, callback: Any = None) -> None:
        self.produced.append((topic, value, key))
        if callback is not None:
            self._callbacks.append((callback, topic, len(self.produced) - 1))

    def flush(self, timeout: float = 10.0) -> int:
        for cb, topic, idx in self._callbacks:
            cb(None, _FakeKafkaMessage(topic=topic, partition=0, offset=100 + idx))
        self._callbacks.clear()
        return 0


def test_cr2_event_valid_success_and_failure() -> None:
    ok = CR2LogEvent(
        time="2026-12-09T09:15:02+08:00",
        component="api-gateway",
        log_type="api_call",
        user="gw.bacnet.01",
        source_ip="203.0.113.10",
        action="post_telemetry",
        target="/api/v1/bacnet/telemetry",
        result="success",
        http_status=202,
    )
    line = ok.to_json_line()
    parsed = json.loads(line)
    assert parsed["log_type"] == "api_call"
    assert parsed["http_status"] == 202
    assert "reason" not in parsed
    assert "\n" not in line

    fail = build_cr2_test_event()
    assert fail.result == "failure"
    assert fail.reason == "test"


def test_cr2_event_rejects_missing_tz_invalid_log_type_and_missing_failure_reason() -> None:
    base = {
        "time": "2026-12-09T09:15:02+08:00",
        "component": "api-gateway",
        "log_type": "login",
        "user": "ops.admin.01",
        "source_ip": "203.0.113.10",
        "action": "sign_in",
        "target": "cde-portal",
        "result": "failure",
        "reason": "wrong_password",
    }

    # Missing timezone offset
    with pytest.raises(ValidationError, match="timezone"):
        CR2LogEvent.model_validate({**base, "time": "2026-12-09T09:15:02"})

    # Invalid log_type
    with pytest.raises(ValidationError):
        CR2LogEvent.model_validate({**base, "log_type": "debug_trace"})

    # Failure without reason
    no_reason = {k: v for k, v in base.items() if k != "reason"}
    with pytest.raises(ValidationError, match="reason"):
        CR2LogEvent.model_validate(no_reason)


def test_secret_leak_guard_blocks_tokens_passwords_keys_and_cookies() -> None:
    base = {
        "time": "2026-12-09T09:15:02+08:00",
        "component": "api-gateway",
        "log_type": "api_call",
        "user": "ops.admin.01",
        "source_ip": "203.0.113.10",
        "action": "call_api",
        "target": "/v1/power-events",
        "result": "success",
    }

    for bad_msg in (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456",
        "Header Basic dml6emlvQGltb3BzLmxvY2FsOnNlY3JldA==",
        "Signed with whsec_Y2RlLWxvY2FsLWRldi13ZWJob29rLXNlY3JldC0yMDI2",
        "failed login password=SuperSecret123",
        "x-api-key=cde-building-power-key-2026",
        "Cookie: session_id=abc123456",
        "leaked hex 75898f0a18acb1a426a4aa4f62fea7211abc8f16ef3958e4",
    ):
        with pytest.raises(ValidationError, match="Secret-leak guard"):
            CR2LogEvent.model_validate({**base, "message": bad_msg})

    # Forbidden sensitive key name as extra field
    with pytest.raises(ValidationError, match="Forbidden sensitive field"):
        CR2LogEvent.model_validate({**base, "authorization": "redacted"})


def test_cr2_event_enforces_64kb_limit() -> None:
    with pytest.raises(ValidationError, match="64 KB"):
        CR2LogEvent(
            time="2026-12-09T09:15:02+08:00",
            component="building-api",
            log_type="api_call",
            user="svc.power.01",
            source_ip="203.0.113.10",
            action="ingest",
            target="/v1/power-events",
            result="success",
            oversized_blob="x" * MAX_EVENT_BYTES,
        )


def test_25_masked_samples_cover_all_6_log_types_and_roundtrip(tmp_path: Path) -> None:
    out_file = tmp_path / "samples.jsonl"
    written_path, events = write_masked_samples(out_file)
    assert written_path.exists()
    assert len(events) == 25

    present_types = {e.log_type for e in events}
    assert present_types == set(ALLOWED_LOG_TYPES)

    results_present = {e.result for e in events}
    assert results_present == {"success", "failure"}

    reloaded = load_and_validate_jsonl(written_path)
    assert len(reloaded) == 25


def test_kafka_producer_builds_exact_cr2_sasl_ssl_config_and_delivers(tmp_path: Path) -> None:
    ca_file = tmp_path / "cr2-ca.pem"
    ca_file.write_text("-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n", encoding="utf-8")

    cfg = CR2KafkaConfig(
        bootstrap_servers="172.31.40.5:9093",
        topic="cr2.in.cde-kafka",
        username="pub.cde-kafka",
        password="test-password-not-real",
        ca_location=ca_file,
    )
    rdkafka = cfg.to_librdkafka_config()
    assert rdkafka["bootstrap.servers"] == "172.31.40.5:9093"
    assert rdkafka["security.protocol"] == "SASL_SSL"
    assert rdkafka["sasl.mechanisms"] == "SCRAM-SHA-512"
    assert rdkafka["sasl.username"] == "pub.cde-kafka"
    assert rdkafka["acks"] == "all"
    assert rdkafka["enable.idempotence"] is True
    assert rdkafka["ssl.ca.location"] == str(ca_file)

    captured: list[_FakeProducer] = []

    def _factory(c: dict[str, Any]) -> _FakeProducer:
        fp = _FakeProducer(c)
        captured.append(fp)
        return fp

    producer = CR2KafkaProducer(cfg, producer_factory=_factory)
    res = producer.send_event(build_cr2_test_event())
    assert res.topic == "cr2.in.cde-kafka"
    assert res.offset == 100
    assert res.dry_run is False
    assert len(captured[0].produced) == 1

    batch_res = producer.send_batch(build_masked_cde_samples()[:3])
    assert len(batch_res) == 3
    assert len(captured[0].produced) == 4


def test_cli_generate_validate_and_dry_run_test(tmp_path: Path) -> None:
    out_file = tmp_path / "cr2_25.jsonl"
    assert main(["--generate-samples", "--output", str(out_file)]) == 0
    assert main(["--validate-file", str(out_file)]) == 0
    assert main(["--test", "--dry-run"]) == 0


def test_phase2_elk_logstash_cr2_pipeline_integrity() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    elk_dir = repo_root / "elk"

    pipelines_yml = (elk_dir / "logstash" / "config" / "pipelines.yml").read_text(encoding="utf-8")
    assert "pipeline.id: main" in pipelines_yml
    assert "pipeline.id: cr2-siem" in pipelines_yml
    assert "queue.type: persisted" in pipelines_yml
    assert "queue.max_bytes: 512mb" in pipelines_yml

    main_conf = (elk_dir / "logstash" / "pipeline" / "logstash.conf").read_text(encoding="utf-8")
    assert "send_to => [cr2_siem]" in main_conf
    assert "port => 5001" in main_conf

    kafka_conf = (elk_dir / "logstash" / "pipeline" / "cr2_siem_kafka.conf").read_text(encoding="utf-8")
    for required in (
        'security_protocol       => "SASL_SSL"',
        'sasl_mechanism          => "SCRAM-SHA-512"',
        'acks                    => "all"',
        'ssl_truststore_type     => "PEM"',
        'ssl_truststore_location => "/etc/logstash/cr2-ca.pem"',
        "CR2_KAFKA_PASSWORD",
    ):
        assert required in kafka_conf

    # Ensure zero hardcoded plaintext CR2 password in committed ELK configs
    for cfg_path in (
        elk_dir / "docker-compose.yml",
        elk_dir / ".env.example",
        elk_dir / "logstash" / "pipeline" / "cr2_siem_kafka.conf",
        elk_dir / "logstash" / "pipeline" / "cr2_siem_staging.conf",
        elk_dir / "logstash" / "pipeline" / "cr2_siem_filter.rb",
    ):
        text = cfg_path.read_text(encoding="utf-8")
        assert "75898f0a18acb1a4" not in text

    compose = (elk_dir / "docker-compose.yml").read_text(encoding="utf-8")
    assert "../connectors/cr2-ca.pem:/etc/logstash/cr2-ca.pem:ro" in compose
    assert "CR2_SIEM_PIPELINE:-cr2_siem_staging.conf" in compose
    assert "LOGSTASH_CR2_PORT=5001" in compose

    streamer = (elk_dir / "filebeat" / "docker_sock_streamer.js").read_text(encoding="utf-8")
    assert "'imops-', 'n8n-', 'kong-', 'cde-'" in streamer
    assert "cde-logstash" in streamer
    assert "forwardToLogstashCr2" in streamer

