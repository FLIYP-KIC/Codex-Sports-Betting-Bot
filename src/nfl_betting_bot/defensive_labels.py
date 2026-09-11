from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


NFL_DEFENSIVE_LABEL_VERSION = "nfl-defensive-pbp-label-v0.1.0"
NFL_DEFENSIVE_AUDIT_VERSION = "nfl-defensive-source-audit-v0.1.0"
NFL_DEFENSIVE_OPERATING_MODE = "zero_stake_shadow"
NFL_DEFENSIVE_MARKETS = {
    "player_defensive_interceptions": "defensive_interceptions",
    "player_sacks": "sacks",
    "player_solo_tackles": "solo_tackles",
    "player_tackles_assists": "tackles_assists",
}

_IDENTITY_COLUMNS = ("season", "week", "season_type", "team", "player_id")
_PBP_BASE_COLUMNS = {
    "season",
    "week",
    "season_type",
    "game_id",
    "defteam",
    "special_teams_play",
}
_TACKLE_FIELDS = (
    ("solo_tackle_1_player_id", "solo_tackle_1_team"),
    ("solo_tackle_2_player_id", "solo_tackle_2_team"),
    ("tackle_with_assist_1_player_id", "tackle_with_assist_1_team"),
    ("tackle_with_assist_2_player_id", "tackle_with_assist_2_team"),
    ("assist_tackle_1_player_id", "assist_tackle_1_team"),
    ("assist_tackle_2_player_id", "assist_tackle_2_team"),
    ("assist_tackle_3_player_id", "assist_tackle_3_team"),
    ("assist_tackle_4_player_id", "assist_tackle_4_team"),
)
_PBP_COLUMNS = {
    *_PBP_BASE_COLUMNS,
    "sack_player_id",
    "half_sack_1_player_id",
    "half_sack_2_player_id",
    "interception_player_id",
    *(column for pair in _TACKLE_FIELDS for column in pair),
}
_SOURCE_COLUMNS = {
    "season",
    "week",
    "season_type",
    "team",
    "player_id",
    "position_group",
    "def_sacks",
    "def_interceptions",
    "def_tackles_solo",
    "def_tackles",
    "def_tackle_assists",
}
_DEFENDER_POSITION_GROUPS = {"DB", "DL", "LB"}


class NFLDefensiveLabelContractError(ValueError):
    """Raised when defensive label evidence violates the source contract."""


@dataclass(frozen=True)
class NFLDefensiveSourceAuditConfig:
    minimum_comparable_nonzero_rows: int = 250
    minimum_exact_match_rate: float = 0.995
    maximum_mean_absolute_error: float = 0.005
    maximum_aggregate_relative_error: float = 0.001

    def __post_init__(self) -> None:
        if self.minimum_comparable_nonzero_rows < 1:
            raise ValueError("minimum_comparable_nonzero_rows must be positive")
        for name in (
            "minimum_exact_match_rate",
            "maximum_mean_absolute_error",
            "maximum_aggregate_relative_error",
        ):
            value = float(getattr(self, name))
            if not 0 <= value <= 1:
                raise ValueError(f"{name} must be between zero and one")


@dataclass(frozen=True)
class NFLDefensiveSourceAudit:
    labels: pd.DataFrame
    metrics: dict[str, Any]
    input_manifest: dict[str, Any]


