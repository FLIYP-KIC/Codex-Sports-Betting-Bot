from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen


@dataclass(frozen=True)
class OddsAPIResponse:
    events: list[dict[str, Any]]
    usage: dict[str, int | None]


@dataclass(frozen=True)
class TheOddsAPIClient:
    api_key: str
    base_url: str = "https://api.the-odds-api.com/v4"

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
        params = {
            "apiKey": self.api_key,
            "regions": regions,
            "markets": ",".join(markets),
            "oddsFormat": odds_format,
        }
        if bookmakers:
            params["bookmakers"] = ",".join(bookmakers)

        url = f"{self.base_url}/sports/baseball_mlb/odds?{urlencode(params)}"
        with urlopen(url, timeout=30) as response:
            payload = response.read().decode("utf-8")
            usage = {
                "requests_remaining": _optional_int(response.headers.get("x-requests-remaining")),
                "requests_used": _optional_int(response.headers.get("x-requests-used")),
                "requests_last": _optional_int(response.headers.get("x-requests-last")),
            }
        data = json.loads(payload)
        if not isinstance(data, list):
            raise ValueError("Expected odds API response to be a list")
        return OddsAPIResponse(events=data, usage=usage)


def _optional_int(value: str | None) -> int | None:
    if value in (None, ""):
        return None
    return int(value)

