from dataclasses import replace
from datetime import datetime, timezone

from mlb_betting_bot.ev import no_vig_probabilities
from mlb_betting_bot.modeling import GamePrediction, RunLineProjection
from mlb_betting_bot.pricing import (
    build_priced_recommendations,
    flatten_event_outcomes,
    match_odds_event,
    total_probability_scale,
    total_outcome_probabilities,
    total_over_probability,
)


def test_flatten_event_outcomes_extracts_h2h_and_totals() -> None:
    outcomes = flatten_event_outcomes(_sample_odds_event())

    assert len(outcomes) == 4
    assert {outcome.market for outcome in outcomes} == {"h2h", "totals"}
    assert outcomes[0].bookmaker_title == "DraftKings"


def test_match_odds_event_by_teams_and_commence_time() -> None:
    prediction = _sample_prediction()

    event = match_odds_event(prediction, [_sample_odds_event()])

    assert event is not None
    assert event["id"] == "odds-game-1"


def test_match_odds_event_resolves_doubleheader_by_unique_start_time() -> None:
    first = _sample_odds_event()
    first["id"] = "doubleheader-1"
    first["commence_time"] = "2026-06-04T17:05:00Z"
    second = _sample_odds_event()
    second["id"] = "doubleheader-2"
    second["commence_time"] = "2026-06-04T23:05:00Z"
    prediction = GamePrediction(
        **{
            **_sample_prediction().__dict__,
            "as_of": "2026-06-04T17:05:00+00:00",
        }
    )

    event = match_odds_event(prediction, [second, first])

    assert event is not None
    assert event["id"] == "doubleheader-1"


def test_match_odds_event_quarantines_ambiguous_doubleheader_times() -> None:
    first = _sample_odds_event()
    first["commence_time"] = "2026-06-04T22:30:00Z"
    second = _sample_odds_event()
    second["commence_time"] = "2026-06-04T23:30:00Z"

    assert match_odds_event(_sample_prediction(), [first, second]) is None


def test_build_priced_recommendations_selects_positive_ev_candidates() -> None:
    recs, summary = build_priced_recommendations(
        predictions=[_sample_prediction()],
        odds_events=[_sample_odds_event()],
        bankroll=1000,
    )

    assert summary["matched_events"] == 1
    assert recs
    moneyline = next(rec for rec in recs if rec["market"] == "moneyline")
    assert moneyline["selection"] == "New York Yankees"
    assert moneyline["display_line"] == "New York Yankees ML"
    assert moneyline["bet_line"] == "New York Yankees ML +110"
    assert moneyline["book"] == "DraftKings"
    assert moneyline["odds"] == 110
    assert moneyline["ev_pct"] > moneyline["threshold_pct"]
    assert moneyline["ev_score"] == moneyline["ev_pct"]
    assert moneyline["play_to_odds"] > moneyline["fair_line"]
    assert moneyline["buy_at"] == "DraftKings +110"
    assert 0 < moneyline["stake"] <= 20
    assert moneyline["probability_source"] == "market_anchored_hybrid"
    assert moneyline["raw_model_probability"] == 0.6
    assert moneyline["market_consensus_probability"] is not None


def test_build_priced_recommendations_keeps_evaluated_candidates_before_cap() -> None:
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

    recs, summary = build_priced_recommendations(
        predictions=predictions,
        odds_events=[_moneyline_event(prediction) for prediction in predictions],
        bankroll=1000,
    )

    assert len(recs) == 2
    assert summary["selected_candidates"] == 2
    assert summary["evaluated_candidates"] == 4
    assert summary["skipped_by_exposure_cap"] == 2
    assert len(summary["evaluated_recommendations"]) == 4
    assert summary["evaluated_recommendations"][-1]["card_selection_status"] == "not_selected"
    assert summary["evaluated_recommendations"][-1]["selection_cap_reason"] == "daily_exposure_cap"


