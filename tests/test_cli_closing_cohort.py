import json

from mlb_betting_bot import cli
from mlb_betting_bot.cli import _events_matching_games, _odds_markets_for_bets


def test_closing_cohort_matches_phoenix_evening_game_on_next_utc_date() -> None:
    games = [
        {
            "mlb_game_pk": 1,
            "game_date": "2026-07-12",
            "start_time": "2026-07-13T02:10:00Z",
            "home_team_name": "Arizona Diamondbacks",
            "away_team_name": "Los Angeles Dodgers",
        }
    ]
    events = [
        {
            "id": "west-coast-game",
            "commence_time": "2026-07-13T02:10:00Z",
            "home_team": "Arizona Diamondbacks",
            "away_team": "Los Angeles Dodgers",
        },
        {
            "id": "different-game",
            "commence_time": "2026-07-13T02:10:00Z",
            "home_team": "San Francisco Giants",
            "away_team": "San Diego Padres",
        },
    ]

    matched = _events_matching_games(events, games)

    assert [event["id"] for event in matched] == ["west-coast-game"]


def test_closing_market_selection_only_requests_pending_bet_families() -> None:
    assert _odds_markets_for_bets(
        [
            {"market_type": "side"},
            {"market_type": "runline"},
            {"market_type": "total", "closing_odds": 101},
        ]
    ) == {"h2h", "spreads", "totals"}


def test_closing_collection_skips_network_when_cohort_has_no_pending_bets(
    monkeypatch, capsys
) -> None:
    class Store:
        def fetch_games(self, *_args):
            return [{"mlb_game_pk": 1}]

        def fetch_paper_bets(self, *_args):
            return []

        def fetch_actual_bets(self, *_args):
            return []

        def update_paper_bet_closing_lines(self, _updates):
            return 0

        def update_actual_bet_closing_lines(self, _updates):
            return 0

    monkeypatch.setattr(cli, "_store", lambda: Store())
    monkeypatch.setattr(
        cli,
        "fetch_mlb_odds_with_quota",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("network call attempted")),
    )

    cli.collect_closing_lines(
        bet_date="2026-07-12",
        markets=["h2h", "spreads", "totals"],
        write=False,
        fetch=True,
        game_pks=[1],
    )

    result = json.loads(capsys.readouterr().out)
    assert result["fetch_performed"] is False
    assert result["pending_bets"] == 0
    assert result["usage"] is None
