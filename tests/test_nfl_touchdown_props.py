from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.touchdown_props import (
    NFL_TOUCHDOWN_PROP_MARKETS,
    NFLTouchdownPropConfig,
    NFLTouchdownPropContractError,
    run_nfl_touchdown_prop_evaluation,
    save_nfl_touchdown_prop_artifacts,
)


SOURCE_COMMIT = "e" * 40
PLAYER_ID = "nfl:player:00-0034857"
EVENT_ID = "11111111-1111-1111-1111-111111111111"


def test_touchdown_props_price_supported_counts_and_one_sided_markets() -> None:
    result = _run()

    assert set(result.prices["market_key"]) == set(NFL_TOUCHDOWN_PROP_MARKETS)
    assert (result.prices["availability_status"] == "priced").all()
    assert (result.prices["stake_units"] == 0).all()
    prices = result.prices.set_index("market_key")
    rushing = prices.loc["player_rush_tds"]
    assert rushing["model_over_probability"] == 0.3
    assert rushing["model_under_probability"] == 0.4
    assert rushing["model_push_probability"] == 0.3
    assert rushing["model_over_probability_excluding_push"] == pytest.approx(3 / 7)
    assert rushing["fair_over_american_odds"] == 133

    anytime = prices.loc["player_anytime_td"]
    assert anytime["line"] == 0.5
    assert pd.isna(anytime["book_under_american_odds"])
    assert pd.isna(anytime["market_no_vig_over_probability"])
    assert pd.isna(anytime["model_over_edge"])
    assert pd.isna(anytime["under_ev_percent"])

    over_only = prices.loc["player_tds_over"]
    assert pd.isna(over_only["book_under_american_odds"])
    assert result.metrics["coverage"]["complete_quote_pairs"] == 6
    assert result.metrics["coverage"]["incomplete_quote_groups"] == 0
    assert result.metrics["family_readiness"]["touchdown"]["eligible"] is False
    assert result.metrics["promotion"]["eligible"] is False
    assert result.metrics["input_provenance"]["provider_requests_made"] == 0
    assert result.metrics["input_provenance"]["paid_credits_used"] == 0


def test_touchdown_totals_are_derived_exactly_and_mismatches_fail_closed() -> None:
    result = _run()
    prices = result.prices.set_index("market_key")

    assert prices.loc["player_rush_reception_tds", "statistic"] == "scoring_tds"
    assert (
        prices.loc["player_pass_rush_reception_tds", "statistic"]
        == "pass_rush_reception_tds"
    )

    draws = _draws()
    draws["scoring_tds"] = 99
    with pytest.raises(NFLTouchdownPropContractError, match="exact touchdown components"):
        _run(draws=draws)

    outcomes = _outcomes()
    outcomes["pass_rush_reception_tds"] = 1
    with pytest.raises(NFLTouchdownPropContractError, match="exact touchdown components"):
        _run(outcomes=outcomes)


def test_anytime_normalization_and_quote_shapes_fail_closed() -> None:
    bad_line = _quotes()
    bad_line.loc[bad_line["market_key"] == "player_anytime_td", "line"] = 1.5
    with pytest.raises(NFLTouchdownPropContractError, match="omit the line or use 0.5"):
        _run(quotes=bad_line)

    missing_under = _quotes()
    missing_under = missing_under[
        ~(
            (missing_under["market_key"] == "player_rush_tds")
            & (missing_under["selection_key"] == "under")
        )
    ].reset_index(drop=True)
    result = _run(quotes=missing_under)
    unavailable = result.prices[result.prices["market_key"] == "player_rush_tds"].iloc[0]
    assert unavailable["availability_status"] == "invalid_quote_shape"
    assert result.metrics["coverage"]["incomplete_quote_groups"] == 1

    under_for_over_only = _quotes()
    row = under_for_over_only[
        under_for_over_only["market_key"] == "player_tds_over"
    ].iloc[0].copy()
    row["selection_key"] = "under"
    row["raw_outcome_sha256"] = "f" * 64
    under_for_over_only = pd.concat(
        [under_for_over_only, pd.DataFrame([row])], ignore_index=True
    )
    with pytest.raises(NFLTouchdownPropContractError, match="only the over selection"):
        _run(quotes=under_for_over_only)


def test_first_and_last_scorer_markets_remain_outside_aggregate_contract() -> None:
    quotes = _quotes()
    quotes.loc[quotes.index[:2], "market_key"] = "player_1st_td"
    quotes.loc[quotes.index[:2], "provider_market_key"] = "player_1st_td"

    with pytest.raises(NFLTouchdownPropContractError, match="non-touchdown market"):
        _run(quotes=quotes)

    assert "player_1st_td" not in NFL_TOUCHDOWN_PROP_MARKETS
    assert "player_last_td" not in NFL_TOUCHDOWN_PROP_MARKETS


def test_real_timestamp_matched_requires_qualified_phase5_2_card() -> None:
    with pytest.raises(
        NFLTouchdownPropContractError,
        match="requires qualified Phase 5.2 evidence",
    ):
        _run(evidence_kind="real_timestamp_matched")


