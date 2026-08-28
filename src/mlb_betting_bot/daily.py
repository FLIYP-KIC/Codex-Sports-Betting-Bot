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
from mlb_betting_bot.odds_quota import fetch_mlb_odds_with_quota, quota_policy_from_settings
from mlb_betting_bot.paper import attach_paper_tracking
from mlb_betting_bot.polymarket import attach_polymarket_references_to_card, ingest_polymarket_mlb
from mlb_betting_bot.runline_model import RUNLINE_TARGET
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
        resolved_client = odds_client or TheOddsAPIClient(str(settings.the_odds_api_key))
        if hasattr(store, "claim_provider_credit_request"):
            response = fetch_mlb_odds_with_quota(
                client=resolved_client,
                store=store,
                policy=quota_policy_from_settings(settings),
                category="preview",
                markets=("h2h", "spreads", "totals"),
                requested_at=timestamp,
            )
        else:
            response = resolved_client.fetch_mlb_odds_with_usage(
                markets=("h2h", "spreads", "totals"),
            )
        odds_events = response.events
        odds_usage = response.usage

    model_run_id, model_artifact = resolve_trained_model(store, enabled=use_trained_model)
    runline_model_run_id, runline_model_artifact = resolve_runline_model(
        store,
        enabled=use_trained_model,
    )
    weather_by_game = (
        store.fetch_latest_weather(card_date, as_of=timestamp)
        if hasattr(store, "fetch_latest_weather")
        else {}
    )
    card = score_daily_card_with_odds(
        [*context_games, *eligible_games],
        card_date,
        odds_events=odds_events,
        bankroll=settings.bankroll,
        model_artifact=model_artifact,
        runline_model_artifact=runline_model_artifact,
        weather_by_game=weather_by_game,
        as_of=timestamp,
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
        "runline_model": runline_model_echo(runline_model_run_id, runline_model_artifact),
        "polymarket": {
            "enabled": bool(use_polymarket and settings.polymarket_enabled),
            "coverage": polymarket_result.get("coverage") if polymarket_result else None,
            "provider_errors": polymarket_result.get("provider_errors") if polymarket_result else [],
        },
    }


