from __future__ import annotations

import hashlib
import hmac
import time


def sign_body(secret: str, body: bytes, timestamp: int | None = None) -> tuple[str, str]:
    """Return `(timestamp, signature)` for a local worker request body."""
    if not secret:
        raise ValueError("Secret is required")
    ts = str(timestamp if timestamp is not None else int(time.time()))
    digest = _digest(secret, body, ts)
    return ts, digest


def verify_signature(
    secret: str,
    body: bytes,
    timestamp: str | None,
    signature: str | None,
    tolerance_seconds: int = 300,
    now: int | None = None,
) -> bool:
    """Validate a local-worker HMAC signature."""
    if not secret or not timestamp or not signature:
        return False

    try:
        ts = int(timestamp)
    except ValueError:
        return False

    current = int(time.time()) if now is None else now
    if abs(current - ts) > tolerance_seconds:
        return False

    expected = _digest(secret, body, str(ts))
    return hmac.compare_digest(expected, signature)


def _digest(secret: str, body: bytes, timestamp: str) -> str:
    payload = timestamp.encode("utf-8") + b"." + body
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