def build_nfl_defensive_pbp_labels(pbp: pd.DataFrame) -> pd.DataFrame:
    """Aggregate postgame defensive labels from nflverse play attribution."""

    _require_columns(pbp, _PBP_COLUMNS, "nflverse play-by-play")
    frame = pbp[list(sorted(_PBP_COLUMNS))].copy()
    for column in ("season", "week"):
        frame[column] = _integer_series(frame[column], f"play-by-play {column}")
    if frame["game_id"].isna().any() or (frame["game_id"].astype(str).str.strip() == "").any():
        raise NFLDefensiveLabelContractError("play-by-play game IDs cannot be missing")

    occurrences: list[pd.DataFrame] = []
    _append_occurrence(
        occurrences,
        frame,
        statistic="sacks",
        player_column="sack_player_id",
        team_column="defteam",
        value=1.0,
    )
    for player_column in ("half_sack_1_player_id", "half_sack_2_player_id"):
        _append_occurrence(
            occurrences,
            frame,
            statistic="sacks",
            player_column=player_column,
            team_column="defteam",
            value=0.5,
        )
    _append_occurrence(
        occurrences,
        frame,
        statistic="defensive_interceptions",
        player_column="interception_player_id",
        team_column="defteam",
        value=1.0,
    )

    non_special_teams = frame[
        pd.to_numeric(frame["special_teams_play"], errors="coerce").fillna(0) != 1
    ].copy()
    for player_column, team_column in _TACKLE_FIELDS[:2]:
        _append_occurrence(
            occurrences,
            non_special_teams,
            statistic="solo_tackles",
            player_column=player_column,
            team_column=team_column,
            value=1.0,
        )
    for player_column, team_column in _TACKLE_FIELDS:
        _append_occurrence(
            occurrences,
            non_special_teams,
            statistic="tackles_assists",
            player_column=player_column,
            team_column=team_column,
            value=1.0,
        )
    if not occurrences:
        raise NFLDefensiveLabelContractError("play-by-play produced no defensive labels")

    long = pd.concat(occurrences, ignore_index=True)
    labels = (
        long.groupby([*_IDENTITY_COLUMNS, "statistic"], as_index=False, sort=True)["value"]
        .sum()
        .pivot(index=list(_IDENTITY_COLUMNS), columns="statistic", values="value")
        .fillna(0.0)
        .reset_index()
    )
    labels.columns.name = None
    for statistic in NFL_DEFENSIVE_MARKETS.values():
        if statistic not in labels:
            labels[statistic] = 0.0
    for statistic in ("defensive_interceptions", "solo_tackles", "tackles_assists"):
        labels[statistic] = _nonnegative_integer_series(labels[statistic], statistic)
    sacks = pd.to_numeric(labels["sacks"], errors="coerce")
    if sacks.isna().any() or not np.isfinite(sacks).all() or (sacks < 0).any():
        raise NFLDefensiveLabelContractError("sacks must be finite and nonnegative")
    if not np.isclose((sacks * 2) % 1, 0).all():
        raise NFLDefensiveLabelContractError("sacks must use half-sack increments")
    labels["sacks"] = sacks.astype(float)
    labels["label_version"] = NFL_DEFENSIVE_LABEL_VERSION
    labels["operating_mode"] = NFL_DEFENSIVE_OPERATING_MODE
    labels["stake_units"] = 0.0
    columns = [
        *_IDENTITY_COLUMNS,
        *NFL_DEFENSIVE_MARKETS.values(),
        "label_version",
        "operating_mode",
        "stake_units",
    ]
    return labels[columns].sort_values(list(_IDENTITY_COLUMNS)).reset_index(drop=True)


