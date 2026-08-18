from __future__ import annotations

from mlb_betting_bot.clv import (
    build_closing_update,
    closing_snapshot_for_bet,
    clv_implied_delta_pct,
    clv_status_from_trend,
    directional_line_clv,
)
from mlb_betting_bot.ev import no_vig_probabilities


def test_clv_math_and_status() -> None:
    assert clv_implied_delta_pct(110, -105) == 3.6005
    assert directional_line_clv(
        market="total",
        selection="Under 8.5",
        entry_line=8.5,
        closing_line=8,
    ) == 0.5
    assert directional_line_clv(
        market="runline",
        selection="New York Yankees",
        entry_line=-1.5,
        closing_line=-2.0,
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


def test_runline_closing_prefers_canonical_game_and_exact_selected_team_line() -> None:
    bet = {
        "id": "paper-runline",
        "mlb_game_pk": 12,
        "home_team": "New York Mets",
        "away_team": "Pittsburgh Pirates",
        "market": "runline",
        "selection": "New York Mets",
        "odds": 145,
        "line": -1.5,
    }
    snapshots = [
        {
            "mlb_game_pk": 11,
            "home_team": "New York Mets",
            "away_team": "Pittsburgh Pirates",
            "market": "spreads",
            "selection": "New York Mets",
            "line": -1.5,
            "odds": 170,
            "snapshot_role": "closing",
            "mapping_status": "matched",
            "fetched_at": "2026-06-07T20:00:00+00:00",
        },
        {
            "mlb_game_pk": 12,
            "home_team": "New York Mets",
            "away_team": "Pittsburgh Pirates",
            "market": "spreads",
            "selection": "New York Mets",
            "line": -2.0,
            "odds": 180,
            "snapshot_role": "closing",
            "mapping_status": "matched",
            "fetched_at": "2026-06-07T23:00:00+00:00",
        },
        {
            "mlb_game_pk": 12,
            "home_team": "New York Mets",
            "away_team": "Pittsburgh Pirates",
            "market": "spreads",
            "selection": "New York Mets",
            "line": -1.5,
            "odds": 150,
            "snapshot_role": "closing",
            "mapping_status": "matched",
            "fetched_at": "2026-06-07T22:55:00+00:00",
        },
    ]

    snapshot = closing_snapshot_for_bet(bet, snapshots)

    assert snapshot is not None
    assert snapshot["mlb_game_pk"] == 12
    assert snapshot["line"] == -1.5


def test_canonical_bet_never_uses_unmapped_team_date_snapshot() -> None:
    bet = {
        "id": "paper-runline",
        "mlb_game_pk": 12,
        "home_team": "New York Mets",
        "away_team": "Pittsburgh Pirates",
        "market": "runline",
        "selection": "New York Mets",
        "odds": 145,
        "line": -1.5,
    }
    snapshots = [
        {
            "mlb_game_pk": None,
            "home_team": "New York Mets",
            "away_team": "Pittsburgh Pirates",
            "market": "spreads",
            "selection": "New York Mets",
            "line": -1.5,
            "odds": 150,
            "mapping_status": "unmapped",
            "fetched_at": "2026-06-07T22:55:00+00:00",
        }
    ]

    assert closing_snapshot_for_bet(bet, snapshots) is None


def test_runline_clv_uses_selected_team_no_vig_pair() -> None:
    entry_no_vig, _ = no_vig_probabilities((145, -165))
    closing_no_vig, _ = no_vig_probabilities((130, -150))
    bet = {
        "id": "paper-runline",
        "mlb_game_pk": 12,
        "home_team": "New York Mets",
        "away_team": "Pittsburgh Pirates",
        "market": "runline",
        "selection": "New York Mets",
        "odds": 145,
        "line": -1.5,
        "recommendation": {"selected_book_no_vig_probability": entry_no_vig},
    }
    snapshots = [
        {
            "mlb_game_pk": 12,
            "home_team": "New York Mets",
            "away_team": "Pittsburgh Pirates",
            "market": "spreads",
            "selection": "New York Mets",
            "line": -1.5,
            "odds": 130,
            "book": "DraftKings",
            "book_key": "draftkings",
            "provider": "the_odds_api",
            "provider_event_id": "game-12",
            "snapshot_role": "closing",
            "mapping_status": "matched",
            "fetched_at": "2026-06-07T22:55:00+00:00",
        },
        {
            "mlb_game_pk": 12,
            "home_team": "New York Mets",
            "away_team": "Pittsburgh Pirates",
            "market": "spreads",
            "selection": "Pittsburgh Pirates",
            "line": 1.5,
            "odds": -150,
            "book": "DraftKings",
            "book_key": "draftkings",
            "provider": "the_odds_api",
            "provider_event_id": "game-12",
            "snapshot_role": "closing",
            "mapping_status": "matched",
            "fetched_at": "2026-06-07T22:55:00+00:00",
        },
    ]

    snapshot = closing_snapshot_for_bet(bet, snapshots)
    assert snapshot is not None
    assert snapshot["no_vig_probability"] == round(closing_no_vig, 8)
    update = build_closing_update(bet, snapshot)
    assert update["clv_implied_delta_pct"] == round(
        (closing_no_vig - entry_no_vig) * 100,
        4,
    )


def test_runline_no_vig_pair_never_crosses_provider_event_or_observation() -> None:
    bet = {
        "id": "paper-runline",
        "mlb_game_pk": 12,
        "home_team": "New York Mets",
        "away_team": "Pittsburgh Pirates",
        "market": "runline",
        "selection": "New York Mets",
        "odds": 145,
        "line": -1.5,
    }
    selected = {
        "mlb_game_pk": 12,
        "home_team": "New York Mets",
        "away_team": "Pittsburgh Pirates",
        "market": "spreads",
        "selection": "New York Mets",
        "line": -1.5,
        "odds": 130,
        "book": "DraftKings",
        "book_key": "draftkings",
        "provider": "the_odds_api",
        "provider_event_id": "game-12-a",
        "snapshot_role": "closing",
        "mapping_status": "matched",
        "fetched_at": "2026-06-07T22:55:00+00:00",
    }
    wrong_counterpart = {
        **selected,
        "selection": "Pittsburgh Pirates",
        "line": 1.5,
        "odds": -150,
        "provider_event_id": "game-12-b",
    }

    snapshot = closing_snapshot_for_bet(bet, [selected, wrong_counterpart])

    assert snapshot is not None
    assert "no_vig_probability" not in snapshot
