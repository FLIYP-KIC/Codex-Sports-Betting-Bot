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


def test_priced_card_serializes_evaluated_recommendations_and_selection_policy() -> None:
    predictions = [
        GamePrediction(
            mlb_game_pk=game_pk,
            home_team=f"Home {game_pk}",
            away_team=f"Away {game_pk}",
            home_win_probability=0.7,
            expected_total_runs=8.5,
            moneyline_lean="HOME",
            total_lean="PASS",
            as_of="2026-06-04T23:05:00+00:00",
        )
        for game_pk in range(1, 5)
    ]
    card = build_recommendation_card(
        date(2026, 6, 4),
        predictions,
        as_of=datetime(2026, 6, 4, 18, tzinfo=timezone.utc),
        odds_events=[_moneyline_event(prediction) for prediction in predictions],
        bankroll=1000,
    ).as_dict()

    assert len(card["recommendations"]) == 3
    assert len(card["evaluated_recommendations"]) == 4
    assert card["selection_policy"]["selected_candidates"] == 3
    assert card["selection_policy"]["evaluated_candidates"] == 4
    assert card["odds_summary"]["skipped_by_exposure_cap"] == 1
    assert "evaluated_recommendations" not in card["odds_summary"]


def _moneyline_event(prediction: GamePrediction) -> dict:
    return {
        "id": f"odds-game-{prediction.mlb_game_pk}",
        "commence_time": prediction.as_of.replace("+00:00", "Z"),
        "home_team": prediction.home_team,
        "away_team": prediction.away_team,
        "bookmakers": [
            {
                "key": "draftkings",
                "title": "DraftKings",
                "last_update": "2026-06-04T17:00:00Z",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": "2026-06-04T17:00:00Z",
                        "outcomes": [
                            {"name": prediction.home_team, "price": 110},
                            {"name": prediction.away_team, "price": -120},
                        ],
                    }
                ],
            }
        ],
    }