def build_daily_preview_comparison(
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
    preview = build_daily_preview(
        settings=settings,
        store=store,
        card_date=card_date,
        use_odds=use_odds,
        use_trained_model=use_trained_model,
        use_polymarket=use_polymarket,
        schedule_client=schedule_client,
        odds_client=odds_client,
        polymarket_client=polymarket_client,
        as_of=as_of,
    )
    stored_row = _latest_stored_card_for_date(store, card_date)
    stored_card = stored_row.get("card") if stored_row else None
    preview_card = preview["card"]
    stored_count = len(stored_card.get("recommendations") or []) if stored_card else 0
    preview_count = len(preview_card.get("recommendations") or [])

    return {
        "mode": "preview_compare",
        "writes": False,
        "card_date": card_date.isoformat(),
        "stored_card": _card_snapshot(stored_row),
        "preview_card": _card_snapshot({"card": preview_card, "as_of": preview_card.get("as_of")}),
        "deltas": {
            "recommendation_count": {
                "stored": stored_count,
                "preview": preview_count,
                "delta": preview_count - stored_count,
            },
            "status_changed": (stored_card or {}).get("status") != preview_card.get("status"),
            "summary_changed": (stored_card or {}).get("summary") != preview_card.get("summary"),
            "recommendations": _diff_recommendations(
                stored_card.get("recommendations") if stored_card else [],
                preview_card.get("recommendations") or [],
            ),
        },
        "odds": preview.get("odds"),
        "model": {
            "stored": (stored_card or {}).get("model"),
            "preview": preview.get("model"),
        },
        "runline_model": {
            "stored": (stored_card or {}).get("runline_model"),
            "preview": preview.get("runline_model"),
        },
        "polymarket": preview.get("polymarket"),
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


def resolve_runline_model(store, *, enabled: bool) -> tuple[str | None, Path | None]:
    if not enabled:
        return None, None
    model_run = store.latest_model_run(RUNLINE_TARGET)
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


def runline_model_echo(
    model_run_id: str | None,
    model_artifact: Path | None,
) -> dict[str, str | None]:
    return {
        "mode": "shadow_watchlist" if model_artifact else "unavailable",
        "target": RUNLINE_TARGET,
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


def _latest_stored_card_for_date(store, card_date: date) -> dict[str, Any] | None:
    if not hasattr(store, "fetch_recommendation_cards"):
        return None
    rows = store.fetch_recommendation_cards(card_date, card_date)
    if not rows:
        return None
    return sorted(rows, key=lambda row: str(row.get("as_of") or row.get("created_at") or ""))[-1]


def _card_snapshot(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    card = row.get("card") or {}
    return {
        "id": row.get("id"),
        "as_of": row.get("as_of") or card.get("as_of"),
        "status": card.get("status"),
        "summary": card.get("summary"),
        "recommendations": len(card.get("recommendations") or []),
        "tightening": card.get("tightening"),
    }


def _diff_recommendations(
    stored_recommendations: list[dict[str, Any]],
    preview_recommendations: list[dict[str, Any]],
) -> dict[str, Any]:
    stored_by_key = {_recommendation_key(rec): rec for rec in stored_recommendations}
    preview_by_key = {_recommendation_key(rec): rec for rec in preview_recommendations}
    added_keys = sorted(set(preview_by_key) - set(stored_by_key))
    removed_keys = sorted(set(stored_by_key) - set(preview_by_key))
    common_keys = sorted(set(stored_by_key) & set(preview_by_key))
    changed = [
        change
        for key in common_keys
        if (change := _recommendation_change(key, stored_by_key[key], preview_by_key[key]))
    ]
    return {
        "added": [_recommendation_snapshot(preview_by_key[key]) for key in added_keys],
        "removed": [_recommendation_snapshot(stored_by_key[key]) for key in removed_keys],
        "changed": changed,
    }


def _recommendation_change(
    key: str,
    stored: dict[str, Any],
    preview: dict[str, Any],
) -> dict[str, Any] | None:
    fields = {
        "book": (stored.get("book"), preview.get("book")),
        "odds": (stored.get("odds"), preview.get("odds")),
        "ev_pct": (_optional_float(stored.get("ev_pct")), _optional_float(preview.get("ev_pct"))),
        "display_ev_pct": (
            _optional_float(stored.get("display_ev_pct")),
            _optional_float(preview.get("display_ev_pct")),
        ),
        "selection_status": (stored.get("selection_status"), preview.get("selection_status")),
        "adjusted_selection_status": (
            stored.get("adjusted_selection_status"),
            preview.get("adjusted_selection_status"),
        ),
        "review_flags": (
            sorted(str(flag) for flag in stored.get("review_flags") or []),
            sorted(str(flag) for flag in preview.get("review_flags") or []),
        ),
    }
    changed_fields = {
        field: {"stored": before, "preview": after, "delta": _numeric_delta(before, after)}
        for field, (before, after) in fields.items()
        if before != after
    }
    if not changed_fields:
        return None
    return {
        "key": key,
        "selection": preview.get("display_line") or preview.get("selection"),
        "game": f"{preview.get('away_team')} @ {preview.get('home_team')}",
        "changes": changed_fields,
    }


def _recommendation_snapshot(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": _recommendation_key(rec),
        "game": f"{rec.get('away_team')} @ {rec.get('home_team')}",
        "market": rec.get("market"),
        "selection": rec.get("display_line") or rec.get("selection"),
        "book": rec.get("book"),
        "odds": rec.get("odds"),
        "ev_pct": rec.get("ev_pct"),
        "display_ev_pct": rec.get("display_ev_pct"),
        "adjusted_selection_status": rec.get("adjusted_selection_status")
        or rec.get("selection_status"),
        "review_flags": sorted(str(flag) for flag in rec.get("review_flags") or []),
    }


def _recommendation_key(rec: dict[str, Any]) -> str:
    return "|".join(
        [
            str(rec.get("mlb_game_pk") or ""),
            str(rec.get("market") or ""),
            str(rec.get("selection") or rec.get("display_line") or ""),
            str(rec.get("line") or ""),
        ]
    )


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _numeric_delta(before: Any, after: Any) -> float | None:
    if not isinstance(before, int | float) or not isinstance(after, int | float):
        return None
    return round(float(after) - float(before), 2)
