from __future__ import annotations

import json
from pathlib import Path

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


def test_historical_credit_estimate_cli_is_zero_io(monkeypatch) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)

    result = CliRunner().invoke(
        app,
        [
            "historical-odds-credit-estimate",
            "--event-count",
            "544",
            "--kickoff-clusters",
            "160",
            "--snapshot-role",
            "t24",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True
    assert payload["source_mode"] == "historical"
    assert payload["request_cost_multiplier"] == 10
    assert payload["total_credit_ceiling"] == 4800
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0


def test_context_sources_cli_is_zero_io_and_lists_only_unpaid_contracts(monkeypatch) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)

    result = CliRunner().invoke(app, ["context-sources"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert {source["source_key"] for source in payload["sources"]} == {
        "nflverse",
        "nfl_official_reports",
        "nfl_team_publications",
        "nws_noaa",
        "open_meteo",
        "nfl_context_manual",
    }
    assert all(source["paid"] is False for source in payload["sources"])


def test_pregame_feature_fixture_cli_reproduces_without_provider_io(monkeypatch) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)
    fixture_file = (
        Path(__file__).resolve().parent / "fixtures" / "nfl_features" / "pregame_t24_minimal.json"
    )

    first = CliRunner().invoke(
        app, ["build-pregame-feature-fixture", "--fixture-file", str(fixture_file)]
    )
    second = CliRunner().invoke(
        app, ["build-pregame-feature-fixture", "--fixture-file", str(fixture_file)]
    )

    assert first.exit_code == 0
    assert second.exit_code == 0
    first_payload = json.loads(first.stdout)
    second_payload = json.loads(second.stdout)
    assert first_payload["provider_requests_made"] == 0
    assert first_payload["paid_credits_used"] == 0
    assert first_payload["persisted"] is False
    assert first_payload["feature_sha256"] == second_payload["feature_sha256"]
    assert first_payload["source_manifest_sha256"] == second_payload["source_manifest_sha256"]
    assert first_payload["snapshot"]["cutoff_role"] == "t24"
    assert first_payload["snapshot"]["operating_mode"] == "zero_stake_shadow"
