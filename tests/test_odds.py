from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from mlb_betting_bot.clients.provider_http import ProviderHTTPError
from mlb_betting_bot.odds import (
    _RejectRedirects,
    TheOddsAPIClient,
    TheOddsAPIRequestError,
    expected_usage_credits,
)


class _Response:
    def __init__(self, payload: object, headers: dict[str, str] | None = None):
        self.payload = payload
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self, _size=-1) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def test_odds_client_keeps_injected_transport_and_parses_usage() -> None:
    requests: list[tuple[str, int]] = []

    def opener(url: str, *, timeout: int):
        requests.append((url, timeout))
        return _Response(
            [{"id": "event-1"}],
            {
                "x-requests-remaining": "98",
                "x-requests-used": "2",
                "x-requests-last": "1",
            },
        )

    response = TheOddsAPIClient("test-key", opener=opener).fetch_mlb_odds_with_usage()

    assert response.events == [{"id": "event-1"}]
    assert response.usage == {
        "requests_remaining": 98,
        "requests_used": 2,
        "requests_last": 1,
    }
    assert requests[0][1] == 30
    assert "apiKey=test-key" in requests[0][0]


def test_odds_client_uses_injected_event_transport_for_nfl_props() -> None:
    requests: list[str] = []

    def opener(url: str, *, timeout: int):
        requests.append(url)
        assert timeout == 30
        return _Response(
            {"id": "event-1", "bookmakers": []},
            {
                "x-requests-remaining": "97",
                "x-requests-used": "3",
                "x-requests-last": "2",
            },
        )

    response = TheOddsAPIClient("fixture-key", opener=opener).fetch_event_odds_with_usage(
        sport_key="americanfootball_nfl",
        event_id="event-1",
        markets=("player_pass_yds", "player_rush_yds"),
    )

    assert response.events == [{"id": "event-1", "bookmakers": []}]
    assert response.usage["requests_last"] == 2
    assert "/sports/americanfootball_nfl/events/event-1/odds?" in requests[0]
    assert "markets=player_pass_yds%2Cplayer_rush_yds" in requests[0]


def test_odds_client_rejects_unsafe_provider_path_before_transport() -> None:
    client = TheOddsAPIClient(
        "secret",
        opener=lambda *_args, **_kwargs: pytest.fail("transport must not be called"),
    )

    with pytest.raises(ValueError, match="sport_key"):
        client.fetch_sport_odds_with_usage(sport_key="americanfootball_nfl/../../sports")


@pytest.mark.parametrize(
    ("error", "expected_message"),
    [
        (
            HTTPError(
                "https://api.the-odds-api.com/v4/sports/baseball_mlb/odds?apiKey=secret",
                401,
                "apiKey=secret",
                {},
                None,
            ),
            "The Odds API request failed with HTTP status 401",
        ),
        (
            URLError("https://collector.invalid/?apiKey=secret"),
            "The Odds API network request failed",
        ),
    ],
)
def test_odds_client_redacts_http_and_network_errors(error, expected_message) -> None:
    def opener(*_args, **_kwargs):
        raise error

    client = TheOddsAPIClient("secret", opener=opener)

    with pytest.raises(TheOddsAPIRequestError) as raised:
        client.fetch_mlb_odds_with_usage()

    assert str(raised.value) == expected_message
    assert "secret" not in str(raised.value)
    assert "https://" not in str(raised.value)
    assert raised.value.__suppress_context__ is True


def test_odds_client_repr_does_not_expose_api_key() -> None:
    assert "secret" not in repr(TheOddsAPIClient("secret"))


def test_default_transport_rejects_redirects() -> None:
    assert _RejectRedirects().redirect_request(None, None, 302, "Found", {}, "https://evil") is None


def test_odds_client_rejects_plain_http_before_transport() -> None:
    client = TheOddsAPIClient(
        "secret",
        base_url="http://api.the-odds-api.test/v4",
        opener=lambda *_args, **_kwargs: pytest.fail("transport must not be called"),
    )

    with pytest.raises(TheOddsAPIRequestError, match="must use HTTPS"):
        client.fetch_mlb_odds_with_usage()


def test_odds_client_rejects_oversized_response() -> None:
    class OversizedResponse(_Response):
        def read(self, size=-1):
            return b"x" * size

    client = TheOddsAPIClient(
        "secret",
        opener=lambda *_args, **_kwargs: OversizedResponse([]),
    )

    with pytest.raises(ProviderHTTPError, match="exceeded"):
        client.fetch_mlb_odds_with_usage()


def test_odds_client_preserves_redacted_quota_error_and_headers() -> None:
    error = HTTPError(
        "https://api.the-odds-api.com/v4/sports/baseball_mlb/odds?apiKey=secret",
        401,
        "Unauthorized",
        {
            "x-requests-remaining": "2",
            "x-requests-used": "498",
            "x-requests-last": "0",
        },
        BytesIO(b'{"error":"OUT_OF_USAGE_CREDITS","message":"secret"}'),
    )
    client = TheOddsAPIClient("secret", opener=lambda *_args, **_kwargs: (_ for _ in ()).throw(error))

    with pytest.raises(TheOddsAPIRequestError) as raised:
        client.fetch_mlb_odds_with_usage()

    assert raised.value.code == "OUT_OF_USAGE_CREDITS"
    assert raised.value.terminal is True
    assert raised.value.usage == {
        "requests_remaining": 2,
        "requests_used": 498,
        "requests_last": 0,
    }
    assert "secret" not in str(raised.value)


def test_expected_usage_credits_counts_markets_regions_and_bookmaker_groups() -> None:
    assert expected_usage_credits(markets=("h2h", "spreads", "totals")) == 3
    assert expected_usage_credits(markets=("h2h", "totals"), regions="us,eu") == 4
    assert expected_usage_credits(
        markets=("h2h", "spreads"),
        bookmakers=tuple(f"book-{index}" for index in range(11)),
    ) == 4