def test_build_priced_recommendations_skips_started_games() -> None:
    recs, summary = build_priced_recommendations(
        predictions=[_sample_prediction()],
        odds_events=[_sample_odds_event()],
        bankroll=1000,
        as_of=datetime(2026, 6, 4, 23, 6, tzinfo=timezone.utc),
    )

    assert recs == []
    assert summary["skipped_started_events"] == 1


def test_build_priced_recommendations_filters_outlier_totals_and_dedupes_books() -> None:
    prediction = _sample_prediction()
    prediction = GamePrediction(
        mlb_game_pk=prediction.mlb_game_pk,
        home_team=prediction.home_team,
        away_team=prediction.away_team,
        home_win_probability=prediction.home_win_probability,
        expected_total_runs=11.0,
        moneyline_lean=prediction.moneyline_lean,
        total_lean=prediction.total_lean,
        as_of=prediction.as_of,
    )
    event = _sample_odds_event()
    event["bookmakers"].append(
        {
            "key": "fanduel",
            "title": "FanDuel",
            "last_update": "2026-06-04T17:00:00Z",
            "markets": [
                {
                    "key": "totals",
                    "last_update": "2026-06-04T17:00:00Z",
                    "outcomes": [
                        {"name": "Over", "price": -105, "point": 8.5},
                        {"name": "Under", "price": -115, "point": 8.5},
                        {"name": "Under", "price": 125, "point": 18.5},
                    ],
                }
            ],
        }
    )

    recs, _summary = build_priced_recommendations(
        predictions=[prediction],
        odds_events=[event],
        bankroll=1000,
    )

    totals = [rec for rec in recs if rec["market"] == "total"]
    assert [rec["display_line"] for rec in totals] == ["Over 8.5 runs"]
    assert totals[0]["book"] == "FanDuel"
    assert totals[0]["odds"] == -105


def test_build_priced_recommendations_dedupes_alternate_total_lines() -> None:
    prediction = _sample_prediction()
    prediction = GamePrediction(
        mlb_game_pk=prediction.mlb_game_pk,
        home_team=prediction.home_team,
        away_team=prediction.away_team,
        home_win_probability=prediction.home_win_probability,
        expected_total_runs=6.0,
        moneyline_lean=prediction.moneyline_lean,
        total_lean="UNDER",
        as_of=prediction.as_of,
    )
    event = _sample_odds_event()
    event["bookmakers"][0]["markets"][1]["outcomes"].extend(
        [
            {"name": "Over", "price": -110, "point": 9.0},
            {"name": "Under", "price": -110, "point": 9.0},
        ]
    )

    recs, summary = build_priced_recommendations(
        predictions=[prediction],
        odds_events=[event],
        bankroll=1000,
    )

    under_totals = [
        rec for rec in recs if rec["market"] == "total" and rec["selection"].startswith("Under")
    ]
    assert len(under_totals) == 1
    assert summary["dedupe"]["dropped_correlated_alternates"] >= 1


def test_total_over_probability_moves_with_expected_runs() -> None:
    low = total_over_probability(7.0, 8.5)
    high = total_over_probability(10.0, 8.5)

    assert low < 0.5
    assert high > 0.5
    assert total_probability_scale(12.5) > total_probability_scale(8.5)


def test_total_distribution_prices_integer_pushes_and_sums_to_one() -> None:
    over, under, push = total_outcome_probabilities(9.0, 9.0)

    assert push > 0
    assert round(over + under + push, 6) == 1.0

    half_over, half_under, half_push = total_outcome_probabilities(9.0, 8.5)
    assert half_push == 0
    assert round(half_over + half_under, 6) == 1.0


