"""Non-blocking structured CR2 SIEM audit emitter for CDE Building Vertical API.

Streams single-line JSON events conforming to CR2's 9-field standard directly to
Logstash TCP :5001 (`cr2_direct` -> `cr2-siem` persistent queue -> CR2 Kafka),
preserving real caller IP (`X-Forwarded-For` / client host) and Kong consumer/actor
identity without ever logging secrets, API keys, or HMAC signatures.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any

from fastapi import Request

logger = logging.getLogger("cde.building.cr2_audit")


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def extract_client_ip(request: Request | None) -> str:
    if request is None:
        return "127.0.0.1"
    xff = request.headers.get("x-forwarded-for")
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    xri = request.headers.get("x-real-ip")
    if xri and xri.strip():
        return xri.strip()
    if request.client and request.client.host:
        return str(request.client.host)
    return "127.0.0.1"


def extract_actor(request: Request | None, fallback: str = "svc.building-client") -> str:
    """Resolve authenticated Kong consumer or actor ID (never raw API keys or tokens)."""
    if request is not None:
        for hdr in ("x-consumer-username", "x-consumer-custom-id", "x-authenticated-userid"):
            val = request.headers.get(hdr)
            if val and val.strip():
                return val.strip()[:128]
    return fallback[:128]


class CR2AuditEmitter:
    """Thread-safe, fire-and-forget TCP JSON-lines emitter to Logstash :5001."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        host: str = "cde-logstash",
        port: int = 5001,
        timeout_s: float = 0.25,
        component: str = "building-api",
        max_buffer: int = 200,
    ) -> None:
        self.enabled = enabled
        self.host = host
        self.port = port
        self.timeout_s = timeout_s
        self.component = component
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=max_buffer)
        self._lock = threading.Lock()

    def emit(
        self,
        *,
        log_type: str,
        action: str,
        target: str,
        result: str,
        request: Request | None = None,
        user: str | None = None,
        source_ip: str | None = None,
        reason: str | None = None,
        message: str | None = None,
        http_status: int | None = None,
    ) -> dict[str, Any]:
        event: dict[str, Any] = {
            "time": _iso_now(),
            "component": self.component,
            "log_type": log_type,
            "user": (user or extract_actor(request))[:128],
            "source_ip": (source_ip or extract_client_ip(request))[:64],
            "action": action[:128],
            "target": target[:256],
            "result": "failure" if result == "failure" else "success",
        }
        if event["result"] == "failure":
            event["reason"] = (reason or "operation_failed")[:256]
        elif reason:
            event["reason"] = reason[:256]
        if message:
            event["message"] = message.replace("\r", " ").replace("\n", " ")[:1024]
        if http_status is not None:
            event["http_status"] = int(http_status)

        with self._lock:
            self.recent_events.append(event)

        if self.enabled:
            payload = (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            threading.Thread(target=self._send_tcp, args=(payload,), daemon=True).start()

        return event

    def _send_tcp(self, payload: bytes) -> None:
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
                sock.settimeout(self.timeout_s)
                sock.sendall(payload)
        except OSError as exc:
            logger.debug("CR2 audit TCP emit skipped (%s:%d unreachable: %s)", self.host, self.port, exc)
