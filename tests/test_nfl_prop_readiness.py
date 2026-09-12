from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.coupled_simulation import coupled_json_sha256
from nfl_betting_bot.prop_readiness import (
    NFLPropReadinessContractError,
    build_nfl_prop_readiness_ledger,
    load_nfl_prop_family_cards,
    save_nfl_prop_readiness_ledger,
    validate_nfl_prop_readiness_ledger,
)


SOURCE_COMMIT = "f" * 40
AS_OF = datetime(2026, 9, 12, 1, 15, tzinfo=timezone.utc)
FAMILIES = ("passing", "rushing", "receiving", "kicking", "touchdown", "defensive")


def test_committed_family_cards_unify_without_authorizing_capture() -> None:
    ledger = _ledger()

    assert set(ledger["families"]) == set(FAMILIES)
    assert ledger["summary"]["family_count"] == 6
    assert ledger["summary"]["market_count"] == 22
    assert ledger["summary"]["family_implementations_complete"] is True
    assert ledger["summary"]["families_with_qualified_real_evidence"] == 0
    assert ledger["summary"]["all_families_real_evidence_ready"] is False
    assert ledger["summary"]["phase6_2_complete"] is False
    assert all(
        family["implementation_ready_for_capture_planning"]
        for family in ledger["families"].values()
    )
    assert ledger["capture_boundary"]["provider_activation_authorized"] is False
    assert ledger["capture_boundary"]["authorized_market_keys"] == []
    assert ledger["capture_boundary"]["hard_credit_budget"] == 0
    assert ledger["capture_boundary"]["provider_requests_made"] == 0
    assert ledger["capture_boundary"]["paid_credits_used"] == 0
    assert ledger["promotion"]["eligible"] is False
    assert ledger["promotion"]["stake_units"] == 0
    assert ledger["audit_provenance"]["network_requests_made"] == 0
    assert len(ledger["ledger_sha256"]) == 64
    validate_nfl_prop_readiness_ledger(ledger)


def test_real_ready_cards_still_cannot_promote_or_complete_phase6_2() -> None:
    cards = _cards()
    real_fields = {
        "passing": "real_passing_evidence",
        "rushing": "real_rushing_evidence",
        "receiving": "real_receiving_evidence",
        "kicking": "real_kicking_evidence",
        "touchdown": "real_touchdown_evidence",
        "defensive": "real_defensive_evidence",
    }
    dependency_fields = {
        **{family: "phase5_2_dependency" for family in FAMILIES[:-1]},
        "defensive": "defensive_coupling_dependency",
    }
    for family in FAMILIES:
        cards[family][dependency_fields[family]]["eligible"] = True
        cards[family][real_fields[family]]["status"] = "accepted"
        cards[family][real_fields[family]]["statistical_gates_evaluated"] = True
        cards[family]["family_readiness"][family] = True

    ledger = build_nfl_prop_readiness_ledger(
        cards,
        as_of=AS_OF,
        source_commit=SOURCE_COMMIT,
    )

    assert ledger["summary"]["families_with_qualified_real_evidence"] == 6
    assert ledger["summary"]["phase6_2_family_input_ready"] is True
    assert ledger["summary"]["phase6_2_complete"] is False
    assert ledger["capture_boundary"]["provider_activation_authorized"] is False
    assert ledger["promotion"]["eligible"] is False


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        (lambda cards: cards["passing"].update(stakes_enabled=True), "not zero-stake"),
        (
            lambda cards: cards["rushing"]["implementation_gate_decision"].update(
                passes_all=False
            ),
            "implementation is not accepted",
        ),
        (
            lambda cards: cards["defensive"]["defensive_markets"].append(
                "player_assists"
            ),
            "market set differs",
        ),
    ],
)
def test_family_card_drift_fails_closed(mutation, match: str) -> None:
    cards = _cards()
    mutation(cards)

    with pytest.raises(NFLPropReadinessContractError, match=match):
        build_nfl_prop_readiness_ledger(
            cards,
            as_of=AS_OF,
            source_commit=SOURCE_COMMIT,
        )