def test_runline_requires_standard_complementary_pair_and_uses_loo_consensus() -> None:
    prediction = _runline_prediction()
    event = _runline_event()

    recs, summary = build_priced_recommendations(
        predictions=[prediction],
        odds_events=[event],
        bankroll=1000,
    )

    assert [rec["market"] for rec in recs] == ["runline"]
    runline = recs[0]
    expected_fanduel_home, _ = no_vig_probabilities((145, -165))
    expected_draftkings_home, _ = no_vig_probabilities((150, -170))
    assert runline["display_line"] == "New York Yankees -1.5"
    assert runline["book"] == "DraftKings"
    assert runline["market_consensus_probability"] == round(expected_fanduel_home, 4)
    assert runline["selected_book_no_vig_probability"] == round(
        expected_draftkings_home, 4
    )
    assert runline["market_consensus_books"] == 1
    assert runline["market_consensus_method"] == "median_leave_one_book_out_no_vig"
    assert runline["base_model_probability"] == 0.45
    assert runline["calibrated_model_probability"] == 0.45
    assert runline["decision_probability"] == 0.45
    assert runline["model_probability"] == 0.45
    assert runline["shadow_mode"] is True
    assert runline["actionable"] is False
    assert runline["stake"] == 0
    assert runline["stake_units"] == 0
    assert summary["runline"]["valid_book_pairs"] == 2
    assert summary["runline"]["priced_candidates"] == 1
    assert summary["runline"]["actionable_candidates"] == 0


def test_runline_preserves_distinct_pre_and_post_calibration_probabilities() -> None:
    prediction = _runline_prediction()
    projection = prediction.runline_projection
    assert projection is not None
    prediction = replace(
        prediction,
        runline_projection=replace(
            projection,
            base_away_2_plus_probability=0.35,
            base_one_run_probability=0.25,
            base_home_2_plus_probability=0.40,
        ),
    )

    recs, _summary = build_priced_recommendations(
        predictions=[prediction],
        odds_events=[_runline_event()],
        bankroll=1000,
    )

    assert len(recs) == 1
    assert recs[0]["base_model_probability"] == 0.40
    assert recs[0]["calibrated_model_probability"] == 0.45
    assert recs[0]["decision_probability"] == 0.45
    assert recs[0]["runline_projection"]["base_home_2_plus_probability"] == 0.40


def test_runline_rejects_single_sided_mismatched_and_alternate_spreads() -> None:
    event = _runline_event()
    event["bookmakers"] = [
        {
            "key": "single",
            "title": "Single",
            "markets": [
                {
                    "key": "spreads",
                    "outcomes": [
                        {"name": "New York Yankees", "price": 150, "point": -1.5}
                    ],
                }
            ],
        },
        {
            "key": "mismatch",
            "title": "Mismatch",
            "markets": [
                {
                    "key": "spreads",
                    "outcomes": [
                        {"name": "New York Yankees", "price": 150, "point": -1.5},
                        {"name": "Boston Red Sox", "price": -170, "point": 2.5},
                    ],
                }
            ],
        },
    ]

    recs, summary = build_priced_recommendations(
        predictions=[_runline_prediction()],
        odds_events=[event],
        bankroll=1000,
    )

    assert recs == []
    assert summary["runline"]["valid_book_pairs"] == 0
    assert summary["runline"]["rejected_books"] == 2
    assert summary["runline"]["non_standard_outcomes"] == 1


def test_runline_consensus_never_mixes_opposite_signed_team_lines() -> None:
    event = _runline_event()
    event["bookmakers"][1]["markets"][0]["outcomes"] = [
        {"name": "New York Yankees", "price": -165, "point": 1.5},
        {"name": "Boston Red Sox", "price": 145, "point": -1.5},
    ]

    recs, summary = build_priced_recommendations(
        predictions=[_runline_prediction()],
        odds_events=[event],
        bankroll=1000,
    )

    assert [rec["display_line"] for rec in recs] == ["New York Yankees -1.5"]
    assert recs[0]["book"] == "DraftKings"
    assert recs[0]["market_consensus_probability"] is None
    assert recs[0]["market_consensus_books"] == 0
    assert summary["runline"]["valid_book_pairs"] == 2
    assert summary["runline"]["priced_candidates"] == 2


