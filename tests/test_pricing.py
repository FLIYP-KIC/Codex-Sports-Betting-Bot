from datetime import datetime, timezone

from mlb_betting_bot.modeling import GamePrediction
from mlb_betting_bot.pricing import (
    build_priced_recommendations,
    flatten_event_outcomes,
    match_odds_event,
    total_probability_scale,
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
    assert moneyline["stake"] == 15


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
        predictions=[_sample_prediction()],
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
