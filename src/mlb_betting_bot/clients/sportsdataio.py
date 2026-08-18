from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mlb_betting_bot.clients.provider_http import Transport, request_json


@dataclass(frozen=True)
class SportsDataIOTrialClient:
    api_key: str
    base_url: str = "https://api.sportsdata.io/v3/mlb"
    timeout: float = 20
    transport: Transport | None = None

    def probe_contract(self) -> dict[str, Any]:
        response = request_json(
            provider="sportsdataio_trial",
            base_url=self.base_url,
            path="scores/json/Stadiums",
            headers={"Ocp-Apim-Subscription-Key": self.api_key},
            timeout=self.timeout,
            retries=0,
            transport=self.transport,
        )
        return {
            "non_production": True,
            "contract_test_only": True,
            "status": response.status,
            "shape": _shape(response.payload),
        }


def _shape(value: Any, depth: int = 0) -> Any:
    if depth >= 3:
        return type(value).__name__
    if isinstance(value, dict):
        return {str(key): _shape(item, depth + 1) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return {"type": "list", "length": len(value), "item": _shape(value[0], depth + 1) if value else None}
    return type(value).__name__
