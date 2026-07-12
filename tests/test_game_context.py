from __future__ import annotations

from mlb_betting_bot.game_context import build_game_context_snapshot, summarize_game_context


def test_build_game_context_snapshot_scores_confirmed_pitchers_and_lineups() -> None:
    game = {
        "game_date": "2026-06-09",
        "mlb_game_pk": 1,
        "status": "Preview",
        "probable_home_pitcher_id": 10,
        "probable_away_pitcher_id": 20,
    }
    boxscore = {
        "teams": {
            "home": {"batters": list(range(9)), "pitchers": [10]},
            "away": {"batters": list(range(9)), "pitchers": [20]},
        }
    }

    snapshot = build_game_context_snapshot(
        game,
        boxscore_payload=boxscore,
        transactions_payload={"transactions": []},
        bullpen_context={
            "home": {"availability": "normal"},
            "away": {"availability": "normal"},
        },
        weather_fresh=True,
    )

    assert snapshot["pitcher_confirmed"] is True
    assert snapshot["probable_pitchers_available"] is True
    assert snapshot["lineup_confirmed"] is True
    assert snapshot["context_confidence"] == 1.0


def test_build_game_context_snapshot_extracts_catcher_bullpen_and_transactions() -> None:
    game = {
        "game_date": "2026-06-09",
        "mlb_game_pk": 1,
        "status": "In Progress",
        "probable_home_pitcher_id": 10,
        "probable_away_pitcher_id": 20,
    }
    boxscore = {
        "teams": {
            "home": {
                "batters": [101],
                "pitchers": [10, 11, 12],
                "players": {
                    "ID101": {
                        "person": {"id": 101, "fullName": "Home Catcher"},
                        "position": {"abbreviation": "C"},
                    },
                    "ID11": {"stats": {"pitching": {"numberOfPitches": "24"}}},
                    "ID12": {"stats": {"pitching": {"numberOfPitches": "18"}}},
                },
            },
            "away": {
                "batters": [201],
                "pitchers": [20, 21],
                "players": {
                    "ID201": {
                        "person": {"id": 201, "fullName": "Away Catcher"},
                        "position": {"code": "2"},
                    },
                    "ID21": {"stats": {"pitching": {"numberOfPitches": 15}}},
                },
            },
        }
    }

    snapshot = build_game_context_snapshot(
        game,
        boxscore_payload=boxscore,
        transactions_payload={"transactions": [{"id": 1}, {"id": 2}]},
        bullpen_context={
            "home": {"availability": "strained"},
            "away": {"availability": "normal"},
        },
    )

    assert snapshot["home_catcher_name"] == "Home Catcher"
    assert snapshot["away_catcher_id"] == 201
    assert snapshot["home_bullpen_pitchers_used"] == 2
    assert snapshot["home_bullpen_recent_pitches"] == 42
    assert snapshot["transactions_count"] == 2
    assert snapshot["injury_fresh"] is True
    assert snapshot["bullpen_risk"] == "review"


def test_build_game_context_snapshot_keeps_probable_distinct_from_confirmed() -> None:
    snapshot = build_game_context_snapshot(
        {
            "game_date": "2026-06-09",
            "mlb_game_pk": 1,
            "probable_home_pitcher_id": 10,
            "probable_away_pitcher_id": 20,
        }
    )

    assert snapshot["probable_pitchers_available"] is True
    assert snapshot["pitcher_confirmed"] is False
    assert snapshot["lineup_confirmed"] is False


def test_summarize_game_context_counts_flags() -> None:
    summary = summarize_game_context(
        [
            {"pitcher_confirmed": True, "lineup_confirmed": False, "injury_fresh": True, "context_confidence": 0.7},
            {"pitcher_confirmed": False, "lineup_confirmed": False, "injury_fresh": False, "context_confidence": 0.2},
        ]
    )

    assert summary["games"] == 2
    assert summary["pitcher_confirmed"] == 1
    assert summary["injury_fresh"] == 1
    assert summary["avg_context_confidence"] == 0.45
