from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mlb_betting_bot.clients.mlb_stats import MLBStatsClient, normalize_schedule_games
from mlb_betting_bot.clients.open_meteo import OpenMeteoClient
from mlb_betting_bot.game_context import build_game_context_snapshot, summarize_game_context
from mlb_betting_bot.weather import (
    build_open_meteo_forecast_snapshots,
    summarize_weather_snapshots,
)


@dataclass(frozen=True)
class PregameRefreshResult:
    card_date: str
    games: int
    weather_inserted: int
    context_inserted: int
    weather_summary: dict[str, Any]
    context_summary: dict[str, Any]
    provider_errors: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def refresh_pregame_context(
    store,
    card_date: date,
    *,
    schedule_client: MLBStatsClient | None = None,
    weather_client: OpenMeteoClient | None = None,
    write: bool = True,
    fetch_live: bool = True,
    as_of: datetime | None = None,
) -> PregameRefreshResult:
    """Refresh point-in-time schedule, weather, lineups and bullpen context.

    Provider failures are isolated and returned as structured diagnostics. The
    caller can still score the slate; missing context will be handled by the
    existing recommendation guardrails.
    """
    timestamp = _ensure_aware(as_of or datetime.now(timezone.utc))
    client = schedule_client or MLBStatsClient()
    provider_errors: list[dict[str, Any]] = []

    schedule_payload = client.fetch_schedule(card_date, card_date)
    games = normalize_schedule_games(schedule_payload)
    if write:
        store.upsert_games(games)

    weather_records: list[dict[str, Any]] = []
    resolved_weather_client = weather_client or OpenMeteoClient()
    for game in games:
        try:
            weather_records.extend(
                build_open_meteo_forecast_snapshots(
                    [game],
                    forecast_date=card_date,
                    client=resolved_weather_client,
                )
            )
        except Exception as exc:  # provider boundary; preserve the rest of the slate
            provider_errors.append(
                _provider_error(
                    "open_meteo",
                    "forecast",
                    exc,
                    game_pk=int(game["mlb_game_pk"]),
                )
            )
    weather_inserted = store.insert_weather_snapshots(weather_records) if write else 0
    weather_summary = summarize_weather_snapshots(weather_records)
    weather_summary["missing_ballpark"] = max(0, len(games) - len(weather_records))

    transactions = None
    bullpen_by_team = _unknown_bullpen_by_team(games)
    live_by_game: dict[int, dict[str, Any] | None] = {}
    if fetch_live:
        try:
            transactions = client.fetch_transactions(card_date, card_date)
        except Exception as exc:
            provider_errors.append(_provider_error("mlb_stats_api", "transactions", exc))

        recent_games: list[dict[str, Any]] = []
        recent_schedule_ok = False
        try:
            recent_payload = client.fetch_schedule(card_date - timedelta(days=3), card_date - timedelta(days=1))
            recent_games = normalize_schedule_games(recent_payload)
            recent_schedule_ok = True
        except Exception as exc:
            provider_errors.append(_provider_error("mlb_stats_api", "recent_schedule", exc))
        recent_feeds: dict[int, dict[str, Any]] = {}
        for recent_game in recent_games:
            if not _is_completed(recent_game):
                continue
            game_pk = int(recent_game["mlb_game_pk"])
            feed = _safe_live_feed(client, game_pk, provider_errors, "recent_feed")
            if feed is not None:
                recent_feeds[game_pk] = feed
        for game in games:
            game_pk = int(game["mlb_game_pk"])
            live_by_game[game_pk] = _safe_live_feed(
                client,
                game_pk,
                provider_errors,
                "feed/live",
            )
        if recent_schedule_ok:
            same_day_completed = [game for game in games if _is_completed(game)]
            workload_games = [*recent_games, *same_day_completed]
            workload_feeds = {
                **recent_feeds,
                **{
                    int(game["mlb_game_pk"]): live_by_game[int(game["mlb_game_pk"])]
                    for game in same_day_completed
                    if live_by_game.get(int(game["mlb_game_pk"])) is not None
                },
            }
            bullpen_by_team = build_bullpen_availability(
                games,
                workload_games,
                workload_feeds,
                card_date=card_date,
            )
            failed_recent_pks = {
                int(row["game_pk"])
                for row in provider_errors
                if row["endpoint"] in {"recent_feed", "feed/live"}
                and row.get("game_pk") is not None
            }
            for recent_game in workload_games:
                if int(recent_game["mlb_game_pk"]) not in failed_recent_pks:
                    continue
                for key in ("home_team_id", "away_team_id"):
                    if recent_game.get(key):
                        bullpen_by_team[int(recent_game[key])] = _unknown_bullpen()

    weather_by_game = {
        int(row["mlb_game_pk"]): row
        for row in weather_records
        if row.get("mlb_game_pk") is not None
    }
    context_records: list[dict[str, Any]] = []
    for game in games:
        game_pk = int(game["mlb_game_pk"])
        live = live_by_game.get(game_pk)
        home_team_id = int(game["home_team_id"]) if game.get("home_team_id") else None
        away_team_id = int(game["away_team_id"]) if game.get("away_team_id") else None
        bullpen = {
            "home": bullpen_by_team.get(home_team_id, _unknown_bullpen()),
            "away": bullpen_by_team.get(away_team_id, _unknown_bullpen()),
        }
        weather_fresh = _weather_targets_game(
            weather_by_game.get(game_pk),
            game.get("start_time"),
        )
        weather_review_reason = _weather_review_reason(
            weather_by_game.get(game_pk),
            live,
        )
        context_records.append(
            build_game_context_snapshot(
                game,
                live_payload=live,
                transactions_payload=transactions,
                bullpen_context=bullpen,
                weather_fresh=weather_fresh,
                weather_review_reason=weather_review_reason,
                fetched_at=timestamp,
            )
        )
    context_inserted = store.insert_game_context_snapshots(context_records) if write else 0
    context_summary = summarize_game_context(context_records)

    if write and hasattr(store, "insert_source_health_run"):
        _write_health(
            store,
            source="open_meteo",
            category="weather",
            summary=weather_summary,
            errors=[row for row in provider_errors if row["provider"] == "open_meteo"],
        )
        _write_health(
            store,
            source="mlb_stats_api",
            category="game_context",
            summary=context_summary,
            errors=[row for row in provider_errors if row["provider"] == "mlb_stats_api"],
        )

    return PregameRefreshResult(
        card_date=card_date.isoformat(),
        games=len(games),
        weather_inserted=weather_inserted,
        context_inserted=context_inserted,
        weather_summary=weather_summary,
        context_summary=context_summary,
        provider_errors=provider_errors,
    )


