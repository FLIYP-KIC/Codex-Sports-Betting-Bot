from __future__ import annotations

import json
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, build_opener

from mlb_betting_bot.clients.provider_http import (
    ProviderHTTPError,
    read_limited_response,
    require_https_base_url,
)


class TheOddsAPIRequestError(RuntimeError):
    """A provider request failure that is safe to surface in logs and CLI output."""


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _open_without_redirects(url: str, *, timeout: float):
    """Open an Odds API URL without forwarding its query-string credential."""

    return build_opener(_RejectRedirects()).open(url, timeout=timeout)


def _raise_safe_request_error(error: BaseException) -> None:
    if isinstance(error, HTTPError):
        raise TheOddsAPIRequestError(
            f"The Odds API request failed with HTTP status {error.code}"
        ) from None
    raise TheOddsAPIRequestError("The Odds API network request failed") from None


@dataclass(frozen=True)
class OddsAPIResponse:
    events: list[dict[str, Any]]
    usage: dict[str, int | None]


@dataclass(frozen=True)
class TheOddsAPIClient:
    api_key: str = field(repr=False)
    base_url: str = field(default="https://api.the-odds-api.com/v4", repr=False)
    opener: Callable[..., Any] = field(default=_open_without_redirects, repr=False)

    def fetch_mlb_odds(
        self,
        regions: str = "us",
        markets: tuple[str, ...] = ("h2h", "spreads", "totals"),
        odds_format: str = "american",
        bookmakers: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        return self.fetch_mlb_odds_with_usage(
            regions=regions,
            markets=markets,
            odds_format=odds_format,
            bookmakers=bookmakers,
        ).events

    def fetch_mlb_odds_with_usage(
        self,
        regions: str = "us",
        markets: tuple[str, ...] = ("h2h", "spreads", "totals"),
        odds_format: str = "american",
        bookmakers: tuple[str, ...] | None = None,
    ) -> OddsAPIResponse:
        _validate_odds_base_url(self.base_url)
        params = {
            "apiKey": self.api_key,
            "regions": regions,
            "markets": ",".join(markets),
            "oddsFormat": odds_format,
        }
        if bookmakers:
            params["bookmakers"] = ",".join(bookmakers)

        url = f"{self.base_url}/sports/baseball_mlb/odds?{urlencode(params)}"
        try:
            with self.opener(url, timeout=30) as response:
                payload = read_limited_response(response).decode("utf-8")
                usage = {
                    "requests_remaining": _optional_int(
                        response.headers.get("x-requests-remaining")
                    ),
                    "requests_used": _optional_int(response.headers.get("x-requests-used")),
                    "requests_last": _optional_int(response.headers.get("x-requests-last")),
                }
        except (HTTPError, URLError, HTTPException, TimeoutError, OSError) as error:
            _raise_safe_request_error(error)
        data = json.loads(payload)
        if not isinstance(data, list):
            raise ValueError("Expected odds API response to be a list")
        return OddsAPIResponse(events=data, usage=usage)


def _optional_int(value: str | None) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def _validate_odds_base_url(base_url: str) -> None:
    try:
        require_https_base_url("the_odds_api", base_url)
    except ProviderHTTPError:
        raise TheOddsAPIRequestError(
            "The Odds API base URL must use HTTPS without embedded credentials"
        ) from None
