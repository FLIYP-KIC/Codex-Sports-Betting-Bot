from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from mlb_betting_bot.clients.provider_http import ProviderResponse, Transport, request_json


@dataclass(frozen=True)
class BallDontLieClient:
    api_key: str = field(repr=False)
    base_url: str = field(default="https://api.balldontlie.io/mlb/v1", repr=False)
    timeout: float = 20
    retries: int = 0
    transport: Transport | None = field(default=None, repr=False)

    def fetch_teams(self) -> ProviderResponse:
        return self._get("teams")

    def fetch_games(self, game_date: date) -> ProviderResponse:
        return self._get(
            "games",
            params={"dates[]": [game_date.isoformat()], "per_page": 100},
        )

    def fetch_players(self, *, team_ids: list[int] | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"per_page": 100}
        if team_ids:
            params["team_ids[]"] = team_ids
        rows: list[dict[str, Any]] = []
        cursor: int | None = None
        while True:
            response = self._get("players", params={**params, **({"cursor": cursor} if cursor else {})})
            payload = response.payload if isinstance(response.payload, dict) else {}
            rows.extend(payload.get("data") or [])
            cursor = (payload.get("meta") or {}).get("next_cursor")
            if not cursor:
                return rows

    def fetch_players_page(self, *, team_ids: list[int] | None = None) -> ProviderResponse:
        params: dict[str, Any] = {"per_page": 100}
        if team_ids:
            params["team_ids[]"] = team_ids
        return self._get("players", params=params)

    @staticmethod
    def usage(response: ProviderResponse) -> dict[str, int | None]:
        def integer(*names: str) -> int | None:
            for name in names:
                try:
                    return int(response.headers.get(name, ""))
                except ValueError:
                    continue
            return None

        return {
            "requests_remaining": integer("ratelimit-remaining", "x-ratelimit-remaining"),
            "requests_limit": integer("ratelimit-limit", "x-ratelimit-limit"),
            "retry_after_seconds": integer("retry-after"),
        }

    def _get(self, path: str, params: dict[str, Any] | None = None) -> ProviderResponse:
        return request_json(
            provider="balldontlie",
            base_url=self.base_url,
            path=path,
            params=params,
            headers={"Authorization": self.api_key},
            timeout=self.timeout,
            retries=self.retries,
            transport=self.transport,
        )
