from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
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


@dataclass(frozen=True)
class MeteredOddsResponse:
    response: OddsAPIResponse
    credit_request_id: str
    expected_credits: int

    @property
    def credit_cost(self) -> int:
        reported = self.response.usage.get("requests_last")
        return int(reported) if reported is not None else self.expected_credits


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
    return fetch_odds_with_quota(
        client=client,
        store=store,
        policy=policy,
        category=category,
        sport_key="baseball_mlb",
        markets=markets,
        regions=regions,
        bookmakers=bookmakers,
        requested_at=requested_at,
    ).response


def fetch_odds_with_quota(
    *,
    client: TheOddsAPIClient,
    store: OddsCreditStore,
    policy: OddsQuotaPolicy,
    category: str,
    sport_key: str,
    markets: tuple[str, ...],
    regions: str = "us",
    bookmakers: tuple[str, ...] | None = None,
    provider_event_id: str | None = None,
    requested_at: datetime | None = None,
) -> MeteredOddsResponse:
    """Reserve credits, call an injected sport/event transport, and reconcile usage."""

    _require_provider_path_segment("sport_key", sport_key)
    if provider_event_id:
        _require_provider_path_segment("provider_event_id", provider_event_id)
    timestamp = requested_at or datetime.now(timezone.utc)
    expected = expected_usage_credits(
        markets=markets,
        regions=regions,
        bookmakers=bookmakers,
    )
    if provider_event_id:
        endpoint = f"/v4/sports/{sport_key}/events/{provider_event_id}/odds"
    else:
        endpoint = f"/v4/sports/{sport_key}/odds"
    claim = store.claim_provider_credit_request(
        provider="the_odds_api",
        consumer_id=policy.consumer_id,
        category=category,
        endpoint=endpoint,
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
        if provider_event_id:
            response = client.fetch_event_odds_with_usage(
                sport_key=sport_key,
                event_id=provider_event_id,
                regions=regions,
                markets=markets,
                bookmakers=bookmakers,
            )
        else:
            response = client.fetch_sport_odds_with_usage(
                sport_key=sport_key,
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
    except Exception:
        # A transport/parser/schema failure may happen after the provider has
        # consumed credits. Close the reservation conservatively instead of
        # leaving a permanently planned request in the daily allowance.
        store.finish_provider_credit_request(
            request_id,
            status="error",
            http_status=None,
            error_code="CLIENT_RESPONSE_ERROR",
            usage={
                "requests_last": None,
                "requests_used": None,
                "requests_remaining": None,
            },
            terminal=False,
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
    return MeteredOddsResponse(
        response=response,
        credit_request_id=request_id,
        expected_credits=expected,
    )


def _require_provider_path_segment(name: str, value: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError(f"{name} contains unsupported characters")
