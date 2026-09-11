from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.kicking_props import (
    NFL_KICKING_PROP_MARKETS,
    NFLKickingPropConfig,
    NFLKickingPropContractError,
    run_nfl_kicking_prop_evaluation,
    save_nfl_kicking_prop_artifacts,
)


SOURCE_COMMIT = "d" * 40
PLAYER_ID = "nfl:player:00-0034857"
EVENT_ID = "11111111-1111-1111-1111-111111111111"


def test_kicking_props_price_all_three_markets_and_preserve_pushes() -> None:
    result = _run()

    assert set(result.prices["market_key"]) == set(NFL_KICKING_PROP_MARKETS)
    assert (result.prices["availability_status"] == "priced").all()
    assert (result.prices["stake_units"] == 0).all()
    field_goals = result.prices.set_index("market_key").loc["player_field_goals"]
    assert field_goals["model_over_probability"] == 0.4
    assert field_goals["model_under_probability"] == 0.5
    assert field_goals["model_push_probability"] == 0.1
    assert field_goals["model_over_probability_excluding_push"] == pytest.approx(4 / 9)
    assert field_goals["fair_over_american_odds"] == 125
    assert field_goals["result"] == "over"
    kicking_points = result.prices.set_index("market_key").loc["player_kicking_points"]
    assert kicking_points["statistic"] == "kicking_points"
    assert kicking_points["actual"] == 23
    assert result.metrics["coverage"]["complete_quote_pairs"] == 3
    assert result.metrics["coverage"]["incomplete_quote_groups"] == 0
    assert result.metrics["family_readiness"]["kicking"]["eligible"] is False
    assert result.metrics["promotion"]["eligible"] is False
    assert result.metrics["promotion"]["stake_units"] == 0
    assert result.metrics["input_provenance"]["provider_requests_made"] == 0
    assert result.metrics["input_provenance"]["paid_credits_used"] == 0


def test_real_timestamp_matched_fails_closed_with_committed_phase5_2_card() -> None:
    with pytest.raises(
        NFLKickingPropContractError,
        match="requires qualified Phase 5.2 evidence",
    ):
        _run(evidence_kind="real_timestamp_matched")


def test_quote_knowledge_time_and_player_identity_fail_closed() -> None:
    late = _quotes()
    late["observed_at"] = late["provider_event_start"]
    with pytest.raises(NFLKickingPropContractError, match="pre-kickoff knowledge time"):
        _run(quotes=late)

    wrong_player = _draws()
    wrong_player["canonical_player_id"] = "nfl:player:wrong"
    with pytest.raises(NFLKickingPropContractError, match="canonical player identity"):
        _run(draws=wrong_player)

    mismatched_role = _quotes()
    mismatched_role["snapshot_role"] = "close"
    with pytest.raises(NFLKickingPropContractError, match="matching cutoff role"):
        _run(quotes=mismatched_role)


def test_outcome_team_must_match_the_coupled_player_draws() -> None:
    outcomes = _outcomes()
    outcomes["team"] = "NE"

    with pytest.raises(NFLKickingPropContractError, match="team differs"):
        _run(outcomes=outcomes)


def test_incomplete_two_way_quote_remains_visible_as_unavailable() -> None:
    quotes = _quotes()
    missing_under = ~(
        (quotes["market_key"] == "player_kicking_points")
        & (quotes["selection_key"] == "under")
    )
    result = _run(quotes=quotes[missing_under].reset_index(drop=True))

    unavailable = result.prices[
        result.prices["market_key"] == "player_kicking_points"
    ].iloc[0]
    assert unavailable["availability_status"] == "incomplete_two_way_quote"
    assert result.metrics["coverage"]["incomplete_quote_groups"] == 1
    assert result.metrics["market_metrics"]["player_kicking_points"]["priced_quotes"] == 0


def test_kicking_points_are_exactly_derived_and_other_markets_fail_closed() -> None:
    inconsistent = _draws()
    inconsistent["kicking_points"] = 0
    with pytest.raises(NFLKickingPropContractError, match="kicking_points differs"):
        _run(draws=inconsistent)

    quotes = _quotes()
    quotes.loc[quotes.index[:2], "market_key"] = "player_receptions"
    quotes.loc[quotes.index[:2], "provider_market_key"] = "player_receptions"

    with pytest.raises(NFLKickingPropContractError, match="non-kicking market"):
        _run(quotes=quotes)

    assert "player_receptions" not in NFL_KICKING_PROP_MARKETS


def test_artifacts_are_create_once_and_cannot_enable_wagering(tmp_path: Path) -> None:
    result = _run()
    output = tmp_path / "kicking"

    files = save_nfl_kicking_prop_artifacts(result, output)
    provenance = json.loads((output / "provenance.json").read_text())

    assert set(files.hashes) == {
        "kicking_prop_prices.csv",
        "metrics.json",
        "input_manifest.json",
        "provenance.json",
    }
    assert all(len(value) == 64 for value in files.hashes.values())
    assert provenance["stakes_enabled"] is False
    assert provenance["wager_placement_enabled"] is False
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["kicking_family_eligible"] is False
    with pytest.raises(NFLKickingPropContractError, match="already exists"):
        save_nfl_kicking_prop_artifacts(result, output)


