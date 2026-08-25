from __future__ import annotations

from datetime import datetime, timezone

import pytest

from mlb_betting_bot.odds import OddsAPIResponse, TheOddsAPIRequestError
from mlb_betting_bot.odds_quota import (
    OddsQuotaBlocked,
    OddsQuotaPolicy,
    fetch_mlb_odds_with_quota,
)


class _Store:
    def __init__(self, claim):
        self.claim = claim
        self.claim_kwargs = None
        self.finished = None

    def claim_provider_credit_request(self, **kwargs):
        self.claim_kwargs = kwargs
        return self.claim

    def finish_provider_credit_request(self, request_id, **kwargs):
        self.finished = {"request_id": request_id, **kwargs}


class _Client:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = 0

    def fetch_mlb_odds_with_usage(self, **_kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.response


def test_quota_preflight_blocks_without_network_io() -> None:
    store = _Store({"allowed": False, "reason": "protected_reserve"})
    client = _Client()

    with pytest.raises(OddsQuotaBlocked, match="protected_reserve"):
        fetch_mlb_odds_with_quota(
            client=client,
            store=store,
            policy=OddsQuotaPolicy(),
            category="morning",
        )

    assert client.calls == 0
    assert store.claim_kwargs["expected_credits"] == 3


def test_quota_success_reconciles_provider_headers() -> None:
    response = OddsAPIResponse(
        events=[{"id": "event"}],
        usage={"requests_last": 3, "requests_used": 103, "requests_remaining": 397},
    )
    store = _Store({"allowed": True, "request_id": "request-1"})

    returned = fetch_mlb_odds_with_quota(
        client=_Client(response=response),
        store=store,
        policy=OddsQuotaPolicy(),
        category="morning",
        requested_at=datetime(2026, 8, 24, tzinfo=timezone.utc),
    )

    assert returned == response
    assert store.finished == {
        "request_id": "request-1",
        "status": "success",
        "http_status": 200,
        "error_code": None,
        "usage": response.usage,
        "terminal": False,
    }


def test_terminal_error_is_recorded_for_circuit_opening() -> None:
    error = TheOddsAPIRequestError(
        "The Odds API request failed with HTTP status 401 (OUT_OF_USAGE_CREDITS)",
        status=401,
        code="OUT_OF_USAGE_CREDITS",
        usage={"requests_last": 0, "requests_used": 500, "requests_remaining": 0},
    )
    store = _Store({"allowed": True, "request_id": "request-2"})

    with pytest.raises(TheOddsAPIRequestError):
        fetch_mlb_odds_with_quota(
            client=_Client(error=error),
            store=store,
            policy=OddsQuotaPolicy(),
            category="t30",
        )

    assert store.finished["terminal"] is True
    assert store.finished["error_code"] == "OUT_OF_USAGE_CREDITS"
