"""CLI for CR2 SIEM Kafka onboarding, validation, masked sample export & live sending.

Examples:
  # 1. Generate 25 masked CDE sample log lines for CR2 review
  uv run --project connectors python connectors/send_cr2_log.py --generate-samples

  # 2. Validate any JSONL file against the CR2 schema & secret-leak guard
  uv run --project connectors python connectors/send_cr2_log.py --validate-file connectors/samples/cr2_masked_samples_25.jsonl

  # 3. Dry-run the single CR2 onboarding test message (no network)
  uv run --project connectors python connectors/send_cr2_log.py --test --dry-run

  # 4. Send the single CR2 onboarding test message live to 172.31.40.5:9093
  uv run --project connectors python connectors/send_cr2_log.py --test
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from cr2_siem.producer import CR2KafkaConfig, CR2KafkaProducer
from cr2_siem.samples import DEFAULT_SAMPLES_PATH, write_masked_samples
from cr2_siem.schema import CR2LogEvent


def _now_iso_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def build_cr2_test_event() -> CR2LogEvent:
    """Build the exact verification test event specified in cr2-app-log-standard.pdf Section 6.2."""
    return CR2LogEvent(
        time=_now_iso_local(),
        component="test",
        log_type="error",
        user="test",
        source_ip="203.0.113.10",
        action="cr2_test",
        target="cr2",
        result="failure",
        reason="test",
    )


def load_and_validate_jsonl(path: Path) -> list[CR2LogEvent]:
    if not path.exists():
        raise FileNotFoundError(f"JSONL file not found: {path}")
    events: list[CR2LogEvent] = []
    for lineno, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
            events.append(CR2LogEvent.model_validate(parsed))
        except Exception as exc:
            raise ValueError(f"{path}:{lineno}: invalid CR2 event -> {exc}") from exc
    return events


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="CDE CR2 SIEM Kafka connector, schema validator & masked sample generator."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--test",
        action="store_true",
        help="Send the single CR2 onboarding verification message (Section 6.2).",
    )
    mode.add_argument(
        "--generate-samples",
        action="store_true",
        help="Generate 25 masked CDE sample JSONL lines for CR2 review.",
    )
    mode.add_argument(
        "--validate-file",
        type=Path,
        help="Validate a JSONL file against the CR2 schema & secret-leak guard (does not send).",
    )
    mode.add_argument(
        "--send-file",
        type=Path,
        help="Validate and send every JSONL line in the file to CR2 Kafka.",
    )
    mode.add_argument(
        "--check-network",
        action="store_true",
        help="Run a fast 5s TCP + TLS CA handshake check against the CR2 Kafka broker.",
    )
    mode.add_argument(
        "--json",
        type=str,
        help="Validate and send a single JSON event string to CR2 Kafka.",
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_SAMPLES_PATH,
        help=f"Output path for --generate-samples (default: {DEFAULT_SAMPLES_PATH}).",
    )
    parser.add_argument(
        "--env",
        type=Path,
        default=None,
        help="Optional path to .env file with CR2_KAFKA_* settings.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate payloads and print output without connecting to Kafka.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable librdkafka broker/security/protocol debug logging.",
    )
    args = parser.parse_args(argv)

    if args.check_network:
        import socket
        import ssl

        config = CR2KafkaConfig.from_env(args.env)
        host, port_str = config.bootstrap_servers.split(":", 1)
        port = int(port_str)
        print(f"[CHECK] Testing TCP + TLS to {host}:{port} using CA {config.ca_location}...")
        with socket.create_connection((host, port), timeout=5) as sock:
            print(f"[OK] TCP connected: {sock.getsockname()} -> {sock.getpeername()}")
            ctx = ssl.create_default_context(cafile=str(config.ca_location))
            with ctx.wrap_socket(sock, server_hostname=host) as tls_sock:
                cert = tls_sock.getpeercert() or {}
                print(f"[OK] TLS {tls_sock.version()} verified! Subject={cert.get('subject')} SAN={cert.get('subjectAltName')}")
        return 0

    if args.generate_samples:
        out_path, events = write_masked_samples(args.output)
        counts = Counter(ev.log_type for ev in events)
        print(f"[OK] Wrote {len(events)} validated masked CR2 sample events -> {out_path}")
        print(f"     Breakdown by log_type: {dict(sorted(counts.items()))}")
        return 0

    if args.validate_file:
        events = load_and_validate_jsonl(args.validate_file)
        counts = Counter(ev.log_type for ev in events)
        max_bytes = max((len(ev.to_json_line().encode("utf-8")) for ev in events), default=0)
        print(f"[OK] {len(events)} CR2 events passed schema & secret-leak validation (max {max_bytes} bytes).")
        print(f"     Breakdown by log_type: {dict(sorted(counts.items()))}")
        return 0

    config = CR2KafkaConfig.from_env(args.env)
    producer = CR2KafkaProducer(config, dry_run=args.dry_run, debug=args.debug)

    if args.test:
        event = build_cr2_test_event()
        res = producer.send_event(event)
        prefix = "[DRY-RUN]" if res.dry_run else "[SENT]"
        print(f"{prefix} CR2 test message -> broker={config.bootstrap_servers} topic={res.topic}")
        print(f"          time={res.event_time} (share this timestamp with CR2 team to confirm receipt)")
        print(f"          partition={res.partition} offset={res.offset} bytes={res.byte_length}")
        print(f"          payload={event.to_json_line()}")
        return 0

    if args.json:
        event = CR2LogEvent.model_validate(json.loads(args.json))
        res = producer.send_event(event)
        prefix = "[DRY-RUN]" if res.dry_run else "[SENT]"
        print(
            f"{prefix} topic={res.topic} partition={res.partition} offset={res.offset} "
            f"log_type={res.log_type} time={res.event_time} bytes={res.byte_length}"
        )
        return 0

    if args.send_file:
        events = load_and_validate_jsonl(args.send_file)
        results = producer.send_batch(events)
        prefix = "[DRY-RUN]" if args.dry_run else "[SENT]"
        print(f"{prefix} Published {len(results)} validated events -> topic={config.topic} ({config.bootstrap_servers})")
        return 0

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        raise SystemExit(1)
