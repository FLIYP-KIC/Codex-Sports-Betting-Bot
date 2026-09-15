from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from mlb_betting_bot.clients.provider_http import ProviderResponse, Transport, request_json


_GAME_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_PRODUCTION_HOST = "api.sportradar.com"
_PRODUCTION_PATH = "/nfl/official/production/v7/en"


@dataclass(frozen=True)
class SportradarNFLClient:
    """Licensed Sportradar NFL v7 client with credentials confined to a header."""

    api_key: str = field(repr=False)
    base_url: str = field(
        default="https://api.sportradar.com/nfl/official/production/v7/en",
        repr=False,
    )
    timeout: float = 20
    # Every outbound request must have one matching durable quota reservation.
    retries: int = 0
    transport: Transport | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        parsed = urlsplit(self.base_url.rstrip("/"))
        if (
            parsed.scheme != "https"
            or parsed.hostname != _PRODUCTION_HOST
            or parsed.path != _PRODUCTION_PATH
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("Sportradar NFL requires the reviewed production v7 endpoint")
        if not self.api_key.strip():
            raise ValueError("Sportradar NFL API key is required")

    def fetch_weekly_schedule(
        self, *, season: int, season_type: str, week: int
    ) -> ProviderResponse:
        normalized_type = season_type.strip().upper()
        if season < 1999 or normalized_type not in {"PRE", "REG", "PST"}:
            raise ValueError("invalid Sportradar NFL season")
        if week < 1 or week > 23:
            raise ValueError("invalid Sportradar NFL week")
        return self._request(f"games/{season}/{normalized_type}/{week}/schedule.json")

    def fetch_game_roster(self, *, game_id: str) -> ProviderResponse:
        normalized = game_id.strip().lower()
        if _GAME_ID.fullmatch(normalized) is None:
            raise ValueError("invalid Sportradar NFL game id")
        return self._request(f"games/{normalized}/roster.json")

    def _request(self, path: str) -> ProviderResponse:
        return request_json(
            provider="sportradar_nfl_official",
            base_url=self.base_url,
            path=path,
            headers={"x-api-key": self.api_key},
            timeout=self.timeout,
            retries=self.retries,
            transport=self.transport,
        )
