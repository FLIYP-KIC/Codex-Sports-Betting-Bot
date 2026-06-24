from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def build_game_context_snapshot(
    game: dict[str, Any],
    *,
    live_payload: dict[str, Any] | None = None,
    boxscore_payload: dict[str, Any] | None = None,
    linescore_payload: dict[str, Any] | None = None,
    transactions_payload: dict[str, Any] | None = None,
    fetched_at: datetime | None = None,
) -> dict[str, Any]:
    timestamp = _ensure_aware(fetched_at or datetime.now(timezone.utc))
    metadata = game.get("metadata") if isinstance(game.get("metadata"), dict) else {}
    home_pitcher = (
        game.get("probable_home_pitcher_id")
        or _nested(metadata, "teams", "home", "probablePitcher", "id")
        or _nested(live_payload or {}, "gameData", "probablePitchers", "home", "id")
    )
    away_pitcher = (
        game.get("probable_away_pitcher_id")
        or _nested(metadata, "teams", "away", "probablePitcher", "id")
        or _nested(live_payload or {}, "gameData", "probablePitchers", "away", "id")
    )
    boxscore_source = boxscore_payload or _nested(live_payload or {}, "liveData", "boxscore") or {}
    lineup_confirmed = _lineup_confirmed(boxscore_source)
    catcher = _catcher_context(boxscore_source)
    bullpen = _bullpen_context(boxscore_source, linescore_payload or live_payload or {})
    pitcher_confirmed = bool(home_pitcher and away_pitcher)
    transaction_count = _transaction_count(transactions_payload)
    injury_fresh = transactions_payload is not None or _has_recent_transactions(live_payload or metadata)
    bullpen_risk = bullpen["risk"]
    score = _context_confidence(
        pitcher_confirmed=pitcher_confirmed,
        lineup_confirmed=lineup_confirmed,
        injury_fresh=injury_fresh,
        bullpen_risk=bullpen_risk,
    )
    return {
        "game_date": game.get("game_date"),
        "mlb_game_pk": game.get("mlb_game_pk"),
        "source": "mlb_stats_api",
        "status": game.get("status"),
        "probable_home_pitcher_id": home_pitcher,
        "probable_away_pitcher_id": away_pitcher,
        "pitcher_confirmed": pitcher_confirmed,
        "lineup_confirmed": lineup_confirmed,
        "injury_fresh": injury_fresh,
        "bullpen_risk": bullpen_risk,
        "weather_fresh": None,
        "context_confidence": score,
        "home_catcher_id": catcher["home_id"],
        "away_catcher_id": catcher["away_id"],
        "home_catcher_name": catcher["home_name"],
        "away_catcher_name": catcher["away_name"],
        "home_pitchers_used": bullpen["home_pitchers_used"],
        "away_pitchers_used": bullpen["away_pitchers_used"],
        "home_bullpen_pitchers_used": bullpen["home_bullpen_pitchers_used"],
        "away_bullpen_pitchers_used": bullpen["away_bullpen_pitchers_used"],
        "home_bullpen_recent_pitches": bullpen["home_bullpen_recent_pitches"],
        "away_bullpen_recent_pitches": bullpen["away_bullpen_recent_pitches"],
        "transactions_count": transaction_count,
        "fetched_at": timestamp,
        "raw": {
            "game": game,
            "live": live_payload,
            "boxscore": boxscore_payload,
            "linescore": linescore_payload,
            "transactions": transactions_payload,
        },
    }


