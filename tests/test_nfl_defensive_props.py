from __future__ import annotations

import copy
import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.defensive_labels import NFL_DEFENSIVE_MARKETS
from nfl_betting_bot.defensive_props import (
    NFLDefensivePropConfig,
    NFLDefensivePropContractError,
    defensive_prop_projection_sha256,
    run_nfl_defensive_prop_evaluation,
    save_nfl_defensive_prop_artifacts,
)


SOURCE_COMMIT = "e" * 40
PLAYER_ID = "nfl:player:00-0031234"
EVENT_ID = "22222222-2222-2222-2222-222222222222"


def test_defensive_props_price_all_four_markets_and_preserve_half_sack_pushes() -> None:
    result = _run()

    assert set(result.prices["market_key"]) == set(NFL_DEFENSIVE_MARKETS)
    assert (result.prices["availability_status"] == "priced").all()
    assert (result.prices["stake_units"] == 0).all()
    sacks = result.prices.set_index("market_key").loc["player_sacks"]
    assert sacks["model_over_probability"] == 0.5
    assert sacks["model_under_probability"] == 0.2
    assert sacks["model_push_probability"] == 0.3
    assert sacks["model_over_probability_excluding_push"] == pytest.approx(5 / 7)
    assert sacks["actual"] == 0.5
    assert sacks["result"] == "push"
    assert result.metrics["coverage"]["complete_quote_pairs"] == 4
    assert result.metrics["coverage"]["incomplete_quote_groups"] == 0
    assert result.metrics["family_readiness"]["defensive"]["eligible"] is False
    assert result.metrics["promotion"]["eligible"] is False
    assert result.metrics["promotion"]["stake_units"] == 0
    assert result.metrics["input_provenance"]["provider_requests_made"] == 0
    assert result.metrics["input_provenance"]["paid_credits_used"] == 0


def test_real_timestamp_matched_fails_closed_without_qualified_coupling() -> None:
    draws = _draws()
    draws["environment_evidence_kind"] = "real_timestamp_matched"

    with pytest.raises(
        NFLDefensivePropContractError,
        match="requires qualified defensive coupling",
    ):
        _run(draws=draws, evidence_kind="real_timestamp_matched")


def test_readiness_card_binds_exact_defensive_draw_projection() -> None:
    original = _draws()
    card = _readiness_card(original)
    modified = original.copy()
    modified.loc[modified.index[-1], "solo_tackles"] += 1
    modified.loc[modified.index[-1], "tackles_assists"] += 1

    with pytest.raises(
        NFLDefensivePropContractError,
        match="draw projection differs",
    ):
        _run(draws=modified, readiness_card=card)


def test_knowledge_time_player_identity_and_half_sacks_fail_closed() -> None:
    late = _quotes()
    late["observed_at"] = late["provider_event_start"]
    with pytest.raises(NFLDefensivePropContractError, match="pre-kickoff knowledge time"):
        _run(quotes=late)

    wrong_player = _draws()
    wrong_player["canonical_player_id"] = "nfl:player:wrong"
    with pytest.raises(NFLDefensivePropContractError, match="canonical defensive player"):
        _run(draws=wrong_player)

    bad_sacks = _draws()
    bad_sacks.loc[0, "sacks"] = 0.25
    with pytest.raises(NFLDefensivePropContractError, match="half-unit increments"):
        _run(draws=bad_sacks)


def test_outcome_team_and_combined_tackle_semantics_fail_closed() -> None:
    outcomes = _outcomes()
    outcomes["team"] = "NE"
    with pytest.raises(NFLDefensivePropContractError, match="team differs"):
        _run(outcomes=outcomes)

    invalid = _outcomes()
    invalid["solo_tackles"] = invalid["tackles_assists"] + 1
    with pytest.raises(
        NFLDefensivePropContractError,
        match="solo tackles exceed tackles plus assists",
    ):
        _run(outcomes=invalid)


def test_incomplete_pair_remains_visible_and_other_markets_are_rejected() -> None:
    quotes = _quotes()
    missing_under = ~(
        (quotes["market_key"] == "player_tackles_assists")
        & (quotes["selection_key"] == "under")
    )
    result = _run(quotes=quotes[missing_under].reset_index(drop=True))

    unavailable = result.prices[
        result.prices["market_key"] == "player_tackles_assists"
    ].iloc[0]
    assert unavailable["availability_status"] == "incomplete_two_way_quote"
    assert result.metrics["coverage"]["incomplete_quote_groups"] == 1
    assert (
        result.metrics["market_metrics"]["player_tackles_assists"]["priced_quotes"]
        == 0
    )

    unsupported = _quotes()
    unsupported.loc[unsupported.index[:2], "market_key"] = "player_pass_yds"
    unsupported.loc[
        unsupported.index[:2], "provider_market_key"
    ] = "player_pass_yds"
    with pytest.raises(NFLDefensivePropContractError, match="non-defensive market"):
        _run(quotes=unsupported)


def test_artifacts_are_create_once_and_cannot_enable_wagering(tmp_path: Path) -> None:
    result = _run()
    output = tmp_path / "defensive"

    files = save_nfl_defensive_prop_artifacts(result, output)
    provenance = json.loads((output / "provenance.json").read_text())

    assert set(files.hashes) == {
        "defensive_prop_prices.csv",
        "metrics.json",
        "input_manifest.json",
        "provenance.json",
    }
    assert all(len(value) == 64 for value in files.hashes.values())
    assert provenance["stakes_enabled"] is False
    assert provenance["wager_placement_enabled"] is False
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["defensive_family_eligible"] is False
    with pytest.raises(NFLDefensivePropContractError, match="already exists"):
        save_nfl_defensive_prop_artifacts(result, output)


