from mlb_betting_bot.slate_performance import (
    build_slate_performance_report,
    disagreement_bucket,
    evaluate_slate_candidates,
    ev_bucket,
)


def test_settles_evaluated_moneyline_total_push_and_open_candidates() -> None:
    results = evaluate_slate_candidates(_card_rows(), _games())

    by_game = {result.mlb_game_pk: result for result in results}
    assert by_game[1].result == "win"
    assert by_game[1].profit_units == 1.2
    assert by_game[1].selected_state == "selected"
    assert by_game[2].result == "push"
    assert by_game[2].profit_units == 0.0
    assert by_game[2].selected_state == "cap_skipped"
    assert by_game[3].result == "open"
    assert by_game[3].profit_units == 0.0


def test_slate_performance_summary_and_segments_include_cap_skipped_roi() -> None:
    report = build_slate_performance_report(_card_rows(), _games())

    assert report["summary"]["total_evaluated"] == 3
    assert report["summary"]["settled"] == 2
    assert report["summary"]["open"] == 1
    assert report["summary"]["selected"] == 1
    assert report["summary"]["cap_skipped"] == 1
    assert report["summary"]["net_units"] == 1.2
    assert report["summary"]["roi_pct"] == 60.0

    by_state = {row["segment"]: row for row in report["segments"]["selected_state"]}
    assert by_state["selected"]["net_units"] == 1.2
    assert by_state["selected"]["roi_pct"] == 120.0
    assert by_state["cap_skipped"]["pushes"] == 1
    assert by_state["cap_skipped"]["roi_pct"] == 0.0

    by_flag = {row["segment"]: row for row in report["segments"]["review_flag"]}
    assert by_flag["high_raw_ev_review"]["candidates"] == 1
    assert by_flag["none"]["candidates"] == 2


def test_slate_performance_buckets_are_stable() -> None:
    assert ev_bucket(None) == "unknown"
    assert ev_bucket(4.99) == "<5"
    assert ev_bucket(5) == "5-10"
    assert ev_bucket(19.99) == "10-20"
    assert ev_bucket(44) == "40+"
    assert disagreement_bucket(None) == "unknown"
    assert disagreement_bucket(4.99) == "<5"
    assert disagreement_bucket(10) == "10-15"
    assert disagreement_bucket(15) == "15+"


def _card_rows() -> list[dict]:
    selected = {
        "card_date": "2026-06-04",
        "mlb_game_pk": 1,
        "away_team": "Away 1",
        "home_team": "Home 1",
        "market": "moneyline",
        "selection": "Home 1",
        "display_line": "Home 1 ML",
        "book": "TestBook",
        "odds": 120,
        "line": None,
        "ev_pct": 14.0,
        "market_disagreement_pp": 3.5,
        "selection_status": "tracked",
        "adjusted_selection_status": "tracked",
        "review_flags": [],
    }
    cap_skipped = {
        "card_date": "2026-06-04",
        "mlb_game_pk": 2,
        "away_team": "Away 2",
        "home_team": "Home 2",
        "market": "total",
        "selection": "Over 8.0",
        "display_line": "Over 8.0",
        "book": "TestBook",
        "odds": -110,
        "line": 8.0,
        "ev_pct": 44.0,
        "market_disagreement_pp": 15.0,
        "selection_status": "tracked",
        "adjusted_selection_status": "watchlist",
        "selection_cap_reason": "daily_exposure_cap",
        "review_flags": ["high_raw_ev_review"],
    }
    open_candidate = {
        "card_date": "2026-06-04",
        "mlb_game_pk": 3,
        "away_team": "Away 3",
        "home_team": "Home 3",
        "market": "moneyline",
        "selection": "Away 3",
        "display_line": "Away 3 ML",
        "book": "TestBook",
        "odds": -105,
        "line": None,
        "ev_pct": 8.0,
        "market_disagreement_pp": 9.0,
        "selection_status": "watchlist",
        "adjusted_selection_status": "watchlist",
        "review_flags": [],
    }
    return [
        {
            "card_date": "2026-06-04",
            "card": {
                "recommendations": [selected],
                "evaluated_recommendations": [selected, cap_skipped, open_candidate],
            },
        }
    ]


def _games() -> list[dict]:
    return [
        {
            "mlb_game_pk": 1,
            "status": "Final",
            "home_team_name": "Home 1",
            "away_team_name": "Away 1",
            "home_score": 5,
            "away_score": 3,
        },
        {
            "mlb_game_pk": 2,
            "status": "Final",
            "home_team_name": "Home 2",
            "away_team_name": "Away 2",
            "home_score": 4,
            "away_score": 4,
        },
        {
            "mlb_game_pk": 3,
            "status": "Scheduled",
            "home_team_name": "Home 3",
            "away_team_name": "Away 3",
            "home_score": None,
            "away_score": None,
        },
    ]
