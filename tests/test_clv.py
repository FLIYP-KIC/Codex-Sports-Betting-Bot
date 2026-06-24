from __future__ import annotations

from mlb_betting_bot.clv import (
    build_closing_update,
    closing_snapshot_for_bet,
    clv_implied_delta_pct,
    clv_status_from_trend,
    directional_line_clv,
)


def test_clv_math_and_status() -> None:
    assert clv_implied_delta_pct(110, -105) == 3.6005
    assert directional_line_clv(
        market="total",
        selection="Under 8.5",
        entry_line=8.5,
        closing_line=8,
    ) == 0.5
    assert clv_status_from_trend({"samples": 4, "avg_clv_implied_delta_pct": 1.2}) == "no_data"
    assert clv_status_from_trend({"samples": 5, "avg_clv_implied_delta_pct": 0.01}) == "positive"
    assert clv_status_from_trend({"samples": 5, "avg_clv_implied_delta_pct": -0.01}) == "negative"


def test_closing_snapshot_matches_same_game_market_side_and_line() -> None:
    bet = {
        "id": "paper-1",
        "home_team": "New York Yankees",
        "away_team": "Boston Red Sox",
        "market": "total",
        "selection": "Under 8.5",
        "odds": -105,
        "line": 8.5,
    }
    snapshots = [
        {
            "home_team": "Los Angeles Dodgers",
            "away_team": "San Francisco Giants",
            "market": "totals",
            "selection": "Under",
            "line": 8.5,
            "odds": -110,
            "book": "Wrong Game",
            "fetched_at": "2026-06-09T20:00:00+00:00",
        },
        {
            "home_team": "New York Yankees",
            "away_team": "Boston Red Sox",
            "market": "totals",
            "selection": "Under",
            "line": 8.5,
            "odds": -115,
            "book": "Close Book",
            "fetched_at": "2026-06-09T20:00:00+00:00",
        },
    ]

    snapshot = closing_snapshot_for_bet(bet, snapshots)
    assert snapshot is not None
    assert snapshot["book"] == "Close Book"

    update = build_closing_update(bet, snapshot)
    assert update["closing_odds"] == -115
    assert update["closing_line"] == 8.5
    assert update["line_clv"] == 0