def build_bullpen_availability(
    slate_games: list[dict[str, Any]],
    recent_games: list[dict[str, Any]],
    recent_feeds: dict[int, dict[str, Any]],
    *,
    card_date: date,
) -> dict[int, dict[str, Any]]:
    by_team = _empty_bullpen_by_team(slate_games)
    reliever_days: dict[int, dict[int, dict[int, int]]] = {}
    for game in recent_games:
        game_pk = int(game["mlb_game_pk"])
        feed = recent_feeds.get(game_pk)
        if not feed:
            continue
        game_day = date.fromisoformat(str(game["game_date"]))
        days_ago = (card_date - game_day).days
        if days_ago not in {0, 1, 2, 3}:
            continue
        teams = ((feed.get("liveData") or {}).get("boxscore") or {}).get("teams") or {}
        for side in ("home", "away"):
            team_id = game.get(f"{side}_team_id")
            if not team_id:
                continue
            team_id = int(team_id)
            for pitcher_id, pitches in _reliever_pitches(teams.get(side) or {}).items():
                reliever_days.setdefault(team_id, {}).setdefault(pitcher_id, {})[days_ago] = pitches

    for team_id, result in by_team.items():
        relievers = []
        for pitcher_id, daily in reliever_days.get(team_id, {}).items():
            pitches_1d = daily.get(0, 0) + daily.get(1, 0)
            pitches_2d = pitches_1d + daily.get(2, 0)
            pitches_3d = pitches_2d + daily.get(3, 0)
            relievers.append(
                {
                    "pitcher_id": pitcher_id,
                    "pitches_1d": pitches_1d,
                    "pitches_2d": pitches_2d,
                    "pitches_3d": pitches_3d,
                }
            )
        result["relievers"] = sorted(relievers, key=lambda row: (-row["pitches_2d"], row["pitcher_id"]))
        result["pitches_1d"] = sum(row["pitches_1d"] for row in relievers)
        result["pitches_2d"] = sum(row["pitches_2d"] for row in relievers)
        result["pitches_3d"] = sum(row["pitches_3d"] for row in relievers)
        if any(row["pitches_1d"] >= 40 or row["pitches_2d"] >= 75 for row in relievers):
            result["availability"] = "taxed"
        elif any(row["pitches_1d"] >= 25 or row["pitches_2d"] >= 55 for row in relievers):
            result["availability"] = "strained"
        else:
            result["availability"] = "normal"
    return by_team