def test_empty_optional_outcomes_remain_unscored() -> None:
    result = _run(outcomes=pd.DataFrame())

    assert result.metrics["coverage"]["outcome_rows"] == 0
    assert result.prices["actual"].isna().all()


def test_knowledge_time_and_player_identity_fail_closed() -> None:
    late = _quotes()
    late["observed_at"] = late["provider_event_start"]
    with pytest.raises(NFLTouchdownPropContractError, match="pre-kickoff knowledge time"):
        _run(quotes=late)

    wrong_player = _draws()
    wrong_player["canonical_player_id"] = "nfl:player:wrong"
    with pytest.raises(NFLTouchdownPropContractError, match="canonical player identity"):
        _run(draws=wrong_player)

    mismatched_role = _quotes()
    mismatched_role["snapshot_role"] = "close"
    with pytest.raises(NFLTouchdownPropContractError, match="matching cutoff role"):
        _run(quotes=mismatched_role)


def test_artifacts_are_create_once_and_cannot_enable_wagering(tmp_path: Path) -> None:
    result = _run()
    output = tmp_path / "touchdown"

    files = save_nfl_touchdown_prop_artifacts(result, output)
    provenance = json.loads((output / "provenance.json").read_text())

    assert set(files.hashes) == {
        "touchdown_prop_prices.csv",
        "metrics.json",
        "input_manifest.json",
        "provenance.json",
    }
    assert all(len(value) == 64 for value in files.hashes.values())
    assert provenance["stakes_enabled"] is False
    assert provenance["wager_placement_enabled"] is False
    assert provenance["provider_requests_made"] == 0
    assert provenance["paid_credits_used"] == 0
    assert provenance["touchdown_family_eligible"] is False
    with pytest.raises(NFLTouchdownPropContractError, match="already exists"):
        save_nfl_touchdown_prop_artifacts(result, output)


def test_touchdown_prop_cli_reads_local_files_only(tmp_path: Path) -> None:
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
            "touchdown-prop-evaluation",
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
    assert payload["family_readiness"]["touchdown"]["eligible"] is False
    assert (output / "touchdown_prop_prices.csv").exists()


def test_committed_phase5_3_card_is_truthful_about_dependency() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-touchdown-props-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["implementation_gate_decision"]["passes_all"] is True
    assert set(card["touchdown_markets"]) == set(NFL_TOUCHDOWN_PROP_MARKETS)
    assert card["phase5_2_dependency"]["eligible"] is False
    assert card["family_readiness"]["touchdown"] is False
    assert card["promotion"]["eligible"] is False
    assert card["provider_usage"]["paid_credits_used"] == 0
    assert card["source_provenance"]["implementation_commit"] == (
        "bac9a556a5e77900bad85aa00b341b407962a12a"
    )


def _run(
    *,
    draws: pd.DataFrame | None = None,
    quotes: pd.DataFrame | None = None,
    outcomes: pd.DataFrame | None = None,
    evidence_kind: str = "synthetic_fixture",
):
    return run_nfl_touchdown_prop_evaluation(
        _draws() if draws is None else draws,
        _quotes() if quotes is None else quotes,
        _outcomes() if outcomes is None else outcomes,
        phase5_2_readiness_card=_phase5_2_card(),
        config=NFLTouchdownPropConfig(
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
                "position": "RB",
                "simulated_active": True,
                "cutoff_role": "t30",
                "as_of": "2026-09-11T00:04:00Z",
                "environment_evidence_kind": "synthetic_fixture",
                "phase4_model_card_sha256": "a" * 64,
                "operating_mode": "zero_stake_shadow",
                "stake_units": 0,
                "passing_tds": simulation_id % 4,
                "rushing_tds": simulation_id % 3,
                "receiving_tds": 1 if simulation_id % 4 == 0 else 0,
            }
        )
    return pd.DataFrame(rows)


def _quotes() -> pd.DataFrame:
    two_way = {
        "player_reception_tds": (0.5, -105, -115),
        "player_rush_tds": (1.0, -110, -110),
        "player_rush_reception_tds": (1.5, 105, -125),
        "player_pass_rush_reception_tds": (2.5, 110, -130),
    }
    rows: list[dict[str, object]] = []
    counter = 0
    for market, (line, over_odds, under_odds) in two_way.items():
        for selection, odds in (("over", over_odds), ("under", under_odds)):
            counter += 1
            rows.append(_quote_row(market, selection, line, odds, counter))
    counter += 1
    rows.append(_quote_row("player_tds_over", "over", 1.5, 120, counter))
    counter += 1
    rows.append(_quote_row("player_anytime_td", "Yes", None, -105, counter))
    return pd.DataFrame(rows)


def _quote_row(
    market: str,
    selection: str,
    line: float | None,
    odds: int,
    counter: int,
) -> dict[str, object]:
    return {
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
        "raw_outcome_sha256": f"{counter:064x}",
    }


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
                "passing_tds": 2,
                "rushing_tds": 1,
                "receiving_tds": 1,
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
