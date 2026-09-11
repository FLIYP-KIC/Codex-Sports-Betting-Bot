from __future__ import annotations

import json
import re
from pathlib import Path


def test_multiseason_baseline_audit_is_hash_bound_and_fails_closed() -> None:
    root = Path(__file__).resolve().parents[1]
    audit = json.loads(
        (root / "docs/model-cards/nfl-v0.1-multiseason-baseline-audit.json").read_text()
    )

    assert audit["operating_mode"] == "zero_stake_shadow"
    assert audit["stakes_enabled"] is False
    assert audit["stake_units"] == 0
    assert audit["source_inventory"]["paid_credits_used"] == 0
    assert audit["source_inventory"]["sportsbook_provider_requests"] == 0
    assert audit["materialization"]["feature_mart_seasons"] == [2016, 2025]
    assert len(audit["chronological_folds"]) == 2
    assert [fold["holdout_season"] for fold in audit["chronological_folds"]] == [
        2024,
        2025,
    ]
    assert audit["gate_review"]["holdout_2024_calibration_gate_pass"] is True
    assert audit["gate_review"]["holdout_2025_calibration_gate_pass"] is False
    assert audit["gate_review"]["all_folds_pass"] is False
    assert audit["phase4_readiness"]["eligible"] is False
    assert audit["phase4_readiness"]["decision"] == "do_not_promote"

    serialized = json.dumps(audit)
    digests = re.findall(r'"[0-9a-f]{64}"', serialized)
    assert len(digests) == 19
    assert "postgresql://" not in serialized.lower()
    assert "api_key" not in serialized.lower()
