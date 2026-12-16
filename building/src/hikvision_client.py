"""HikCentral Professional (HCP) OpenAPI V3.1.1 AK/SK HMAC-SHA256 Client.

Implements Section 2 request signing and Section 3 & 5.9 Access Control endpoints:
  - Event subscription / unsubscription / view
  - Door discovery (acsDoorList)
  - Remote door control (doControl)
  - Historical door events query (/door/events)
  - Event snapshot picture download (/event/pictures)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid
from typing import Any

from src.config import Settings

DEFAULT_ACS_EVENT_TYPES: tuple[int, ...] = (
    # Card / Biometric Swiping Events (Section A.3.1)
    196893,  # Access Granted by Face
    198914,  # Access Granted by Card
    110025,  # Access Granted via QR Code
    110026,  # Access Granted by Palm Print/Vein
    197151,  # Access Denied by Face
    197635,  # No Access Level Assigned
    # Door Alarms & Status (Section A.3.2)
    80001,   # Access Granted by Valid Card
    80005,   # Exit Button Pressed
    80121,   # Tailgating
    198657,  # Force Accessing
    198913,  # Door Open
    199169,  # Door Closed
)


def build_hcp_signature_string(
    *,
    method: str,
    endpoint_uri: str,
    app_key: str,
    nonce: str,
    timestamp_ms: str,
    accept: str = "application/json",
    content_type: str = "application/json;charset=UTF-8",
) -> str:
    """Build exact HikCentral OpenAPI V3.1.1 string-to-sign (lines separated by \\n)."""
    uri = endpoint_uri if endpoint_uri.startswith("/") else f"/{endpoint_uri}"
    lines = [
        method.upper(),
        accept,
        content_type,
        f"x-ca-key:{app_key}",
        f"x-ca-nonce:{nonce}",
        f"x-ca-timestamp:{timestamp_ms}",
        uri,
    ]
    return "\n".join(lines)


def compute_hcp_signature(app_secret: str, string_to_sign: str) -> str:
    digest = hmac.new(
        app_secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def build_hcp_headers(
    *,
    app_key: str,
    app_secret: str,
    endpoint_uri: str,
    user_id: str | None = "admin",
    method: str = "POST",
    timestamp_ms: int | None = None,
    nonce: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    """Generate signed HTTP headers for any HikCentral OpenAPI V3.1.1 endpoint."""
    ts = str(timestamp_ms if timestamp_ms is not None else int(time.time() * 1000))
    req_nonce = nonce or str(uuid.uuid4())
    accept = "application/json"
    content_type = "application/json;charset=UTF-8"

    string_to_sign = build_hcp_signature_string(
        method=method,
        endpoint_uri=endpoint_uri,
        app_key=app_key,
        nonce=req_nonce,
        timestamp_ms=ts,
        accept=accept,
        content_type=content_type,
    )
    signature = compute_hcp_signature(app_secret, string_to_sign)

    headers: dict[str, str] = {
        "Accept": accept,
        "Content-Type": content_type,
        "X-Ca-Key": app_key,
        "X-Ca-Timestamp": ts,
        "X-Ca-Nonce": req_nonce,
        "X-Ca-Signature-Headers": "x-ca-key,x-ca-nonce,x-ca-timestamp",
        "X-Ca-Signature": signature,
    }
    if user_id:
        headers["userId"] = user_id
    if extra_headers:
        headers.update(extra_headers)
    return headers


class HikCentralClient:
    """Async client for HikCentral Professional OpenAPI V3.1.1."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def is_configured(self) -> bool:
        return bool(
            self.settings.hikvision_enabled
            and self.settings.hikvision_base_url
            and self.settings.hikvision_app_key
            and self.settings.hikvision_app_secret
        )

    async def _post(
        self,
        endpoint_uri: str,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError(
                "HikCentral outbound OpenAPI client is not configured "
                "(set HIKVISION_ENABLED=true, HIKVISION_BASE_URL, HIKVISION_APP_KEY, HIKVISION_APP_SECRET)."
            )
        base_url = self.settings.hikvision_base_url.rstrip("/")
        uri = endpoint_uri if endpoint_uri.startswith("/") else f"/{endpoint_uri}"
        headers = build_hcp_headers(
            app_key=self.settings.hikvision_app_key,
            app_secret=self.settings.hikvision_app_secret,
            endpoint_uri=uri,
            user_id=self.settings.hikvision_user_id,
            extra_headers=extra_headers,
        )
        import httpx

        async with httpx.AsyncClient(verify=self.settings.hikvision_verify_ssl, timeout=timeout_s) as client:
            resp = await client.post(f"{base_url}{uri}", headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    async def subscribe_events(
        self,
        event_dest: str,
        *,
        event_types: list[int] | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "eventTypes": event_types or list(DEFAULT_ACS_EVENT_TYPES),
            "eventDest": event_dest,
        }
        tok = token or self.settings.hikvision_webhook_token
        if tok:
            body["token"] = tok
        return await self._post("/artemis/api/eventService/v1/eventSubscriptionByEventTypes", body)

    async def unsubscribe_events(self, event_types: list[int] | None = None) -> dict[str, Any]:
        return await self._post(
            "/artemis/api/eventService/v1/eventUnSubscriptionByEventTypes",
            {"eventTypes": event_types or list(DEFAULT_ACS_EVENT_TYPES)},
        )

    async def view_subscriptions(self) -> dict[str, Any]:
        return await self._post("/artemis/api/eventService/v1/eventSubscriptionView", {})

    async def list_doors(self, *, page_no: int = 1, page_size: int = 100) -> dict[str, Any]:
        return await self._post(
            "/artemis/api/resource/v1/acsDoor/acsDoorList",
            {"pageNo": page_no, "pageSize": page_size},
        )

    async def control_door(
        self,
        door_index_codes: list[str],
        *,
        control_type: int,
        control_direction: int = 0,
    ) -> dict[str, Any]:
        return await self._post(
            "/artemis/api/acs/v1/door/doControl",
            {
                "doorIndexCodes": door_index_codes[:10],
                "controlType": control_type,
                "controlDirection": control_direction,
            },
        )

    async def query_door_events(
        self,
        *,
        start_time: str,
        end_time: str,
        page_no: int = 1,
        page_size: int = 100,
        event_types: list[int] | None = None,
        person_code: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "startTime": start_time,
            "endTime": end_time,
            "pageNo": page_no,
            "pageSize": min(page_size, 500),
        }
        if event_types:
            body["eventTypes"] = event_types
        if person_code:
            body["personCode"] = person_code
        return await self._post("/artemis/api/acs/v1/door/events", body)

    async def fetch_event_picture(self, pic_uri: str, *, domain_id: str = "0") -> dict[str, Any]:
        return await self._post(
            "/artemis/api/acs/v1/event/pictures",
            {"picUri": pic_uri},
            extra_headers={"domainId": domain_id},
        )
