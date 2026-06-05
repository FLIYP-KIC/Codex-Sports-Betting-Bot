from datetime import date, datetime, timezone

from mlb_betting_bot.cards import build_recommendation_card
from mlb_betting_bot.features import build_game_feature_rows
from mlb_betting_bot.modeling import BaselineMoneylineTotalsModel, GamePrediction


def test_feature_rows_do_not_leak_current_game_result_into_prior_state() -> None:
    games = [
        {
            "mlb_game_pk": 1,
            "start_time": "2026-04-01T17:00:00Z",
            "home_team_name": "Home A",
            "away_team_name": "Away B",
            "home_score": 10,
            "away_score": 2,
        },
        {
            "mlb_game_pk": 2,
            "start_time": "2026-04-02T17:00:00Z",
            "home_team_name": "Home A",
            "away_team_name": "Away B",
            "home_score": 1,
            "away_score": 5,
        },
    ]

    rows = build_game_feature_rows(games)

    assert rows[0].features["home_games_played"] == 0
    assert rows[0].features["away_games_played"] == 0
    assert rows[1].features["home_games_played"] == 1
    assert rows[1].features["home_run_diff_per_game"] == 8


def test_recommendation_card_passes_without_threshold_leans() -> None:
    game = {
        "mlb_game_pk": 1,
        "start_time": "2026-04-01T17:00:00Z",
        "home_team_name": "Home A",
        "away_team_name": "Away B",
        "home_score": None,
        "away_score": None,
    }
    rows = build_game_feature_rows([game])
    predictions = BaselineMoneylineTotalsModel().predict(rows)
    card = build_recommendation_card(
        date(2026, 4, 1),
        predictions,
        as_of=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )

    assert card.status == "PASS"
    assert card.recommendations == []


def test_model_lean_recommendations_include_matchup_names() -> None:
    card = build_recommendation_card(
        date(2026, 4, 1),
        [
            GamePrediction(
                mlb_game_pk=1,
                home_team="Home Club",
                away_team="Away Club",
                home_win_probability=0.61,
                expected_total_runs=9.8,
                moneyline_lean="HOME",
                total_lean="OVER",
                as_of="2026-04-01T17:00:00+00:00",
            )
        ],
        as_of=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )

    assert card.status == "MODEL_LEANS"
    assert card.recommendations[0]["selection"] == "Home Club ML"
    assert card.recommendations[0]["display_line"] == "Home Club ML"
    assert card.recommendations[0]["home_team"] == "Home Club"
    assert card.recommendations[0]["away_team"] == "Away Club"
    assert card.recommendations[1]["selection"] == "Over 9.5 runs"
    assert card.recommendations[1]["display_line"] == "Over 9.5 runs"
    assert card.recommendations[1]["home_team"] == "Home Club"
    assert card.recommendations[1]["away_team"] == "Away Club"
