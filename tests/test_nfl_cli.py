from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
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


def test_context_sources_cli_is_zero_io_and_lists_governed_contracts(monkeypatch) -> None:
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
        "sportradar_nfl_official",
    }
    licensed = next(
        source for source in payload["sources"] if source["source_key"] == "sportradar_nfl_official"
    )
    assert licensed["paid"] is True
    assert licensed["automated_acquisition"] is True


def test_sportradar_inactive_cycle_defaults_to_zero_io_plan(monkeypatch) -> None:
    kickoff = datetime(2026, 9, 20, 17, 0, tzinfo=timezone.utc)

    class Store:
        def __init__(self, _database_url):
            pass

        def fetch_canonical_sports_events(self, **_kwargs):
            return [
                {
                    "id": "11111111-1111-4111-8111-111111111111",
                    "provider_event_id": "2026_02_SEA_LA",
                    "canonical_key": "nfl:nflverse:2026_02_SEA_LA",
                    "scheduled_start": kickoff,
                    "home_participant_key": "nfl:team:LA",
                    "away_participant_key": "nfl:team:SEA",
                }
            ]

        def fetch_sports_provider_event_mappings(self, **_kwargs):
            return [
                {
                    "canonical_key": "nfl:nflverse:2026_02_SEA_LA",
                    "provider_id": "11111111-2222-4333-8444-555555555555",
                    "mapping_status": "matched",
                }
            ]

    monkeypatch.setattr(nfl_cli, "PostgresStore", Store)
    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(
            database_url="postgresql://local",
            sportradar_nfl_enabled=False,
            sportradar_nfl_api_key=None,
        ),
    )
    monkeypatch.setattr(
        nfl_cli,
        "SportradarNFLClient",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("dry run must not construct a provider client")
        ),
    )

    result = CliRunner().invoke(
        app,
        [
            "sportradar-inactives-cycle",
            "--season",
            "2026",
            "--week",
            "2",
            "--as-of",
            "2026-09-18T12:00:00Z",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["mode"] == "dry_run"
    assert payload["scheduled_games"] == 1
    assert payload["mapped_games"] == 1
    assert payload["licensed_feed_configured"] is False
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0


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
