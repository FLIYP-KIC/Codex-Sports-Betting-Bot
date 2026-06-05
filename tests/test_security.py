from mlb_betting_bot.security import sign_body, verify_signature


def test_signature_round_trip() -> None:
    body = b'{"task":"score"}'
    timestamp, signature = sign_body("secret", body, timestamp=1_700_000_000)

    assert verify_signature(
        "secret",
        body,
        timestamp,
        signature,
        now=1_700_000_001,
    )


def test_signature_rejects_modified_body() -> None:
    timestamp, signature = sign_body("secret", b'{"task":"score"}', timestamp=1_700_000_000)

    assert not verify_signature(
        "secret",
        b'{"task":"ingest"}',
        timestamp,
        signature,
        now=1_700_000_001,
    )


def test_signature_rejects_stale_timestamp() -> None:
    timestamp, signature = sign_body("secret", b"{}", timestamp=1_700_000_000)

    assert not verify_signature("secret", b"{}", timestamp, signature, now=1_700_001_000)