def summarize_game_context(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    if not total:
        return {
            "games": 0,
            "pitcher_confirmed": 0,
            "lineup_confirmed": 0,
            "injury_fresh": 0,
            "avg_context_confidence": 0.0,
        }
    return {
        "games": total,
        "pitcher_confirmed": sum(1 for row in records if row.get("pitcher_confirmed")),
        "lineup_confirmed": sum(1 for row in records if row.get("lineup_confirmed")),
        "injury_fresh": sum(1 for row in records if row.get("injury_fresh")),
        "lineup_missing": sum(1 for row in records if not row.get("lineup_confirmed")),
        "bullpen_review": sum(
            1 for row in records if str(row.get("bullpen_risk") or "") in {"review", "high"}
        ),
        "transactions_count": sum(int(row.get("transactions_count") or 0) for row in records),
        "avg_context_confidence": round(
            sum(float(row.get("context_confidence") or 0) for row in records) / total,
            4,
        ),
    }


def _lineup_confirmed(payload: dict[str, Any]) -> bool:
    teams = _nested(payload, "liveData", "boxscore", "teams") or payload.get("teams") or {}
    home_batters = _nested(teams, "home", "batters") or []
    away_batters = _nested(teams, "away", "batters") or []
    return len(home_batters) >= 9 and len(away_batters) >= 9


def _catcher_context(payload: dict[str, Any]) -> dict[str, Any]:
    teams = _nested(payload, "liveData", "boxscore", "teams") or payload.get("teams") or {}
    home = _team_catcher(_nested(teams, "home") or {})
    away = _team_catcher(_nested(teams, "away") or {})
    return {
        "home_id": home.get("id"),
        "away_id": away.get("id"),
        "home_name": home.get("name"),
        "away_name": away.get("name"),
    }


def _team_catcher(team: dict[str, Any]) -> dict[str, Any]:
    players = team.get("players") or {}
    batter_ids = [str(value) for value in team.get("batters") or []]
    ordered_players = []
    for player_id in batter_ids:
        player = players.get(f"ID{player_id}") or players.get(player_id)
        if player:
            ordered_players.append(player)
    ordered_players.extend(player for player in players.values() if player not in ordered_players)
    for player in ordered_players:
        position = player.get("position") or {}
        if position.get("abbreviation") == "C" or str(position.get("code") or "") == "2":
            person = player.get("person") or {}
            return {"id": person.get("id"), "name": person.get("fullName")}
    return {"id": None, "name": None}


def _bullpen_context(boxscore_payload: dict[str, Any], fallback_payload: dict[str, Any]) -> dict[str, Any]:
    teams = (
        _nested(boxscore_payload, "liveData", "boxscore", "teams")
        or boxscore_payload.get("teams")
        or _nested(fallback_payload, "liveData", "boxscore", "teams")
        or {}
    )
    home = _team_pitcher_context(_nested(teams, "home") or {})
    away = _team_pitcher_context(_nested(teams, "away") or {})
    max_recent_pitches = max(
        home["bullpen_recent_pitches"] or 0,
        away["bullpen_recent_pitches"] or 0,
    )
    if max_recent_pitches >= 70:
        risk = "high"
    elif max_recent_pitches >= 35:
        risk = "review"
    elif home["pitchers_used"] or away["pitchers_used"]:
        risk = "normal"
    else:
        risk = _bullpen_risk(fallback_payload)
    return {
        "risk": risk,
        "home_pitchers_used": home["pitchers_used"],
        "away_pitchers_used": away["pitchers_used"],
        "home_bullpen_pitchers_used": home["bullpen_pitchers_used"],
        "away_bullpen_pitchers_used": away["bullpen_pitchers_used"],
        "home_bullpen_recent_pitches": home["bullpen_recent_pitches"],
        "away_bullpen_recent_pitches": away["bullpen_recent_pitches"],
    }


def _team_pitcher_context(team: dict[str, Any]) -> dict[str, int | None]:
    pitcher_ids = [str(value) for value in team.get("pitchers") or []]
    players = team.get("players") or {}
    bullpen_ids = pitcher_ids[1:] if len(pitcher_ids) > 1 else []
    recent_pitches = 0
    for pitcher_id in bullpen_ids:
        player = players.get(f"ID{pitcher_id}") or players.get(pitcher_id) or {}
        recent_pitches += _pitch_count(player)
    return {
        "pitchers_used": len(pitcher_ids) or None,
        "bullpen_pitchers_used": len(bullpen_ids) or None,
        "bullpen_recent_pitches": recent_pitches or None,
    }


def _pitch_count(player: dict[str, Any]) -> int:
    pitching = _nested(player, "stats", "pitching") or {}
    for key in ("numberOfPitches", "pitchesThrown"):
        value = pitching.get(key)
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return 0


def _transaction_count(payload: dict[str, Any] | None) -> int:
    if not payload:
        return 0
    transactions = payload.get("transactions")
    if isinstance(transactions, list):
        return len(transactions)
    if isinstance(payload.get("people"), list):
        return len(payload["people"])
    return 0


def _has_recent_transactions(payload: dict[str, Any]) -> bool:
    text = str(payload).lower()
    return "transaction" in text or "injur" in text or "injured list" in text


def _bullpen_risk(payload: dict[str, Any]) -> str:
    text = str(payload).lower()
    if "bullpen" in text or "reliever" in text:
        return "review"
    return "unknown"


def _context_confidence(
    *,
    pitcher_confirmed: bool,
    lineup_confirmed: bool,
    injury_fresh: bool,
    bullpen_risk: str,
) -> float:
    score = 0.25
    if pitcher_confirmed:
        score += 0.35
    if lineup_confirmed:
        score += 0.25
    if injury_fresh:
        score += 0.1
    if bullpen_risk == "unknown":
        score -= 0.05
    return round(max(0.0, min(1.0, score)), 4)


def _nested(value: dict[str, Any], *keys: str) -> Any:
    current: Any = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
