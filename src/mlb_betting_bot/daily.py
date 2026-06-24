from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from mlb_betting_bot.calibration import (
    apply_paper_gate_to_card,
    default_ev_policy,
    ev_policy_from_store_row,
)
from mlb_betting_bot.clients.mlb_stats import MLBStatsClient, normalize_schedule_games
from mlb_betting_bot.config import Settings
from mlb_betting_bot.mart_model import MART_TARGET
from mlb_betting_bot.odds import TheOddsAPIClient
from mlb_betting_bot.paper import attach_paper_tracking
from mlb_betting_bot.polymarket import attach_polymarket_references_to_card, ingest_polymarket_mlb
from mlb_betting_bot.scoring import score_daily_card_with_odds
from mlb_betting_bot.tightening import apply_tightening_to_card


def build_daily_preview(
    *,
    settings: Settings,
    store,
    card_date: date,
    use_odds: bool,
    use_trained_model: bool,
    use_polymarket: bool = True,
    schedule_client: MLBStatsClient | None = None,
    odds_client: Any | None = None,
    polymarket_client: Any | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    timestamp = _ensure_aware(as_of or datetime.now(timezone.utc))
    client = schedule_client or MLBStatsClient()
    schedule_payload = client.fetch_schedule(card_date, card_date)
    games = normalize_schedule_games(schedule_payload)
    eligible_games, exclusions = filter_pregame_games(games, as_of=timestamp)
    context_games = [
        game
        for game in store.fetch_games(None, card_date)
        if str(game.get("game_date")) < card_date.isoformat()
    ]

    odds_events: list[dict[str, Any]] | None = None
    odds_usage: dict[str, int | None] | None = None
    if use_odds and (odds_client or settings.the_odds_api_key):
        response = (odds_client or TheOddsAPIClient(str(settings.the_odds_api_key))).fetch_mlb_odds_with_usage(
            markets=("h2h", "totals"),
        )
        odds_events = response.events
        odds_usage = response.usage

    model_run_id, model_artifact = resolve_trained_model(store, enabled=use_trained_model)
    card = score_daily_card_with_odds(
        [*context_games, *eligible_games],
        card_date,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
    )
    polymarket_result = None
    if use_polymarket and settings.polymarket_enabled:
        polymarket_result = ingest_polymarket_mlb(
            settings=settings,
            store=store,
            card_date=card_date,
            write=False,
            client=polymarket_client,
            games=eligible_games,
        )
        card = attach_polymarket_references_to_card(card, polymarket_result)
    card = apply_paper_gate_to_card(card, policy=_active_ev_policy(store), as_of=timestamp)
    card = _apply_model_tightening(card, store, card_date, timestamp)
    card = attach_paper_tracking(card)
    return {
        "mode": "preview",
        "writes": False,
        "as_of": timestamp.isoformat(),
        "card": card,
        "schedule": {
            "games_found": len(games),
            "context_games": len(context_games),
            "eligible_games": len(eligible_games),
            "excluded_games": len(games) - len(eligible_games),
            "exclusions": exclusions,
        },
        "odds": {
            "events": len(odds_events) if odds_events is not None else 0,
            "usage": odds_usage,
        }
        if use_odds
        else None,
        "model": model_echo(model_run_id, model_artifact),
        "polymarket": {
            "enabled": bool(use_polymarket and settings.polymarket_enabled),
            "coverage": polymarket_result.get("coverage") if polymarket_result else None,
            "provider_errors": polymarket_result.get("provider_errors") if polymarket_result else [],
        },
    }


def filter_pregame_games(
    games: list[dict[str, Any]],
    *,
    as_of: datetime,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    timestamp = _ensure_aware(as_of)
    eligible: list[dict[str, Any]] = []
    exclusions = {
        "already_started": 0,
        "live": 0,
        "final": 0,
        "postponed_or_canceled": 0,
    }
    for game in games:
        status = str(game.get("status") or "").lower()
        start_time = _parse_datetime(game.get("start_time"))
        if "postponed" in status or "canceled" in status or "cancelled" in status:
            exclusions["postponed_or_canceled"] += 1
            continue
        if "final" in status or status in {"game over", "completed early"}:
            exclusions["final"] += 1
            continue
        if "progress" in status or status == "live":
            exclusions["live"] += 1
            continue
        if start_time and _ensure_aware(start_time) <= timestamp:
            exclusions["already_started"] += 1
            continue
        eligible.append(game)
    return eligible, exclusions


def resolve_trained_model(store, *, enabled: bool) -> tuple[str | None, Path | None]:
    if not enabled:
        return None, None
    model_run = store.latest_model_run(MART_TARGET)
    if not model_run or not model_run.get("artifact_uri"):
        return None, None

    artifact_uri = Path(str(model_run["artifact_uri"]))
    model_artifact = artifact_uri if artifact_uri.is_file() else artifact_uri / "model.joblib"
    if not model_artifact.exists():
        return None, None
    return str(model_run["id"]), model_artifact


def model_echo(model_run_id: str | None, model_artifact: Path | None) -> dict[str, str | None]:
    return {
        "mode": "trained_mart" if model_artifact else "baseline",
        "model_run_id": model_run_id,
        "artifact": str(model_artifact) if model_artifact else None,
    }


def _active_ev_policy(store):
    if not hasattr(store, "active_ev_policy_run"):
        return default_ev_policy()
    try:
        return ev_policy_from_store_row(store.active_ev_policy_run())
    except Exception:
        return default_ev_policy()


def _apply_model_tightening(
    card: dict[str, Any],
    store,
    card_date: date,
    timestamp: datetime,
) -> dict[str, Any]:
    context_by_game: dict[int, dict[str, Any]] = {}
    clv_trends: dict[str, dict[str, Any]] = {}
    try:
        if hasattr(store, "fetch_latest_game_context"):
            context_by_game = store.fetch_latest_game_context(card_date)
        if hasattr(store, "fetch_clv_trends"):
            clv_trends = store.fetch_clv_trends()
    except Exception:
        context_by_game = {}
        clv_trends = {}
    return apply_tightening_to_card(
        card,
        context_by_game=context_by_game,
        clv_trends=clv_trends,
        as_of=timestamp,
    )


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value