def test_moneyline_keeps_side_family_slot_while_runline_is_shadow_only() -> None:
    event = _runline_event()
    event["bookmakers"][0]["markets"].append(
        {
            "key": "h2h",
            "outcomes": [
                {"name": "New York Yankees", "price": 110},
                {"name": "Boston Red Sox", "price": -120},
            ],
        }
    )

    recs, summary = build_priced_recommendations(
        predictions=[_runline_prediction(home_win_probability=0.6)],
        odds_events=[event],
        bankroll=1000,
    )

    side_family = [rec for rec in recs if rec["market"] in {"moneyline", "runline"}]
    assert [rec["market"] for rec in side_family] == ["moneyline"]
    assert summary["dedupe"]["shadow_candidates_dropped"] == 1


def _sample_prediction() -> GamePrediction:
    return GamePrediction(
        mlb_game_pk=123,
        home_team="New York Yankees",
        away_team="Boston Red Sox",
        home_win_probability=0.6,
        expected_total_runs=10.0,
        moneyline_lean="HOME",
        total_lean="OVER",
        as_of="2026-06-04T23:05:00+00:00",
    )


def _runline_prediction(home_win_probability: float = 0.5) -> GamePrediction:
    return GamePrediction(
        mlb_game_pk=123,
        home_team="New York Yankees",
        away_team="Boston Red Sox",
        home_win_probability=home_win_probability,
        expected_total_runs=8.5,
        moneyline_lean="PASS",
        total_lean="PASS",
        as_of="2026-06-04T23:05:00+00:00",
        runline_projection=RunLineProjection(
            away_2_plus_probability=0.30,
            one_run_probability=0.25,
            home_2_plus_probability=0.45,
            component_weights={"logistic": 0.6, "hist_gradient_boosting": 0.4},
            calibration_method="identity",
            model_version="test",
            as_of="2026-06-04T23:05:00+00:00",
        ),
    )


def _sample_odds_event() -> dict:
    return {
        "id": "odds-game-1",
        "commence_time": "2026-06-04T23:05:00Z",
        "home_team": "New York Yankees",
        "away_team": "Boston Red Sox",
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
                            {"name": "New York Yankees", "price": 110},
                            {"name": "Boston Red Sox", "price": -120},
                        ],
                    },
                    {
                        "key": "totals",
                        "last_update": "2026-06-04T17:00:00Z",
                        "outcomes": [
                            {"name": "Over", "price": -110, "point": 8.5},
                            {"name": "Under", "price": -110, "point": 8.5},
                        ],
                    },
                ],
            }
        ],
    }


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


def _runline_event() -> dict:
    return {
        "id": "odds-game-1",
        "commence_time": "2026-06-04T23:05:00Z",
        "home_team": "New York Yankees",
        "away_team": "Boston Red Sox",
        "bookmakers": [
            {
                "key": "draftkings",
                "title": "DraftKings",
                "last_update": "2026-06-04T17:00:00Z",
                "markets": [
                    {
                        "key": "spreads",
                        "last_update": "2026-06-04T17:00:00Z",
                        "outcomes": [
                            {"name": "New York Yankees", "price": 150, "point": -1.5},
                            {"name": "Boston Red Sox", "price": -170, "point": 1.5},
                        ],
                    }
                ],
            },
            {
                "key": "fanduel",
                "title": "FanDuel",
                "last_update": "2026-06-04T17:01:00Z",
                "markets": [
                    {
                        "key": "spreads",
                        "last_update": "2026-06-04T17:01:00Z",
                        "outcomes": [
                            {"name": "New York Yankees", "price": 145, "point": -1.5},
                            {"name": "Boston Red Sox", "price": -165, "point": 1.5},
                        ],
                    }
                ],
            },
        ],
    }
