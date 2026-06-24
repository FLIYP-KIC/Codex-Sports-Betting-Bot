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
            "home": {"batters": list(range(9))},
            "away": {"batters": list(range(9))},
        }
    }

    snapshot = build_game_context_snapshot(game, boxscore_payload=boxscore)

    assert snapshot["pitcher_confirmed"] is True
    assert snapshot["lineup_confirmed"] is True
    assert snapshot["context_confidence"] >= 0.8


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
    )

    assert snapshot["home_catcher_name"] == "Home Catcher"
    assert snapshot["away_catcher_id"] == 201
    assert snapshot["home_bullpen_pitchers_used"] == 2
    assert snapshot["home_bullpen_recent_pitches"] == 42
    assert snapshot["transactions_count"] == 2
    assert snapshot["injury_fresh"] is True
    assert snapshot["bullpen_risk"] == "review"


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
