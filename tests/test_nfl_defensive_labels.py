from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.defensive_labels import (
    NFL_DEFENSIVE_MARKETS,
    NFLDefensiveLabelContractError,
    NFLDefensiveSourceAuditConfig,
    build_nfl_defensive_pbp_labels,
    run_nfl_defensive_source_audit,
    save_nfl_defensive_source_audit,
)


def test_pbp_labels_preserve_half_sacks_and_exclude_special_teams_tackles() -> None:
    labels = build_nfl_defensive_pbp_labels(_pbp()).set_index("player_id")

    assert set(labels.columns).issuperset(NFL_DEFENSIVE_MARKETS.values())
    assert labels.loc["defender-a", "sacks"] == 1.5
    assert labels.loc["defender-b", "sacks"] == 0.5
    assert labels.loc["defender-a", "defensive_interceptions"] == 1
    assert labels.loc["defender-a", "solo_tackles"] == 1
    assert labels.loc["defender-a", "tackles_assists"] == 2
    assert labels.loc["defender-b", "tackles_assists"] == 1
    assert (labels["stake_units"] == 0).all()


def test_source_audit_accepts_exact_market_labels_but_not_model_readiness() -> None:
    result = _audit()

    assert result.metrics["source_gate_decision"]["passes_all"] is True
    assert set(result.metrics["market_metrics"]) == set(NFL_DEFENSIVE_MARKETS)
    assert all(
        values["exact_match_rate"] == 1.0
        for values in result.metrics["market_metrics"].values()
    )
    dependencies = result.metrics["phase5_dependencies"]
    assert dependencies["historical_label_source_accepted"] is True
    assert dependencies["pregame_defensive_opportunity_model_available"] is False
    assert dependencies["coupled_defensive_player_draws_available"] is False
    assert dependencies["defensive_pricing_contract_available"] is False
    assert result.metrics["promotion"]["eligible"] is False
    assert result.metrics["provider_usage"]["paid_credits_used"] == 0


def test_source_audit_fails_its_gate_when_published_values_differ() -> None:
    published = _published()
    published.loc[published["player_id"] == "defender-a", "def_tackles_solo"] = 9

    result = _audit(published=published)

    market = result.metrics["market_metrics"]["player_solo_tackles"]
    assert market["gate_results"]["passes_all"] is False
    assert result.metrics["source_gate_decision"]["passes_all"] is False
    assert (
        result.metrics["phase5_dependencies"]["historical_label_source_accepted"]
        is False
    )


def test_schema_drift_and_non_half_sacks_fail_closed() -> None:
    with pytest.raises(NFLDefensiveLabelContractError, match="missing columns"):
        build_nfl_defensive_pbp_labels(_pbp().drop(columns="interception_player_id"))

    published = _published()
    published.loc[0, "def_sacks"] = 0.25
    with pytest.raises(NFLDefensiveLabelContractError, match="half-sack increments"):
        _audit(published=published)


def test_source_audit_artifact_is_create_once_and_zero_stake(tmp_path: Path) -> None:
    output = tmp_path / "defensive-audit"
    hashes = save_nfl_defensive_source_audit(_audit(), output)
    provenance = json.loads((output / "provenance.json").read_text())

    assert set(hashes) == {
        "defensive_labels.csv",
        "metrics.json",
        "input_manifest.json",
        "provenance.json",
    }
    assert all(len(value) == 64 for value in hashes.values())
    assert provenance["stakes_enabled"] is False
    assert provenance["wager_placement_enabled"] is False
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    with pytest.raises(NFLDefensiveLabelContractError, match="already exists"):
        save_nfl_defensive_source_audit(_audit(), output)


def test_defensive_source_audit_cli_reads_local_files_only(tmp_path: Path) -> None:
    pbp_file = tmp_path / "pbp.csv"
    stats_file = tmp_path / "defensive.csv"
    output = tmp_path / "audit"
    _pbp().to_csv(pbp_file, index=False)
    _published().to_csv(stats_file, index=False)

    invocation = CliRunner().invoke(
        app,
        [
            "defensive-source-audit",
            "--pbp-file",
            str(pbp_file),
            "--published-defensive-stats-file",
            str(stats_file),
            "--output-dir",
            str(output),
            "--minimum-comparable-nonzero-rows",
            "1",
            "--minimum-exact-match-rate",
            "1",
            "--maximum-mean-absolute-error",
            "0",
            "--maximum-aggregate-relative-error",
            "0",
        ],
    )

    assert invocation.exit_code == 0, invocation.stdout
    payload = json.loads(invocation.stdout)
    assert payload["source_gate_decision"]["passes_all"] is True
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["stake_units"] == 0
    assert (output / "defensive_labels.csv").exists()