def run_nfl_defensive_source_audit(
    pbp: pd.DataFrame,
    published_defensive_stats: pd.DataFrame,
    *,
    config: NFLDefensiveSourceAuditConfig,
) -> NFLDefensiveSourceAudit:
    """Compare PBP-derived market labels with nflverse's published weekly table."""

    labels = build_nfl_defensive_pbp_labels(pbp)
    truth = _validate_published_stats(published_defensive_stats)
    truth = truth[truth["position_group"].isin(_DEFENDER_POSITION_GROUPS)].copy()
    if truth.empty:
        raise NFLDefensiveLabelContractError("published stats contain no defender rows")

    source_to_label = {
        "player_defensive_interceptions": "def_interceptions",
        "player_sacks": "def_sacks",
        "player_solo_tackles": "def_tackles_solo",
    }
    truth["published_tackles_assists"] = (
        truth["def_tackles"] + truth["def_tackle_assists"]
    )
    joined = truth.merge(
        labels,
        on=list(_IDENTITY_COLUMNS),
        how="left",
        validate="one_to_one",
    )
    label_columns = list(NFL_DEFENSIVE_MARKETS.values())
    joined[label_columns] = joined[label_columns].fillna(0.0)

    market_metrics: dict[str, dict[str, Any]] = {}
    for market, label_column in NFL_DEFENSIVE_MARKETS.items():
        truth_column = source_to_label.get(market, "published_tackles_assists")
        expected = joined[truth_column].to_numpy(float)
        actual = joined[label_column].to_numpy(float)
        comparable = (expected != 0) | (actual != 0)
        comparable_rows = int(comparable.sum())
        if comparable_rows:
            expected_selected = expected[comparable]
            actual_selected = actual[comparable]
            exact_match_rate = float(
                np.mean(np.isclose(expected_selected, actual_selected, atol=1e-12))
            )
            mean_absolute_error = float(
                np.mean(np.abs(expected_selected - actual_selected))
            )
            truth_total = float(expected_selected.sum())
            derived_total = float(actual_selected.sum())
            aggregate_relative_error = abs(truth_total - derived_total) / max(
                truth_total, 1.0
            )
        else:
            exact_match_rate = 0.0
            mean_absolute_error = math.inf
            truth_total = 0.0
            derived_total = 0.0
            aggregate_relative_error = math.inf
        gates = {
            "minimum_comparable_nonzero_rows": (
                comparable_rows >= config.minimum_comparable_nonzero_rows
            ),
            "minimum_exact_match_rate": exact_match_rate >= config.minimum_exact_match_rate,
            "maximum_mean_absolute_error": (
                mean_absolute_error <= config.maximum_mean_absolute_error
            ),
            "maximum_aggregate_relative_error": (
                aggregate_relative_error <= config.maximum_aggregate_relative_error
            ),
        }
        gates["passes_all"] = all(gates.values())
        market_metrics[market] = {
            "label_statistic": label_column,
            "published_statistic": truth_column,
            "comparable_nonzero_rows": comparable_rows,
            "exact_match_rate": exact_match_rate,
            "mean_absolute_error": mean_absolute_error,
            "published_total": truth_total,
            "pbp_derived_total": derived_total,
            "aggregate_relative_error": aggregate_relative_error,
            "gate_results": gates,
        }

    defender_keys = truth[list(_IDENTITY_COLUMNS)].drop_duplicates()
    unmatched = labels.merge(
        defender_keys,
        on=list(_IDENTITY_COLUMNS),
        how="left",
        indicator=True,
    )
    unmatched = unmatched[unmatched["_merge"] == "left_only"]
    passes_all = all(values["gate_results"]["passes_all"] for values in market_metrics.values())
    input_manifest = {
        "schema_version": 1,
        "audit_version": NFL_DEFENSIVE_AUDIT_VERSION,
        "label_version": NFL_DEFENSIVE_LABEL_VERSION,
        "pbp_sha256": defensive_frame_sha256(pbp[list(sorted(_PBP_COLUMNS))]),
        "published_defensive_stats_sha256": defensive_frame_sha256(
            published_defensive_stats[list(sorted(_SOURCE_COLUMNS))]
        ),
        "derived_labels_sha256": defensive_frame_sha256(labels),
        "special_teams_tackles_excluded": True,
        "defender_position_groups": sorted(_DEFENDER_POSITION_GROUPS),
        "nflverse_schedule_lines_used_as_prices": False,
        "sportsbook_prices_used": False,
    }
    metrics = {
        "schema_version": 1,
        "audit_version": NFL_DEFENSIVE_AUDIT_VERSION,
        "label_version": NFL_DEFENSIVE_LABEL_VERSION,
        "operating_mode": NFL_DEFENSIVE_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "config": asdict(config),
        "coverage": {
            "published_defender_rows": len(truth),
            "derived_positive_rows": len(labels),
            "derived_rows_outside_published_defender_candidates": len(unmatched),
            "seasons": sorted(int(value) for value in truth["season"].unique()),
        },
        "market_metrics": market_metrics,
        "source_gate_decision": {
            "passes_all": passes_all,
            "decision": "pbp_defensive_labels_accepted"
            if passes_all
            else "pbp_defensive_labels_blocked",
        },
        "phase5_dependencies": {
            "historical_label_source_accepted": passes_all,
            "pregame_defensive_opportunity_model_available": False,
            "coupled_defensive_player_draws_available": False,
            "defensive_pricing_contract_available": False,
        },
        "provider_usage": {
            "provider_requests_made": 0,
            "paid_credits_used": 0,
        },
        "promotion": {
            "eligible": False,
            "decision": "do_not_promote",
            "stake_units": 0,
            "blockers": [
                "This audit validates postgame labels, not pregame defensive predictions",
                "Phase 5.1 has no defensive opportunity model",
                "Phase 5.2 has no coupled defensive player draws",
                "No timestamp-matched defensive sportsbook cohort has completed",
            ],
        },
        "input_provenance": {
            **input_manifest,
            "input_manifest_sha256": defensive_json_sha256(input_manifest),
        },
    }
    return NFLDefensiveSourceAudit(
        labels=labels,
        metrics=metrics,
        input_manifest=input_manifest,
    )


