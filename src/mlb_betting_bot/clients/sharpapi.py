from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mlb_betting_bot.clients.provider_http import ProviderResponse, Transport, request_json


@dataclass(frozen=True)
class SharpAPIClient:
    """Bounded free-tier client for delayed auxiliary MLB run-line quotes."""

    api_key: str = field(repr=False)
    base_url: str = field(default="https://api.sharpapi.io", repr=False)
    timeout: float = 20
    retries: int = 1
    transport: Transport | None = field(default=None, repr=False)

    def fetch_mlb_run_lines(self, *, cursor: str | None = None) -> ProviderResponse:
        params: dict[str, Any] = {
            "sport": "baseball",
            "league": "mlb",
            "market": "run_line",
            "is_live": "false",
            "limit": 200,
        }
        if cursor:
            params["cursor"] = cursor
        return request_json(
            provider="sharpapi",
            base_url=self.base_url,
            path="api/v1/odds",
            params=params,
            headers={"X-API-Key": self.api_key},
            timeout=self.timeout,
            retries=self.retries,
            transport=self.transport,
        )

    @staticmethod
    def rows(response: ProviderResponse) -> list[dict[str, Any]]:
        payload = response.payload
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            return []
        return [row for row in payload["data"] if isinstance(row, dict)]

    @staticmethod
    def usage(response: ProviderResponse) -> dict[str, int | None]:
        def integer(name: str) -> int | None:
            try:
                return int(response.headers.get(name, ""))
            except (TypeError, ValueError):
                return None

        return {
            "requests_remaining": integer("x-ratelimit-remaining"),
            "requests_limit_per_minute": integer("x-ratelimit-limit"),
            "reset_epoch": integer("x-ratelimit-reset"),
            "data_delay_seconds": integer("x-data-delay"),
        }
