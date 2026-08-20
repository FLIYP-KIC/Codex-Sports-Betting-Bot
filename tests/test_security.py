import pytest

from mlb_betting_bot.security import (
    NonceReplayGuard,
    sign_request,
    validate_worker_secret,
    verify_signature,
)


WORKER_SECRET = "test-worker-secret-with-32-characters"
METHOD = "POST"
PATH = "/jobs/score/daily"


def test_signature_round_trip() -> None:
    body = b'{"task":"score"}'
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        body,
        method=METHOD,
        path=PATH,
        timestamp=1_700_000_000,
    )

    assert verify_signature(
        WORKER_SECRET,
        body,
        timestamp,
        signature,
        nonce=nonce,
        method=METHOD,
        path=PATH,
        now=1_700_000_001,
    )


def test_signature_rejects_modified_body() -> None:
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        b'{"task":"score"}',
        method=METHOD,
        path=PATH,
        timestamp=1_700_000_000,
    )

    assert not verify_signature(
        WORKER_SECRET,
        b'{"task":"ingest"}',
        timestamp,
        signature,
        nonce=nonce,
        method=METHOD,
        path=PATH,
        now=1_700_000_001,
    )


def test_signature_rejects_stale_timestamp() -> None:
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        b"{}",
        method=METHOD,
        path=PATH,
        timestamp=1_700_000_000,
    )

    assert not verify_signature(
        WORKER_SECRET,
        b"{}",
        timestamp,
        signature,
        nonce=nonce,
        method=METHOD,
        path=PATH,
        now=1_700_001_000,
    )


def test_signature_is_bound_to_method_and_path() -> None:
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        b"{}",
        method="GET",
        path="/cards/latest",
        timestamp=1_700_000_000,
    )

    assert not verify_signature(
        WORKER_SECRET,
        b"{}",
        timestamp,
        signature,
        nonce=nonce,
        method="POST",
        path="/jobs/score/daily",
        now=1_700_000_001,
    )


def test_signature_rejects_excessive_future_timestamp() -> None:
    timestamp, nonce, signature = sign_request(
        WORKER_SECRET,
        b"{}",
        method=METHOD,
        path=PATH,
        timestamp=1_700_000_031,
    )

    assert not verify_signature(
        WORKER_SECRET,
        b"{}",
        timestamp,
        signature,
        nonce=nonce,
        method=METHOD,
        path=PATH,
        now=1_700_000_000,
    )


def test_nonce_guard_retains_nonce_through_signature_expiry() -> None:
    guard = NonceReplayGuard()
    nonce = "unique_nonce_value_12345"

    assert guard.consume(nonce, expires_at=1_300, now=1_000)
    assert not guard.consume(nonce, expires_at=1_300, now=1_300)
    assert not guard.consume(nonce, expires_at=1_300, now=1_301)


@pytest.mark.parametrize("secret", [None, "", "x" * 31, " " * 32])
def test_worker_secret_rejects_missing_or_weak_values(secret: str | None) -> None:
    with pytest.raises(ValueError, match="at least 32 characters"):
        validate_worker_secret(secret)


def test_signature_rejects_weak_secret() -> None:
    assert not verify_signature(
        "short",
        b"{}",
        "1700000000",
        "not-a-signature",
        nonce="unique_nonce_value_12345",
        method=METHOD,
        path=PATH,
    )
