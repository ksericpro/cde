"""Standard Webhooks HMAC-SHA256 signature verification & replay protection.

Specification:
  - Secret format: ``whsec_<base64_encoded_key>`` (base64-decoded prior to HMAC)
  - Signed content: exact raw bytes ``{webhook-id}.{webhook-timestamp}.{raw_body}``
  - Signature header: space-delimited tokens of form ``v1,<base64_hmac_sha256>``
  - Replay window: rejects timestamps older/newer than ``tolerance_seconds`` (default 300s)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid


class WebhookVerificationError(Exception):
    """Raised when Standard Webhooks headers are missing, expired, or invalid."""


def decode_webhook_secret(secret: str) -> bytes:
    """Decode a Standard Webhooks secret (`whsec_<base64>` or raw base64)."""
    raw = secret.strip()
    if raw.startswith("whsec_"):
        raw = raw[len("whsec_") :]
    try:
        return base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise WebhookVerificationError("Invalid webhook signing secret encoding.") from exc


def compute_signature(secret: str, webhook_id: str, webhook_timestamp: str, raw_body: bytes) -> str:
    """Compute a Standard Webhooks `v1,<base64>` signature over exact raw payload bytes."""
    key = decode_webhook_secret(secret)
    signed_bytes = f"{webhook_id}.{webhook_timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(key, signed_bytes, hashlib.sha256).digest()
    return f"v1,{base64.b64encode(digest).decode('ascii')}"


def sign_webhook_payload(
    secret: str,
    raw_body: bytes,
    *,
    webhook_id: str | None = None,
    webhook_timestamp: int | None = None,
) -> dict[str, str]:
    """Build valid Standard Webhooks headers for testing or outbound signing."""
    msg_id = webhook_id or f"msg_{uuid.uuid4().hex}"
    ts = str(int(time.time()) if webhook_timestamp is None else int(webhook_timestamp))
    sig = compute_signature(secret, msg_id, ts, raw_body)
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": ts,
        "webhook-signature": sig,
    }


def verify_webhook_signature(
    *,
    secret: str,
    raw_body: bytes,
    webhook_id: str | None,
    webhook_timestamp: str | None,
    webhook_signature: str | None,
    tolerance_seconds: int = 300,
    now_epoch: int | None = None,
) -> None:
    """Verify Standard Webhooks HMAC-SHA256 signature and timestamp freshness."""
    if not webhook_id or not webhook_timestamp or not webhook_signature:
        raise WebhookVerificationError(
            "Missing required Standard Webhooks headers (webhook-id, webhook-timestamp, webhook-signature)."
        )

    try:
        ts_int = int(webhook_timestamp)
    except ValueError as exc:
        raise WebhookVerificationError("Invalid webhook-timestamp header; expected Unix epoch seconds.") from exc

    now = int(time.time()) if now_epoch is None else int(now_epoch)
    if abs(now - ts_int) > tolerance_seconds:
        raise WebhookVerificationError(
            f"Webhook timestamp outside allowed replay window (±{tolerance_seconds}s)."
        )

    expected = compute_signature(secret, webhook_id, webhook_timestamp, raw_body)
    expected_digest = expected.split(",", 1)[1]

    provided_tokens = [tok.strip() for tok in webhook_signature.split(" ") if tok.strip()]
    for token in provided_tokens:
        if "," not in token:
            continue
        version, sig_val = token.split(",", 1)
        if version == "v1" and hmac.compare_digest(sig_val, expected_digest):
            return

    raise WebhookVerificationError("Invalid webhook-signature HMAC-SHA256 digest.")
