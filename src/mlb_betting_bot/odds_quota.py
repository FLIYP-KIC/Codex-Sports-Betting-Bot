from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from mlb_betting_bot.odds import (
    OddsAPIResponse,
    TheOddsAPIClient,
    TheOddsAPIRequestError,
    expected_usage_credits,
)


class OddsQuotaBlocked(RuntimeError):
    """Raised before network I/O when the configured allowance is unavailable."""


class OddsCreditStore(Protocol):
    def claim_provider_credit_request(self, **kwargs: Any) -> dict[str, Any]: ...

    def finish_provider_credit_request(self, request_id: str, **kwargs: Any) -> None: ...


@dataclass(frozen=True)
class OddsQuotaPolicy:
    monthly_limit: int = 500
    daily_limit: int = 12
    protected_reserve: int = 12
    consumer_id: str = "mlb-betting-bot"


def quota_policy_from_settings(settings: Any) -> OddsQuotaPolicy:
    return OddsQuotaPolicy(
        monthly_limit=settings.the_odds_api_monthly_budget,
        daily_limit=settings.the_odds_api_daily_budget,
        protected_reserve=settings.the_odds_api_protected_reserve,
        consumer_id=settings.the_odds_api_consumer_id,
    )


def fetch_mlb_odds_with_quota(
    *,
    client: TheOddsAPIClient,
    store: OddsCreditStore,
    policy: OddsQuotaPolicy,
    category: str,
    markets: tuple[str, ...] = ("h2h", "spreads", "totals"),
    regions: str = "us",
    bookmakers: tuple[str, ...] | None = None,
    requested_at: datetime | None = None,
) -> OddsAPIResponse:
    timestamp = requested_at or datetime.now(timezone.utc)
    expected = expected_usage_credits(
        markets=markets,
        regions=regions,
        bookmakers=bookmakers,
    )
    claim = store.claim_provider_credit_request(
        provider="the_odds_api",
        consumer_id=policy.consumer_id,
        category=category,
        endpoint="/v4/sports/baseball_mlb/odds",
        markets=markets,
        regions=regions,
        bookmakers=bookmakers or (),
        expected_credits=expected,
        monthly_limit=policy.monthly_limit,
        daily_limit=policy.daily_limit,
        protected_reserve=policy.protected_reserve,
        requested_at=timestamp,
    )
    if not claim.get("allowed"):
        reason = str(claim.get("reason") or "quota_unavailable")
        raise OddsQuotaBlocked(f"The Odds API request blocked before network I/O: {reason}")

    request_id = str(claim["request_id"])
    try:
        response = client.fetch_mlb_odds_with_usage(
            regions=regions,
            markets=markets,
            bookmakers=bookmakers,
        )
    except TheOddsAPIRequestError as exc:
        store.finish_provider_credit_request(
            request_id,
            status="error",
            http_status=exc.status,
            error_code=exc.code,
            usage=exc.usage,
            terminal=exc.terminal,
        )
        raise

    store.finish_provider_credit_request(
        request_id,
        status="success",
        http_status=200,
        error_code=None,
        usage=response.usage,
        terminal=False,
    )
    return response
