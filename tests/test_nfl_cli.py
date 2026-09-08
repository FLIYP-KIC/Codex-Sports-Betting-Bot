from __future__ import annotations

import json

from typer.testing import CliRunner

from nfl_betting_bot.cli import app


def test_odds_credit_estimate_cli_is_zero_io_and_needs_no_credentials(monkeypatch) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)

    result = CliRunner().invoke(
        app,
        [
            "odds-credit-estimate",
            "--event-count",
            "16",
            "--kickoff-clusters",
            "4",
            "--player-prop-market",
            "player_pass_yds",
            "--player-prop-market",
            "player_rush_yds",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True
    assert payload["provider_requests_made"] == 0
    assert payload["total_credit_ceiling"] == 308