def test_defensive_prop_cli_reads_local_files_only(tmp_path: Path) -> None:
    draws = _draws()
    draws_file = tmp_path / "draws.csv"
    quotes_file = tmp_path / "quotes.csv"
    outcomes_file = tmp_path / "outcomes.csv"
    card_file = tmp_path / "card.json"
    output = tmp_path / "artifacts"
    draws.to_csv(draws_file, index=False)
    _quotes().to_csv(quotes_file, index=False)
    _outcomes().to_csv(outcomes_file, index=False)
    card_file.write_text(json.dumps(_readiness_card(draws)))

    invocation = CliRunner().invoke(
        app,
        [
            "defensive-prop-evaluation",
            "--defensive-player-draws-file",
            str(draws_file),
            "--market-quotes-file",
            str(quotes_file),
            "--outcomes-file",
            str(outcomes_file),
            "--defensive-coupling-readiness-card-file",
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
    assert payload["family_readiness"]["defensive"]["eligible"] is False
    assert (output / "defensive_prop_prices.csv").exists()


def test_committed_phase5_3_card_records_pricing_boundary() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-defensive-coupling-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["implementation_gate_decision"]["passes_all"] is True
    assert card["phase5_3_dependency"]["defensive_coupled_draw_input_accepted"] is True
    assert card["phase5_3_dependency"]["defensive_pricing_contract_available"] is True
    assert len(
        card["phase5_3_dependency"]["defensive_pricing_projection_sha256"]
    ) == 64
    assert card["family_readiness"]["defensive"] is False
    assert card["promotion"]["eligible"] is False
    assert card["provider_usage"]["paid_credits_used"] == 0

    prop_card = json.loads(
        (
            root
            / "docs/model-cards/nfl-defensive-props-v0.1.0-readiness.json"
        ).read_text()
    )
    assert prop_card["implementation_gate_decision"]["passes_all"] is True
    assert set(prop_card["defensive_markets"]) == set(NFL_DEFENSIVE_MARKETS)
    assert prop_card["defensive_coupling_dependency"]["eligible"] is False
    assert prop_card["family_readiness"]["defensive"] is False
    assert prop_card["promotion"]["eligible"] is False
    assert prop_card["provider_usage"]["paid_credits_used"] == 0


def _run(
    *,
    draws: pd.DataFrame | None = None,
    quotes: pd.DataFrame | None = None,
    outcomes: pd.DataFrame | None = None,
    evidence_kind: str = "synthetic_fixture",
    readiness_card: dict[str, object] | None = None,
):
    selected_draws = _draws() if draws is None else draws
    return run_nfl_defensive_prop_evaluation(
        selected_draws,
        _quotes() if quotes is None else quotes,
        _outcomes() if outcomes is None else outcomes,
        defensive_coupling_readiness_card=(
            _readiness_card(selected_draws)
            if readiness_card is None
            else readiness_card
        ),
        config=NFLDefensivePropConfig(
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
    sacks = [0, 0, 0.5, 0.5, 0.5, 1, 1, 1.5, 2, 2.5]
    rows = []
    for simulation_id in range(10):
        solo = simulation_id % 5
        rows.append(
            {
                "canonical_event_id": EVENT_ID,
                "nflverse_game_id": "2026_01_BUF_NE",
                "canonical_player_id": PLAYER_ID,
                "nflverse_player_id": "00-0031234",
                "season": 2026,
                "week": 1,
                "simulation_id": simulation_id,
                "team": "BUF",
                "opponent": "NE",
                "team_score": 24,
                "opponent_score": 20,
                "opponent_team_pass_attempts": 35,
                "cutoff_role": "t30",
                "as_of": "2026-09-11T00:04:00Z",
                "environment_model_version": "nfl-game-distribution-v0.2.0",
                "environment_evidence_kind": "synthetic_fixture",
                "phase4_model_card_sha256": "a" * 64,
                "defensive_plays": 60,
                "position_group": "LB",
                "simulated_defensive_active": True,
                "defense_snaps": 52,
                "defensive_interceptions": simulation_id // 4,
                "sacks": sacks[simulation_id],
                "solo_tackles": solo,
                "tackles_assists": solo + 2,
                "operating_mode": "zero_stake_shadow",
                "stake_units": 0,
            }
        )
    return pd.DataFrame(rows)


def _quotes() -> pd.DataFrame:
    definitions = {
        "player_defensive_interceptions": (0.5, -110, -110),
        "player_sacks": (0.5, -108, -112),
        "player_solo_tackles": (2.0, -105, -115),
        "player_tackles_assists": (4.5, 105, -125),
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
                "nflverse_player_id": "00-0031234",
                "season": 2026,
                "week": 1,
                "team": "BUF",
                "canonical_event_start": "2026-09-11T00:35:00Z",
                "defensive_interceptions": 1,
                "sacks": 0.5,
                "solo_tackles": 4,
                "tackles_assists": 6,
            }
        ]
    )


def _readiness_card(draws: pd.DataFrame) -> dict[str, object]:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-defensive-coupling-v0.1.0-readiness.json"
        ).read_text()
    )
    injected = copy.deepcopy(card)
    injected["phase5_3_dependency"][
        "defensive_pricing_projection_sha256"
    ] = defensive_prop_projection_sha256(draws)
    return injected