def _reliever_pitches(team: dict[str, Any]) -> dict[int, int]:
    pitcher_ids = [int(value) for value in team.get("pitchers") or []]
    players = team.get("players") or {}
    result: dict[int, int] = {}
    for pitcher_id in pitcher_ids[1:]:
        player = players.get(f"ID{pitcher_id}") or players.get(str(pitcher_id)) or {}
        pitching = ((player.get("stats") or {}).get("pitching") or {})
        raw = pitching.get("numberOfPitches", pitching.get("pitchesThrown", 0))
        try:
            result[pitcher_id] = int(raw or 0)
        except (TypeError, ValueError):
            result[pitcher_id] = 0
    return result


def _empty_bullpen_by_team(games: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    team_ids = {
        int(game[key])
        for game in games
        for key in ("home_team_id", "away_team_id")
        if game.get(key)
    }
    return {team_id: _normal_bullpen() for team_id in team_ids}


def _unknown_bullpen_by_team(games: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {team_id: _unknown_bullpen() for team_id in _empty_bullpen_by_team(games)}


def _normal_bullpen() -> dict[str, Any]:
    return {
        "pitches_1d": 0,
        "pitches_2d": 0,
        "pitches_3d": 0,
        "availability": "normal",
        "relievers": [],
    }


def _unknown_bullpen() -> dict[str, Any]:
    return {
        "pitches_1d": None,
        "pitches_2d": None,
        "pitches_3d": None,
        "availability": "unknown",
        "relievers": [],
    }


def _safe_live_feed(
    client: MLBStatsClient,
    game_pk: int,
    errors: list[dict[str, Any]],
    endpoint: str,
) -> dict[str, Any] | None:
    try:
        return client.fetch_game_live(game_pk)
    except Exception as exc:
        errors.append(_provider_error("mlb_stats_api", endpoint, exc, game_pk=game_pk))
        return None


def _weather_targets_game(weather: dict[str, Any] | None, start_time: Any) -> bool:
    if not weather or not weather.get("forecast_hour_local") or not start_time:
        return False
    try:
        forecast_hour = _ensure_aware(
            datetime.fromisoformat(str(weather["forecast_hour_local"]).replace("Z", "+00:00"))
        )
        game_time = _ensure_aware(datetime.fromisoformat(str(start_time).replace("Z", "+00:00")))
    except (TypeError, ValueError):
        return False
    return abs((forecast_hour - game_time).total_seconds()) <= 90 * 60


def _weather_review_reason(
    weather: dict[str, Any] | None,
    live_payload: dict[str, Any] | None,
) -> str | None:
    if str((weather or {}).get("roof_type") or "") != "retractable":
        return None
    live_text = str(live_payload or {}).lower()
    if "roof open" in live_text or "roof closed" in live_text:
        return None
    return "retractable_roof_unknown"


def _is_completed(game: dict[str, Any]) -> bool:
    status = str(game.get("status") or "").lower()
    return game.get("home_score") is not None and game.get("away_score") is not None and (
        "final" in status or status in {"game over", "completed early"}
    )


def _provider_error(
    provider: str,
    endpoint: str,
    exc: Exception,
    *,
    game_pk: int | None = None,
) -> dict[str, Any]:
    return {
        "provider": provider,
        "endpoint": endpoint,
        "game_pk": game_pk,
        "error": f"{type(exc).__name__}: {exc}",
    }


def _write_health(
    store,
    *,
    source: str,
    category: str,
    summary: dict[str, Any],
    errors: list[dict[str, Any]],
) -> None:
    store.insert_source_health_run(
        source=source,
        category=category,
        status="partial" if errors else "success",
        metrics={**summary, "provider_errors": errors[:10]},
        error=errors[0]["error"] if errors else None,
    )


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
