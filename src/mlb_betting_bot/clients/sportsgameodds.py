from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from mlb_betting_bot.clients.provider_http import ProviderResponse, Transport, request_json


MAIN_ODD_IDS = (
    "points-home-game-ml-home",
    "points-away-game-ml-away",
    "points-home-game-sp-home",
    "points-away-game-sp-away",
    "points-all-game-ou-over",
    "points-all-game-ou-under",
)


@dataclass(frozen=True)
class SportsGameOddsClient:
    """Bounded SportsGameOdds free-tier client for MLB main-market shadow data."""

    api_key: str = field(repr=False)
    base_url: str = field(default="https://api.sportsgameodds.com/v2", repr=False)
    timeout: float = 20
    retries: int = 1
    transport: Transport | None = field(default=None, repr=False)

    def fetch_mlb_events(
        self,
        game_date: date,
        *,
        cursor: str | None = None,
        limit: int = 30,
    ) -> ProviderResponse:
        if limit <= 0 or limit > 30:
            raise ValueError("SportsGameOdds event limit must be between 1 and 30")
        starts_after = datetime.combine(game_date, time.min, tzinfo=timezone.utc)
        starts_before = starts_after + timedelta(days=2)
        params: dict[str, Any] = {
            "leagueID": "MLB",
            "oddsAvailable": "true",
            "started": "false",
            "ended": "false",
            "cancelled": "false",
            "oddID": ",".join(MAIN_ODD_IDS),
            "includeAltLines": "false",
            "startsAfter": starts_after.isoformat().replace("+00:00", "Z"),
            "startsBefore": starts_before.isoformat().replace("+00:00", "Z"),
            "limit": limit,
        }
        if cursor:
            params["cursor"] = cursor
        return request_json(
            provider="sportsgameodds",
            base_url=self.base_url,
            path="events",
            params=params,
            headers={"X-Api-Key": self.api_key},
            timeout=self.timeout,
            retries=self.retries,
            transport=self.transport,
        )

    def fetch_usage(self) -> ProviderResponse:
        return request_json(
            provider="sportsgameodds",
            base_url=self.base_url,
            path="account/usage",
            headers={"X-Api-Key": self.api_key},
            timeout=self.timeout,
            retries=self.retries,
            transport=self.transport,
        )

    @staticmethod
    def rows(response: ProviderResponse) -> list[dict[str, Any]]:
        payload = response.payload
        if not isinstance(payload, dict) or payload.get("success") is not True:
            return []
        data = payload.get("data")
        if not isinstance(data, list):
            return []
        return [row for row in data if isinstance(row, dict)]

    @staticmethod
    def next_cursor(response: ProviderResponse) -> str | None:
        payload = response.payload
        if not isinstance(payload, dict):
            return None
        value = payload.get("nextCursor")
        return str(value) if value else None

    @staticmethod
    def usage_metadata(response: ProviderResponse) -> dict[str, Any]:
        payload = response.payload
        data = payload.get("data") if isinstance(payload, dict) else None
        rate_limits = data.get("rateLimits") if isinstance(data, dict) else None
        return rate_limits if isinstance(rate_limits, dict) else {}