def test_committed_defensive_source_card_separates_labels_from_model_readiness() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-defensive-source-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["source_gate_decision"]["passes_all"] is True
    assert set(card["defensive_markets"]) == set(NFL_DEFENSIVE_MARKETS)
    assert card["phase5_dependencies"]["historical_label_source_accepted"] is True
    assert (
        card["phase5_dependencies"]["pregame_defensive_opportunity_model_available"]
        is False
    )
    assert card["family_readiness"]["defensive"] is False
    assert card["promotion"]["eligible"] is False
    assert card["provider_usage"]["paid_credits_used"] == 0
    assert card["source_provenance"]["implementation_commit"] == (
        "60b35a7beda239ba96ee294f5af406d4f7b7557e"
    )


def _audit(*, published: pd.DataFrame | None = None):
    return run_nfl_defensive_source_audit(
        _pbp(),
        _published() if published is None else published,
        config=NFLDefensiveSourceAuditConfig(
            minimum_comparable_nonzero_rows=1,
            minimum_exact_match_rate=1.0,
            maximum_mean_absolute_error=0.0,
            maximum_aggregate_relative_error=0.0,
        ),
    )


def _pbp() -> pd.DataFrame:
    rows = []
    first = _play(play_id=1)
    first.update(
        {
            "sack_player_id": "defender-a",
            "interception_player_id": "defender-a",
            "solo_tackle_1_player_id": "defender-a",
            "solo_tackle_1_team": "BUF",
        }
    )
    rows.append(first)

    second = _play(play_id=2)
    second.update(
        {
            "half_sack_1_player_id": "defender-a",
            "half_sack_2_player_id": "defender-b",
            "tackle_with_assist_1_player_id": "defender-a",
            "tackle_with_assist_1_team": "BUF",
            "assist_tackle_1_player_id": "defender-b",
            "assist_tackle_1_team": "BUF",
        }
    )
    rows.append(second)

    special_teams = _play(play_id=3)
    special_teams.update(
        {
            "special_teams_play": 1,
            "solo_tackle_1_player_id": "defender-a",
            "solo_tackle_1_team": "BUF",
        }
    )
    rows.append(special_teams)
    return pd.DataFrame(rows)


def _play(*, play_id: int) -> dict[str, object]:
    row: dict[str, object] = {
        "season": 2024,
        "week": 1,
        "season_type": "REG",
        "game_id": "2024_01_BUF_NE",
        "defteam": "BUF",
        "special_teams_play": 0,
        "sack_player_id": None,
        "half_sack_1_player_id": None,
        "half_sack_2_player_id": None,
        "interception_player_id": None,
    }
    for player_column, team_column in (
        ("solo_tackle_1_player_id", "solo_tackle_1_team"),
        ("solo_tackle_2_player_id", "solo_tackle_2_team"),
        ("tackle_with_assist_1_player_id", "tackle_with_assist_1_team"),
        ("tackle_with_assist_2_player_id", "tackle_with_assist_2_team"),
        ("assist_tackle_1_player_id", "assist_tackle_1_team"),
        ("assist_tackle_2_player_id", "assist_tackle_2_team"),
        ("assist_tackle_3_player_id", "assist_tackle_3_team"),
        ("assist_tackle_4_player_id", "assist_tackle_4_team"),
    ):
        row[player_column] = None
        row[team_column] = None
    row["play_id"] = play_id
    return row


def _published() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "season": 2024,
                "week": 1,
                "season_type": "REG",
                "team": "BUF",
                "player_id": "defender-a",
                "position_group": "DB",
                "def_sacks": 1.5,
                "def_interceptions": 1,
                "def_tackles_solo": 1,
                "def_tackles": 2,
                "def_tackle_assists": 0,
            },
            {
                "season": 2024,
                "week": 1,
                "season_type": "REG",
                "team": "BUF",
                "player_id": "defender-b",
                "position_group": "LB",
                "def_sacks": 0.5,
                "def_interceptions": 0,
                "def_tackles_solo": 0,
                "def_tackles": 0,
                "def_tackle_assists": 1,
            },
            {
                "season": 2024,
                "week": 1,
                "season_type": "REG",
                "team": "BUF",
                "player_id": "offensive-player",
                "position_group": "QB",
                "def_sacks": 0,
                "def_interceptions": 0,
                "def_tackles_solo": 0,
                "def_tackles": 0,
                "def_tackle_assists": 0,
            },
        ]
    )