def test_exact_family_set_and_aware_time_are_required() -> None:
    cards = _cards()
    cards.pop("kicking")
    with pytest.raises(NFLPropReadinessContractError, match="family cards must be exactly"):
        build_nfl_prop_readiness_ledger(
            cards,
            as_of=AS_OF,
            source_commit=SOURCE_COMMIT,
        )

    with pytest.raises(NFLPropReadinessContractError, match="timezone-aware"):
        build_nfl_prop_readiness_ledger(
            _cards(),
            as_of=datetime(2026, 9, 12),
            source_commit=SOURCE_COMMIT,
        )


def test_ledger_is_hash_bound_create_once_and_fail_closed(tmp_path: Path) -> None:
    ledger = _ledger()
    output = tmp_path / "ledger.json"

    digest = save_nfl_prop_readiness_ledger(ledger, output)

    assert len(digest) == 64
    assert json.loads(output.read_text()) == ledger
    with pytest.raises(NFLPropReadinessContractError, match="already exists"):
        save_nfl_prop_readiness_ledger(ledger, output)

    tampered = copy.deepcopy(ledger)
    tampered["capture_boundary"]["provider_activation_authorized"] = True
    with pytest.raises(NFLPropReadinessContractError, match="hash mismatch"):
        validate_nfl_prop_readiness_ledger(tampered)

    tampered = copy.deepcopy(ledger)
    tampered.pop("ledger_sha256")
    tampered["capture_boundary"]["hard_credit_budget"] = 1
    tampered["ledger_sha256"] = coupled_json_sha256(
        {key: value for key, value in tampered.items() if key != "ledger_sha256"}
    )
    with pytest.raises(NFLPropReadinessContractError, match="cannot authorize"):
        validate_nfl_prop_readiness_ledger(tampered)


def test_cli_builds_ledger_from_local_cards_only(tmp_path: Path) -> None:
    output = tmp_path / "readiness.json"
    invocation = CliRunner().invoke(
        app,
        [
            "prop-readiness-ledger",
            "--as-of",
            "2026-09-12T01:15:00Z",
            "--output-file",
            str(output),
        ],
    )

    assert invocation.exit_code == 0, invocation.stdout
    payload = json.loads(invocation.stdout)
    assert payload["summary"]["family_count"] == 6
    assert payload["summary"]["market_count"] == 22
    assert payload["capture_boundary"]["provider_activation_authorized"] is False
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert output.exists()


def test_load_cards_requires_exact_paths(tmp_path: Path) -> None:
    with pytest.raises(NFLPropReadinessContractError, match="paths must be exactly"):
        load_nfl_prop_family_cards({"passing": tmp_path / "passing.json"})


def test_committed_readiness_card_reports_current_blockers() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-prop-family-readiness-v0.1.0.json"
        ).read_text()
    )

    assert card["implementation_gate_decision"]["passes_all"] is True
    assert card["family_audit"]["family_count"] == 6
    assert card["family_audit"]["market_count"] == 22
    assert card["family_audit"]["family_implementations_complete"] is True
    assert card["family_audit"]["families_with_qualified_real_evidence"] == 0
    assert card["capture_boundary"]["provider_activation_authorized"] is False
    assert card["capture_boundary"]["hard_credit_budget"] == 0
    assert card["model_completion_boundary"]["phase4_real_point_in_time_model_qualified"] is False
    assert card["model_completion_boundary"]["phase6_2_prospective_evidence_complete"] is False
    assert card["promotion"]["eligible"] is False
    assert card["provider_usage"]["paid_credits_used"] == 0


def _ledger() -> dict[str, object]:
    return build_nfl_prop_readiness_ledger(
        _cards(),
        as_of=AS_OF,
        source_commit=SOURCE_COMMIT,
    )


def _cards() -> dict[str, dict[str, object]]:
    root = Path(__file__).resolve().parents[1]
    return {
        family: json.loads(
            (
                root
                / f"docs/model-cards/nfl-{family}-props-v0.1.0-readiness.json"
            ).read_text()
        )
        for family in FAMILIES
    }
