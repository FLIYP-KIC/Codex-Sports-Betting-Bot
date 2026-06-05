from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


FEATURE_VERSION = "game-baseline-v1"


@dataclass(frozen=True)
class TeamState:
    games: int = 0
    wins: int = 0
    runs_for: int = 0
    runs_against: int = 0

    @property
    def win_pct(self) -> float:
        return self.wins / self.games if self.games else 0.5

    @property
    def runs_for_per_game(self) -> float:
        return self.runs_for / self.games if self.games else 4.5

    @property
    def runs_against_per_game(self) -> float:
        return self.runs_against / self.games if self.games else 4.5

    @property
    def run_diff_per_game(self) -> float:
        return (self.runs_for - self.runs_against) / self.games if self.games else 0.0


@dataclass(frozen=True)
class GameFeatureRow:
    mlb_game_pk: int
    as_of: datetime
    features: dict[str, float | int | str]
    outcome: dict[str, int | float] | None


def build_game_feature_rows(games: list[dict[str, Any]], as_of: datetime | None = None) -> list[GameFeatureRow]:
    """Build leakage-safe pregame features from completed and scheduled MLB games.

    The function updates team state only after each completed game, so every row
    uses information that would have been available before that game's first pitch.
    """
    rows: list[GameFeatureRow] = []
    states: dict[str, TeamState] = defaultdict(TeamState)
    cutoff = as_of or datetime.max.replace(tzinfo=timezone.utc)

    for game in sorted(games, key=_game_sort_key):
        start_time = _parse_datetime(game.get("start_time"))
        if start_time and start_time > cutoff:
            continue

        home_name = str(game["home_team_name"])
        away_name = str(game["away_team_name"])
        home_state = states[home_name]
        away_state = states[away_name]

        expected_home_runs = (
            home_state.runs_for_per_game + away_state.runs_against_per_game
        ) / 2
        expected_away_runs = (
            away_state.runs_for_per_game + home_state.runs_against_per_game
        ) / 2

        row_as_of = start_time or datetime.now(timezone.utc)
        rows.append(
            GameFeatureRow(
                mlb_game_pk=int(game["mlb_game_pk"]),
                as_of=row_as_of,
                features={
                    "feature_version": FEATURE_VERSION,
                    "home_team": home_name,
                    "away_team": away_name,
                    "home_games_played": home_state.games,
                    "away_games_played": away_state.games,
                    "home_prior_win_pct": round(home_state.win_pct, 4),
                    "away_prior_win_pct": round(away_state.win_pct, 4),
                    "home_run_diff_per_game": round(home_state.run_diff_per_game, 4),
                    "away_run_diff_per_game": round(away_state.run_diff_per_game, 4),
                    "expected_home_runs": round(expected_home_runs, 4),
                    "expected_away_runs": round(expected_away_runs, 4),
                    "expected_total_runs": round(expected_home_runs + expected_away_runs, 4),
                    "home_field": 1,
                },
                outcome=_game_outcome(game),
            )
        )

        if _is_completed(game):
            home_score = int(game["home_score"])
            away_score = int(game["away_score"])
            states[home_name] = _updated_state(home_state, home_score, away_score)
            states[away_name] = _updated_state(away_state, away_score, home_score)

    return rows


def _game_sort_key(game: dict[str, Any]) -> tuple[str, int]:
    return (str(game.get("start_time") or game.get("game_date") or ""), int(game["mlb_game_pk"]))


def _updated_state(state: TeamState, runs_for: int, runs_against: int) -> TeamState:
    return TeamState(
        games=state.games + 1,
        wins=state.wins + int(runs_for > runs_against),
        runs_for=state.runs_for + runs_for,
        runs_against=state.runs_against + runs_against,
    )


def _is_completed(game: dict[str, Any]) -> bool:
    return game.get("home_score") is not None and game.get("away_score") is not None


def _game_outcome(game: dict[str, Any]) -> dict[str, int | float] | None:
    if not _is_completed(game):
        return None
    home_score = int(game["home_score"])
    away_score = int(game["away_score"])
    return {
        "home_win": int(home_score > away_score),
        "home_score": home_score,
        "away_score": away_score,
        "total_runs": home_score + away_score,
    }


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