def test_kicking_prop_cli_reads_local_files_only(tmp_path: Path) -> None:
    draws_file = tmp_path / "draws.csv"
    quotes_file = tmp_path / "quotes.csv"
    outcomes_file = tmp_path / "outcomes.csv"
    card_file = tmp_path / "card.json"
    output = tmp_path / "artifacts"
    _draws().to_csv(draws_file, index=False)
    _quotes().to_csv(quotes_file, index=False)
    _outcomes().to_csv(outcomes_file, index=False)
    card_file.write_text(json.dumps(_phase5_2_card()))

    invocation = CliRunner().invoke(
        app,
        [
            "kicking-prop-evaluation",
            "--player-draws-file",
            str(draws_file),
            "--market-quotes-file",
            str(quotes_file),
            "--outcomes-file",
            str(outcomes_file),
            "--phase5-2-readiness-card-file",
            str(card_file),
            "--output-dir",
            str(output),
            "--evidence-kind",
            "synthetic_fixture",
            "--minimum-outcome-rows-per-market",
            "1",
            "--minimum-players-per-market",
            "1",
            "--minimum-priced-quotes-per-market",
            "1",
            "--minimum-calibration-bin-rows",
            "1",
        ],
    )

    assert invocation.exit_code == 0, invocation.stdout
    payload = json.loads(invocation.stdout)
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["stake_units"] == 0
    assert payload["family_readiness"]["kicking"]["eligible"] is False
    assert (output / "kicking_prop_prices.csv").exists()


def test_committed_phase5_3_card_is_truthful_about_dependency() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-kicking-props-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["implementation_gate_decision"]["passes_all"] is True
    assert set(card["kicking_markets"]) == set(NFL_KICKING_PROP_MARKETS)
    assert card["phase5_2_dependency"]["eligible"] is False
    assert card["family_readiness"]["kicking"] is False
    assert card["promotion"]["eligible"] is False
    assert card["provider_usage"]["paid_credits_used"] == 0


def _run(
    *,
    draws: pd.DataFrame | None = None,
    quotes: pd.DataFrame | None = None,
    outcomes: pd.DataFrame | None = None,
    evidence_kind: str = "synthetic_fixture",
):
    return run_nfl_kicking_prop_evaluation(
        _draws() if draws is None else draws,
        _quotes() if quotes is None else quotes,
        _outcomes() if outcomes is None else outcomes,
        phase5_2_readiness_card=_phase5_2_card(),
        config=NFLKickingPropConfig(
            minimum_outcome_rows_per_market=1,
            minimum_players_per_market=1,
            minimum_priced_quotes_per_market=1,
            minimum_identity_coverage=1.0,
            maximum_calibration_error=1.0,
            minimum_interval_80_coverage=0.0,
            maximum_interval_80_coverage=1.0,
            maximum_tail_calibration_error=1.0,
            minimum_calibration_bin_rows=1,
        ),
        evidence_kind=evidence_kind,
        source_commit=SOURCE_COMMIT,
    )


def _draws() -> pd.DataFrame:
    rows = []
    for simulation_id in range(10):
        rows.append(
            {
                "canonical_event_id": EVENT_ID,
                "nflverse_game_id": "2026_01_BUF_NE",
                "canonical_player_id": PLAYER_ID,
                "nflverse_player_id": "00-0034857",
                "season": 2026,
                "week": 1,
                "simulation_id": simulation_id,
                "team": "BUF",
                "opponent": "NE",
                "position": "K",
                "simulated_active": True,
                "cutoff_role": "t30",
                "as_of": "2026-09-11T00:04:00Z",
                "environment_evidence_kind": "synthetic_fixture",
                "phase4_model_card_sha256": "a" * 64,
                "operating_mode": "zero_stake_shadow",
                "stake_units": 0,
                "field_goals_made": simulation_id,
                "extra_points_made": simulation_id % 4,
            }
        )
    return pd.DataFrame(rows)


def _quotes() -> pd.DataFrame:
    definitions = {
        "player_field_goals": (5.0, -110, -110),
        "player_kicking_points": (10.5, -108, -112),
        "player_pats": (1.5, -105, -115),
    }
    rows = []
    counter = 0
    for market, (line, over_odds, under_odds) in definitions.items():
        for selection, odds in (("over", over_odds), ("under", under_odds)):
            counter += 1
            rows.append(
                {
                    "sport_key": "nfl",
                    "canonical_event_id": EVENT_ID,
                    "provider": "synthetic_fixture",
                    "provider_event_id": "fixture-buf-ne",
                    "provider_market_key": market,
                    "bookmaker": "fixturebook",
                    "market_key": market,
                    "period_key": "full_game",
                    "participant_key": PLAYER_ID,
                    "selection_key": selection,
                    "line": line,
                    "american_odds": odds,
                    "snapshot_role": "t30",
                    "observed_at": "2026-09-11T00:03:00Z",
                    "provider_event_start": "2026-09-11T00:35:00Z",
                    "provider_snapshot_at": "2026-09-11T00:04:00Z",
                    "requested_snapshot_at": "2026-09-11T00:05:00Z",
                    "raw_outcome_sha256": f"{counter:063x}a",
                }
            )
    return pd.DataFrame(rows)


def _outcomes() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "canonical_event_id": EVENT_ID,
                "canonical_player_id": PLAYER_ID,
                "nflverse_player_id": "00-0034857",
                "season": 2026,
                "week": 1,
                "team": "BUF",
                "canonical_event_start": "2026-09-11T00:35:00Z",
                "field_goals_made": 7,
                "extra_points_made": 2,
            }
        ]
    )


def _phase5_2_card() -> dict[str, object]:
    root = Path(__file__).resolve().parents[1]
    return json.loads(
        (
            root
            / "docs/model-cards/nfl-player-coupled-simulation-v0.1.0-readiness.json"
        ).read_text()
    )
