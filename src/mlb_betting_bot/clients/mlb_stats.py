from __future__ import annotations

import json
from datetime import date
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen


class MLBStatsClient:
    base_url = "https://statsapi.mlb.com/api/v1"

    def fetch_schedule(self, start_date: date, end_date: date) -> dict[str, Any]:
        params = {
            "sportId": "1",
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
            "hydrate": "probablePitcher,team,linescore,venue",
        }
        url = f"{self.base_url}/schedule?{urlencode(params)}"
        with urlopen(url, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def fetch_game_live(self, game_pk: int) -> dict[str, Any]:
        url = f"{self.base_url}/game/{int(game_pk)}/feed/live"
        with urlopen(url, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def fetch_game_boxscore(self, game_pk: int) -> dict[str, Any]:
        url = f"{self.base_url}/game/{int(game_pk)}/boxscore"
        with urlopen(url, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def fetch_game_linescore(self, game_pk: int) -> dict[str, Any]:
        url = f"{self.base_url}/game/{int(game_pk)}/linescore"
        with urlopen(url, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def fetch_transactions(
        self,
        start_date: date,
        end_date: date,
        *,
        sport_id: int = 1,
    ) -> dict[str, Any]:
        params = {
            "sportId": str(sport_id),
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
        }
        url = f"{self.base_url}/transactions?{urlencode(params)}"
        with urlopen(url, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))


def normalize_schedule_games(payload: dict[str, Any]) -> list[dict[str, Any]]:
    games: list[dict[str, Any]] = []
    for date_block in payload.get("dates", []):
        for game in date_block.get("games", []):
            teams = game.get("teams", {})
            home = teams.get("home", {})
            away = teams.get("away", {})
            home_team = home.get("team", {})
            away_team = away.get("team", {})
            home_pitcher = home.get("probablePitcher") or {}
            away_pitcher = away.get("probablePitcher") or {}
            games.append(
                {
                    "mlb_game_pk": game.get("gamePk"),
                    "game_date": game.get("officialDate") or date_block.get("date"),
                    "start_time": game.get("gameDate"),
                    "venue_name": (game.get("venue") or {}).get("name"),
                    "status": (game.get("status") or {}).get("detailedState", "Unknown"),
                    "home_team_id": home_team.get("id"),
                    "away_team_id": away_team.get("id"),
                    "home_team_name": home_team.get("name"),
                    "away_team_name": away_team.get("name"),
                    "home_score": home.get("score"),
                    "away_score": away.get("score"),
                    "probable_home_pitcher_id": home_pitcher.get("id"),
                    "probable_away_pitcher_id": away_pitcher.get("id"),
                    "metadata": game,
                }
            )
    return [game for game in games if game["mlb_game_pk"] is not None]
