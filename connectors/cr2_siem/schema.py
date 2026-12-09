"""Strict Pydantic v2 validator & secret-leak guard for CR2 SIEM JSON log lines.

Matches cr2-app-log-standard.pdf:
  - Required fields: time (ISO-8601 w/ TZ), component, log_type (6 enums), user,
    source_ip, action, target, result (success|failure)
  - Conditional required: reason (required when result == "failure")
  - Optional: message + extra fields allowed
  - Hard limit: single JSON line < 64 KB (65,536 bytes UTF-8)
  - Security rule: never send passwords, tokens, full API keys, or cookies
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_EVENT_BYTES = 65_536

LogType = Literal[
    "login",
    "admin_change",
    "api_call",
    "data_access",
    "error",
    "alert_sent",
]

ALLOWED_LOG_TYPES: tuple[str, ...] = (
    "login",
    "admin_change",
    "api_call",
    "data_access",
    "error",
    "alert_sent",
)

ResultType = Literal["success", "failure"]

# Patterns that must never appear inside outbound CR2 SIEM log payloads
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Bearer token", re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)),
    ("Basic auth header", re.compile(r"\bBasic\s+[A-Za-z0-9+/]{12,}={0,2}", re.IGNORECASE)),
    ("Standard Webhooks secret", re.compile(r"\bwhsec_[A-Za-z0-9+/=_-]{8,}")),
    ("JWT token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("Cookie header", re.compile(r"\b(?:Set-Cookie|Cookie)\s*[:=]\s*\S+", re.IGNORECASE)),
    ("Inline password value", re.compile(r"\b(?:password|passwd|pwd)\s*[:=]\s*\S+", re.IGNORECASE)),
    ("Inline API key value", re.compile(r"\b(?:x-api-key|api[_-]?key|apikey)\s*[:=]\s*[A-Za-z0-9_\-]{12,}", re.IGNORECASE)),
    ("Long hex secret (>=40 chars)", re.compile(r"\b[0-9a-f]{40,}\b", re.IGNORECASE)),
)

_FORBIDDEN_KEY_NAMES = {
    "password",
    "passwd",
    "secret",
    "token",
    "access_token",
    "refresh_token",
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "api_key",
    "apikey",
}


def _scan_for_secrets(obj: Any, path: str = "") -> list[str]:
    """Recursively inspect keys and string values for accidental secret leakage."""
    findings: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            child_path = f"{path}.{key_str}" if path else key_str
            if key_str.lower() in _FORBIDDEN_KEY_NAMES:
                findings.append(f"Forbidden sensitive field name '{child_path}'")
            findings.extend(_scan_for_secrets(v, child_path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            findings.extend(_scan_for_secrets(item, f"{path}[{idx}]"))
    elif isinstance(obj, str):
        for label, pattern in _SECRET_PATTERNS:
            if pattern.search(obj):
                findings.append(f"Potential {label} detected in '{path or 'root'}'")
    return findings


class CR2LogEvent(BaseModel):
    """Validated CR2 SIEM single-line JSON event."""

    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    time: str = Field(..., description="ISO-8601 timestamp with timezone offset (e.g. 2026-12-03T09:15:02+08:00)")
    component: str = Field(..., min_length=1, max_length=128)
    log_type: LogType
    user: str = Field(..., min_length=1, max_length=128)
    source_ip: str = Field(..., min_length=1, max_length=64)
    action: str = Field(..., min_length=1, max_length=128)
    target: str = Field(..., min_length=1, max_length=256)
    result: ResultType
    reason: str | None = Field(default=None, max_length=256)
    message: str | None = Field(default=None, max_length=4096)

    @field_validator("time")
    @classmethod
    def _validate_iso_time_with_tz(cls, value: str) -> str:
        normalized = value.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(normalized)
        except ValueError as exc:
            raise ValueError(f"'time' must be valid ISO-8601 with timezone, got: {value!r}") from exc
        if dt.tzinfo is None:
            raise ValueError(f"'time' must include a timezone offset (e.g. +08:00 or Z), got: {value!r}")
        return value

    @model_validator(mode="after")
    def _validate_business_and_security_rules(self) -> "CR2LogEvent":
        if self.result == "failure" and not (self.reason and self.reason.strip()):
            raise ValueError("'reason' is required whenever result == 'failure'")

        payload = self.to_dict()
        secret_findings = _scan_for_secrets(payload)
        if secret_findings:
            raise ValueError(f"Secret-leak guard rejected event: {'; '.join(secret_findings)}")

        encoded = self.to_json_line().encode("utf-8")
        if len(encoded) >= MAX_EVENT_BYTES:
            raise ValueError(
                f"Serialized CR2 event is {len(encoded)} bytes; must be strictly under {MAX_EVENT_BYTES} bytes (64 KB)"
            )
        return self

    def to_dict(self) -> dict[str, Any]:
        """Return compact dict omitting None optional fields (reason/message when unset)."""
        return self.model_dump(exclude_none=True)

    def to_json_line(self) -> str:
        """Serialize as a single compact JSON line (no embedded newlines)."""
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))
