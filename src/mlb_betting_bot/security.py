from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time


MIN_WORKER_SECRET_CHARS = 32
MIN_WORKER_NONCE_CHARS = 16
MAX_WORKER_NONCE_CHARS = 128
WORKER_SIGNATURE_VERSION = "v2"
WORKER_SIGNATURE_TOLERANCE_SECONDS = 300
WORKER_MAX_FUTURE_SKEW_SECONDS = 30


def validate_worker_secret(secret: str | None) -> str:
    """Return a worker secret only when it meets the minimum strength policy."""
    if secret is None or len(secret) < MIN_WORKER_SECRET_CHARS or not secret.strip():
        raise ValueError(
            f"LOCAL_WORKER_SECRET must contain at least {MIN_WORKER_SECRET_CHARS} characters"
        )
    return secret


def sign_request(
    secret: str,
    body: bytes,
    *,
    method: str,
    path: str,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> tuple[str, str, str]:
    """Return `(timestamp, nonce, signature)` bound to one method, path, and body."""

    secret = validate_worker_secret(secret)
    normalized_method, normalized_path = _validate_request_target(method, path)
    ts = str(timestamp if timestamp is not None else int(time.time()))
    nonce_value = nonce or secrets.token_urlsafe(24)
    if not _valid_nonce(nonce_value):
        raise ValueError(
            f"Worker nonce must contain {MIN_WORKER_NONCE_CHARS}-"
            f"{MAX_WORKER_NONCE_CHARS} URL-safe characters"
        )
    digest = _digest(
        secret,
        body,
        ts,
        nonce_value,
        normalized_method,
        normalized_path,
    )
    return ts, nonce_value, digest


def verify_signature(
    secret: str,
    body: bytes,
    timestamp: str | None,
    signature: str | None,
    *,
    nonce: str | None,
    method: str,
    path: str,
    tolerance_seconds: int = WORKER_SIGNATURE_TOLERANCE_SECONDS,
    max_future_skew_seconds: int = WORKER_MAX_FUTURE_SKEW_SECONDS,
    now: int | None = None,
) -> bool:
    """Validate a route-bound local-worker HMAC signature."""
    try:
        secret = validate_worker_secret(secret)
        normalized_method, normalized_path = _validate_request_target(method, path)
    except ValueError:
        return False
    if (
        not timestamp
        or not signature
        or len(signature) != 64
        or not _valid_nonce(nonce)
    ):
        return False

    try:
        ts = int(timestamp)
    except ValueError:
        return False

    current = int(time.time()) if now is None else now
    age_seconds = current - ts
    if age_seconds > tolerance_seconds or age_seconds < -max_future_skew_seconds:
        return False

    expected = _digest(
        secret,
        body,
        str(ts),
        str(nonce),
        normalized_method,
        normalized_path,
    )
    return hmac.compare_digest(expected, signature)


class NonceReplayGuard:
    """Bounded in-process one-time nonce store for the single-worker deployment."""

    def __init__(self, *, max_entries: int = 10_000):
        self.max_entries = max_entries
        self._seen: dict[str, int] = {}
        self._lock = threading.Lock()

    def consume(
        self,
        nonce: str | None,
        *,
        expires_at: int,
        now: int | None = None,
    ) -> bool:
        if not _valid_nonce(nonce):
            return False
        current = int(time.time()) if now is None else now
        if expires_at < current:
            return False
        with self._lock:
            self._seen = {
                value: expiry
                for value, expiry in self._seen.items()
                if expiry >= current
            }
            nonce_value = str(nonce)
            if nonce_value in self._seen or len(self._seen) >= self.max_entries:
                return False
            self._seen[nonce_value] = expires_at
            return True


def _validate_request_target(method: str, path: str) -> tuple[str, str]:
    normalized_method = method.strip().upper()
    if not re.fullmatch(r"[A-Z]+", normalized_method):
        raise ValueError("Worker request method is invalid")
    if not path.startswith("/") or "?" in path or "\r" in path or "\n" in path:
        raise ValueError("Worker request path must be a canonical path without a query")
    return normalized_method, path


def _valid_nonce(nonce: str | None) -> bool:
    return bool(
        nonce
        and MIN_WORKER_NONCE_CHARS <= len(nonce) <= MAX_WORKER_NONCE_CHARS
        and re.fullmatch(r"[A-Za-z0-9_-]+", nonce)
    )


def _digest(
    secret: str,
    body: bytes,
    timestamp: str,
    nonce: str,
    method: str,
    path: str,
) -> str:
    payload = b"\n".join(
        (
            WORKER_SIGNATURE_VERSION.encode("ascii"),
            method.encode("ascii"),
            path.encode("utf-8"),
            timestamp.encode("ascii"),
            nonce.encode("ascii"),
            body,
        )
    )
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
