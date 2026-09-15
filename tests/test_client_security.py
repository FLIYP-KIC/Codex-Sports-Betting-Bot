from __future__ import annotations

from urllib.error import HTTPError

import pytest

from mlb_betting_bot.clients.api_sports import APISportsClient
from mlb_betting_bot.clients.balldontlie import BallDontLieClient
from mlb_betting_bot.clients.crawl4ai import Crawl4AIClient
from mlb_betting_bot.clients.firecrawl import FirecrawlClient
from mlb_betting_bot.clients.provider_http import (
    MAX_PROVIDER_RESPONSE_BYTES,
    ProviderHTTPError,
    RejectRedirects,
    read_limited_response,
    request_json,
)
from mlb_betting_bot.clients.sharpapi import SharpAPIClient
from mlb_betting_bot.clients.sportsgameodds import SportsGameOddsClient
from mlb_betting_bot.clients.sportradar_nfl import SportradarNFLClient
from mlb_betting_bot.clients.sportsdataio import SportsDataIOTrialClient
from mlb_betting_bot.clients.supabase import SupabaseClient
from mlb_betting_bot.config import Settings
from mlb_betting_bot.telegram import TelegramRequestError, send_telegram_message


SENTINEL = "sentinel-secret-value-that-must-not-leak"


def test_settings_repr_redacts_every_credential(monkeypatch) -> None:
    for name in (
        "LOCAL_WORKER_SECRET",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "FIRECRAWL_API_KEY",
        "SUPABASE_KEY",
        "THE_ODDS_API_KEY",
        "SPORTSDATAIO_API_KEY",
        "ODDS_API_IO_KEY",
        "SHARPAPI_KEY",
        "SPORTSGAMEODDS_API_KEY",
        "KAGGLE_KEY",
        "VISUAL_CROSSING_API_KEY",
        "OPENWEATHER_API_KEY",
        "BALLDONTLIE_API_KEY",
        "API_SPORTS_API_KEY",
        "CRAWL4AI_API_TOKEN",
        "SPORTRADAR_NFL_API_KEY",
    ):
        monkeypatch.setenv(name, SENTINEL)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://mlb_bot:{SENTINEL}@localhost:5432/mlb_betting",
    )

    assert SENTINEL not in repr(Settings.from_env())


@pytest.mark.parametrize(
    "client",
    [
        BallDontLieClient(SENTINEL),
        APISportsClient(SENTINEL),
        SharpAPIClient(SENTINEL),
        SportsGameOddsClient(SENTINEL),
        SportsDataIOTrialClient(SENTINEL),
        FirecrawlClient("http://127.0.0.1:3002", api_key=SENTINEL),
        Crawl4AIClient("http://127.0.0.1:11235", api_token=SENTINEL),
        SupabaseClient("https://project.supabase.co", SENTINEL),
        SportradarNFLClient(SENTINEL),
    ],
)
def test_client_repr_does_not_expose_credentials(client) -> None:
    assert SENTINEL not in repr(client)


def test_credentialed_provider_rejects_plain_http_even_with_injected_transport() -> None:
    with pytest.raises(ProviderHTTPError, match="must use HTTPS"):
        request_json(
            provider="test",
            base_url="http://provider.test",
            path="games",
            transport=lambda *_args: pytest.fail("transport must not be called"),
        )


def test_shared_transport_rejects_redirects() -> None:
    assert (
        RejectRedirects().redirect_request(
            None,
            None,
            302,
            "Found",
            {},
            "https://redirect.invalid",
        )
        is None
    )


def test_provider_response_reader_rejects_oversized_payload() -> None:
    class OversizedResponse:
        def read(self, size):
            return b"x" * size

    with pytest.raises(ProviderHTTPError, match="exceeded"):
        read_limited_response(OversizedResponse(), max_bytes=MAX_PROVIDER_RESPONSE_BYTES)


def test_telegram_http_error_never_exposes_token(monkeypatch) -> None:
    error = HTTPError(
        f"https://api.telegram.org/bot{SENTINEL}/sendMessage",
        401,
        SENTINEL,
        {},
        None,
    )

    def failing_opener(*_args, **_kwargs):
        raise error

    monkeypatch.setattr("mlb_betting_bot.telegram.open_without_redirects", failing_opener)

    with pytest.raises(TelegramRequestError) as exc_info:
        send_telegram_message(SENTINEL, "chat", "test")

    assert SENTINEL not in str(exc_info.value)
    assert "https://" not in str(exc_info.value)
    assert exc_info.value.__suppress_context__ is True
