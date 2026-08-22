from __future__ import annotations

from datetime import date, datetime, timezone

from mlb_betting_bot.pregame_context import (
    build_bullpen_availability,
    refresh_pregame_context,
)


def test_build_bullpen_availability_uses_prior_reliever_workload() -> None:
    slate = [_normalized_game(2, "2026-06-09", status="Preview")]
    recent = [_normalized_game(1, "2026-06-08", status="Final", scores=(5, 3))]
    feeds = {
        1: {
            "liveData": {
                "boxscore": {
                    "teams": {
                        "home": _boxscore_team([10, 11], {11: 40}),
                        "away": _boxscore_team([20, 21], {21: 18}),
                    }
                }
            }
        }
    }

    result = build_bullpen_availability(
        slate,
        recent,
        feeds,
        card_date=date(2026, 6, 9),
    )

    assert result[1]["pitches_1d"] == 40
    assert result[1]["availability"] == "taxed"
    assert result[2]["pitches_1d"] == 18
    assert result[2]["availability"] == "normal"


def test_build_bullpen_availability_counts_completed_doubleheader_game() -> None:
    slate = [_normalized_game(2, "2026-06-09", status="Preview")]
    first_game = [_normalized_game(1, "2026-06-09", status="Final", scores=(5, 3))]
    feeds = {
        1: {
            "liveData": {
                "boxscore": {
                    "teams": {
                        "home": _boxscore_team([10, 11], {11: 30}),
                        "away": _boxscore_team([20, 21], {21: 12}),
                    }
                }
            }
        }
    }

    result = build_bullpen_availability(
        slate,
        first_game,
        feeds,
        card_date=date(2026, 6, 9),
    )

    assert result[1]["pitches_1d"] == 30
    assert result[1]["availability"] == "strained"


def test_refresh_pregame_context_writes_weather_then_context() -> None:
    store = RecordingStore()
    result = refresh_pregame_context(
        store,
        date(2026, 6, 9),
        schedule_client=FakeMLBClient(),
        weather_client=FakeWeatherClient(),
        as_of=datetime(2026, 6, 9, 20, tzinfo=timezone.utc),
    )

    assert result.games == 1
    assert result.weather_inserted == 1
    assert result.context_inserted == 1
    assert store.calls[:3] == ["upsert_games", "insert_weather", "insert_context"]
    context = store.context[0]
    assert context["weather_fresh"] is True
    assert context["lineup_confirmed"] is True
    assert context["probable_pitchers_available"] is True
    assert context["home_bullpen_availability"] == "strained"
    assert context["context_confidence"] == 1.0


class RecordingStore:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.context: list[dict] = []

    def upsert_games(self, games):
        self.calls.append("upsert_games")
        return len(games)

    def insert_weather_snapshots(self, records):
        self.calls.append("insert_weather")
        return len(records)

    def insert_game_context_snapshots(self, records):
        self.calls.append("insert_context")
        self.context = records
        return len(records)

    def insert_source_health_run(self, **kwargs):
        return 1


class FakeMLBClient:
    def fetch_schedule(self, start_date, end_date):
        if start_date == date(2026, 6, 9):
            return _schedule_payload(2, "2026-06-09", "Preview")
        return _schedule_payload(1, "2026-06-08", "Final", scores=(5, 3))

    def fetch_transactions(self, start_date, end_date):
        return {"transactions": []}

    def fetch_game_live(self, game_pk):
        if game_pk == 1:
            home = _boxscore_team([10, 11], {11: 25})
            away = _boxscore_team([20, 21], {21: 10})
        else:
            home = _lineup_team(10, range(101, 110))
            away = _lineup_team(20, range(201, 210))
        return {"liveData": {"boxscore": {"teams": {"home": home, "away": away}}}}


class FakeWeatherClient:
    def forecast(self, latitude, longitude, forecast_date):
        return {
            "daily": {
                "temperature_2m_max": [85],
                "temperature_2m_min": [70],
                "precipitation_probability_max": [10],
            },
            "hourly": {
                "time": ["2026-06-09T23:00"],
                "temperature_2m": [80],
                "relative_humidity_2m": [50],
                "precipitation_probability": [10],
                "precipitation": [0],
                "wind_speed_10m": [7],
                "wind_direction_10m": [180],
                "wind_gusts_10m": [12],
                "surface_pressure": [1008],
            },
        }


def _normalized_game(game_pk, game_date, *, status, scores=None):
    home_score, away_score = scores or (None, None)
    return {
        "mlb_game_pk": game_pk,
        "game_date": game_date,
        "start_time": f"{game_date}T23:10:00Z",
        "venue_name": "Kauffman Stadium",
        "status": status,
        "home_team_id": 1,
        "away_team_id": 2,
        "home_team_name": "Home",
        "away_team_name": "Away",
        "home_score": home_score,
        "away_score": away_score,
        "probable_home_pitcher_id": 10,
        "probable_away_pitcher_id": 20,
        "metadata": {},
    }


def _schedule_payload(game_pk, game_date, status, scores=None):
    home_score, away_score = scores or (None, None)
    return {
        "dates": [
            {
                "date": game_date,
                "games": [
                    {
                        "gamePk": game_pk,
                        "officialDate": game_date,
                        "gameDate": f"{game_date}T23:10:00Z",
                        "venue": {"name": "Kauffman Stadium"},
                        "status": {"detailedState": status},
                        "teams": {
                            "home": {
                                "team": {"id": 1, "name": "Home"},
                                "probablePitcher": {"id": 10},
                                "score": home_score,
                            },
                            "away": {
                                "team": {"id": 2, "name": "Away"},
                                "probablePitcher": {"id": 20},
                                "score": away_score,
                            },
                        },
                    }
                ],
            }
        ]
    }


def _boxscore_team(pitchers, pitch_counts):
    return {
        "pitchers": pitchers,
        "players": {
            f"ID{pitcher_id}": {"stats": {"pitching": {"numberOfPitches": pitches}}}
            for pitcher_id, pitches in pitch_counts.items()
        },
    }


def _lineup_team(starter_id, batter_ids):
    batter_ids = list(batter_ids)
    return {
        "pitchers": [starter_id],
        "batters": batter_ids,
        "players": {
            f"ID{player_id}": {
                "person": {"id": player_id, "fullName": f"Player {player_id}"},
                "batSide": {"code": "R"},
            }
            for player_id in batter_ids
        },
    }
