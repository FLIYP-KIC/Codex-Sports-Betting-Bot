from __future__ import annotations

import hashlib
import hmac
import os
import re
from pathlib import Path


MAX_MODEL_ARTIFACT_BYTES = 100 * 1024 * 1024


def artifact_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def read_verified_model_artifact(
    path: Path,
    *,
    digest_env: str,
    expected_sha256: str | None = None,
) -> tuple[bytes, str]:
    """Read the exact bytes to deserialize only after a trusted digest matches."""

    if not path.is_file():
        raise FileNotFoundError(f"Model artifact does not exist: {path}")
    expected = (expected_sha256 or os.getenv(digest_env) or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError(f"{digest_env} must contain the trusted artifact SHA-256")
    with path.open("rb") as handle:
        payload = handle.read(MAX_MODEL_ARTIFACT_BYTES + 1)
    if len(payload) > MAX_MODEL_ARTIFACT_BYTES:
        raise ValueError("Model artifact exceeds the configured size limit")
    actual = hashlib.sha256(payload).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise ValueError("Model artifact SHA-256 does not match the trusted digest")
    return payload, actual
