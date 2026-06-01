from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen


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
        data = json.loads(payload)
        if not isinstance(data, list):
            raise ValueError("Expected odds API response to be a list")
        return data

