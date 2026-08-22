from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from mlb_betting_bot.clients.provider_http import ProviderResponse, Transport, request_json


@dataclass(frozen=True)
class APISportsClient:
    api_key: str = field(repr=False)
    base_url: str = field(default="https://v1.baseball.api-sports.io", repr=False)
    timeout: float = 20
    retries: int = 1
    transport: Transport | None = field(default=None, repr=False)

    def fetch_leagues(self, search: str = "MLB") -> ProviderResponse:
        return self._get("leagues", {"search": search})

    def fetch_games(self, game_date: date, *, league_id: int, season: int) -> ProviderResponse:
        return self._get(
            "games",
            {"date": game_date.isoformat(), "league": league_id, "season": season},
        )

    def fetch_standings(self, *, league_id: int, season: int) -> ProviderResponse:
        return self._get("standings", {"league": league_id, "season": season})

    def fetch_odds(self, game_date: date, *, league_id: int, season: int) -> ProviderResponse:
        return self._get(
            "odds",
            {"date": game_date.isoformat(), "league": league_id, "season": season},
        )

    def _get(self, path: str, params: dict[str, Any]) -> ProviderResponse:
        return request_json(
            provider="api_sports",
            base_url=self.base_url,
            path=path,
            params=params,
            headers={"x-apisports-key": self.api_key},
            timeout=self.timeout,
            retries=self.retries,
            transport=self.transport,
        )

    @staticmethod
    def usage(response: ProviderResponse) -> dict[str, int | None]:
        def integer(name: str) -> int | None:
            try:
                return int(response.headers.get(name, ""))
            except ValueError:
                return None

        return {
            "requests_remaining": integer("x-ratelimit-requests-remaining"),
            "requests_limit": integer("x-ratelimit-requests-limit"),
        }