def save_nfl_defensive_source_audit(
    result: NFLDefensiveSourceAudit,
    output_dir: Path,
) -> dict[str, str]:
    """Write a create-once, non-executable defensive source-audit artifact."""

    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise NFLDefensiveLabelContractError(
            "defensive source-audit artifact directory already exists"
        ) from exc
    files = {
        "defensive_labels.csv": output_dir / "defensive_labels.csv",
        "metrics.json": output_dir / "metrics.json",
        "input_manifest.json": output_dir / "input_manifest.json",
    }
    result.labels.to_csv(files["defensive_labels.csv"], index=False, lineterminator="\n")
    _write_json(files["metrics.json"], result.metrics)
    _write_json(files["input_manifest.json"], result.input_manifest)
    hashes = {name: _file_sha256(path) for name, path in files.items()}
    provenance = {
        "schema_version": 1,
        "audit_version": NFL_DEFENSIVE_AUDIT_VERSION,
        "operating_mode": NFL_DEFENSIVE_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "serialized_model_written": False,
        "wager_placement_enabled": False,
        "files": {name: {"sha256": value} for name, value in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return dict(sorted(hashes.items()))


def defensive_frame_sha256(frame: pd.DataFrame) -> str:
    canonical = frame.copy()
    canonical = canonical.reindex(sorted(canonical.columns), axis=1)
    if not canonical.empty:
        canonical = canonical.sort_values(list(canonical.columns), na_position="first").reset_index(
            drop=True
        )
    payload = canonical.to_csv(index=False, lineterminator="\n", float_format="%.12g")
    return hashlib.sha256(payload.encode()).hexdigest()


def defensive_json_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def _append_occurrence(
    output: list[pd.DataFrame],
    frame: pd.DataFrame,
    *,
    statistic: str,
    player_column: str,
    team_column: str,
    value: float,
) -> None:
    selected = frame[frame[player_column].notna()].copy()
    selected = selected[selected[player_column].astype(str).str.strip() != ""]
    if selected.empty:
        return
    if selected[team_column].isna().any() or (
        selected[team_column].astype(str).str.strip() == ""
    ).any():
        raise NFLDefensiveLabelContractError(
            f"{player_column} has a player without team attribution"
        )
    occurrence = selected[["season", "week", "season_type", team_column, player_column]].copy()
    occurrence = occurrence.rename(
        columns={team_column: "team", player_column: "player_id"}
    )
    occurrence["team"] = occurrence["team"].astype(str).str.upper()
    occurrence["player_id"] = occurrence["player_id"].astype(str)
    occurrence["statistic"] = statistic
    occurrence["value"] = value
    output.append(occurrence)


def _validate_published_stats(frame: pd.DataFrame) -> pd.DataFrame:
    _require_columns(frame, _SOURCE_COLUMNS, "published defensive stats")
    canonical = frame[list(sorted(_SOURCE_COLUMNS))].copy()
    for column in ("season", "week"):
        canonical[column] = _integer_series(canonical[column], f"published {column}")
    for column in (
        "def_interceptions",
        "def_tackles_solo",
        "def_tackles",
        "def_tackle_assists",
    ):
        canonical[column] = _nonnegative_integer_series(canonical[column], column)
    sacks = pd.to_numeric(canonical["def_sacks"], errors="coerce")
    if sacks.isna().any() or not np.isfinite(sacks).all() or (sacks < 0).any():
        raise NFLDefensiveLabelContractError("published def_sacks must be nonnegative")
    if not np.isclose((sacks * 2) % 1, 0).all():
        raise NFLDefensiveLabelContractError("published def_sacks must use half-sack increments")
    canonical["def_sacks"] = sacks.astype(float)
    canonical["team"] = canonical["team"].astype(str).str.upper()
    canonical["player_id"] = canonical["player_id"].astype(str)
    canonical["position_group"] = canonical["position_group"].astype(str).str.upper()
    if canonical.duplicated(list(_IDENTITY_COLUMNS)).any():
        raise NFLDefensiveLabelContractError(
            "published defensive stats have duplicate player-week-team rows"
        )
    return canonical.sort_values(list(_IDENTITY_COLUMNS)).reset_index(drop=True)


def _require_columns(frame: pd.DataFrame, required: set[str], label: str) -> None:
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLDefensiveLabelContractError(f"{label} missing columns: {', '.join(missing)}")


def _integer_series(series: pd.Series, label: str) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    if numeric.isna().any() or not np.isfinite(numeric).all() or not (numeric % 1 == 0).all():
        raise NFLDefensiveLabelContractError(f"{label} must contain finite integers")
    return numeric.astype(int)


def _nonnegative_integer_series(series: pd.Series, label: str) -> pd.Series:
    numeric = _integer_series(series, label)
    if (numeric < 0).any():
        raise NFLDefensiveLabelContractError(f"{label} must be nonnegative")
    return numeric


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
