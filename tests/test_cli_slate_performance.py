from __future__ import annotations

import json

from typer.testing import CliRunner

from mlb_betting_bot import cli


def test_slate_performance_command_outputs_json(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_store", lambda: _FakeStore())

    result = CliRunner().invoke(
        cli.app,
        [
            "slate-performance",
            "--start-date",
            "2026-06-04",
            "--end-date",
            "2026-06-04",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["start_date"] == "2026-06-04"
    assert payload["end_date"] == "2026-06-04"
    assert payload["summary"]["total_evaluated"] == 1
    assert payload["summary"]["settled"] == 1
    assert payload["summary"]["net_units"] == 1.0
    assert payload["segments"]["market"][0]["segment"] == "moneyline"


class _FakeStore:
    def fetch_recommendation_cards(self, start_date, end_date):
        return [
            {
                "card_date": start_date.isoformat(),
                "card": {
                    "recommendations": [
                        {
                            "mlb_game_pk": 1,
                            "away_team": "Away",
                            "home_team": "Home",
                            "market": "moneyline",
                            "selection": "Home",
                            "display_line": "Home ML",
                            "odds": 100,
                            "ev_pct": 7.5,
                        }
                    ],
                    "evaluated_recommendations": [
                        {
                            "mlb_game_pk": 1,
                            "away_team": "Away",
                            "home_team": "Home",
                            "market": "moneyline",
                            "selection": "Home",
                            "display_line": "Home ML",
                            "odds": 100,
                            "ev_pct": 7.5,
                        }
                    ],
                },
            }
        ]

    def fetch_games(self, start_date, end_date):
        return [
            {
                "mlb_game_pk": 1,
                "status": "Final",
                "away_team_name": "Away",
                "home_team_name": "Home",
                "away_score": 1,
                "home_score": 2,
            }
        ]
