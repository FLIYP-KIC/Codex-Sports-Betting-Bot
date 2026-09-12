from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd
from scipy.stats import nbinom, poisson

from nfl_betting_bot.defensive_labels import (
    NFL_DEFENSIVE_LABEL_VERSION,
    NFL_DEFENSIVE_MARKETS,
    build_nfl_defensive_pbp_labels,
)
from nfl_betting_bot.identity import canonical_team_key


NFL_DEFENSIVE_OPPORTUNITY_LABEL_VERSION = "nfl-defensive-opportunity-label-v0.1.0"
NFL_DEFENSIVE_OPPORTUNITY_MODEL_VERSION = "nfl-defensive-opportunity-baseline-v0.1.0"
NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE = "zero_stake_shadow"
NFL_DEFENSIVE_OPPORTUNITY_EVIDENCE_KINDS = ("synthetic_fixture", "real_nflverse")

DEFENSIVE_TARGETS = tuple(NFL_DEFENSIVE_MARKETS.values())
DEFENSIVE_POSITION_GROUPS = ("DB", "DL", "LB")
_POSITION_GROUP = {
    "CB": "DB",
    "DB": "DB",
    "FS": "DB",
    "S": "DB",
    "SAF": "DB",
    "SS": "DB",
    "DE": "DL",
    "DL": "DL",
    "DT": "DL",
    "NT": "DL",
    "ILB": "LB",
    "LB": "LB",
    "MLB": "LB",
    "OLB": "LB",
}
_SCHEDULE_COLUMNS = {
    "game_id",
    "season",
    "game_type",
    "week",
    "gameday",
    "away_team",
    "home_team",
}
_ROSTER_COLUMNS = {
    "season",
    "team",
    "position",
    "status",
    "full_name",
    "gsis_id",
    "pfr_id",
    "week",
    "game_type",
}
_PLAYER_COLUMNS = {"gsis_id", "display_name", "pfr_id", "position_group"}
_SNAP_COLUMNS = {
    "game_id",
    "season",
    "game_type",
    "week",
    "pfr_player_id",
    "position",
    "team",
    "defense_snaps",
    "defense_pct",
}
_PBP_IDENTITY_COLUMNS = {"game_id", "season", "week", "season_type"}
_QUARANTINE_COLUMNS = (
    "source",
    "reason",
    "season",
    "week",
    "game_type",
    "team",
    "game_id",
    "provider_player_id",
)
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")


class NFLDefensiveOpportunityContractError(ValueError):
    """Raised when defensive-opportunity evidence violates its contract."""


@dataclass(frozen=True)
class NFLDefensiveOpportunityConfig:
    test_seasons: tuple[int, ...]
    minimum_train_rows: int = 1_000
    minimum_train_position_rows: int = 250
    minimum_test_rows: int = 500
    prior_games: float = 8.0
    rate_prior_snaps: float = 300.0
    maximum_active_brier: float = 0.25
    maximum_primary_role_brier: float = 0.25
    minimum_prediction_availability: float = 0.95
    minimum_interval_80_coverage: float = 0.65
    maximum_snap_interval_80_coverage: float = 0.95
    maximum_identity_quarantine_rate: float = 0.02

    def __post_init__(self) -> None:
        if not self.test_seasons or tuple(sorted(set(self.test_seasons))) != self.test_seasons:
            raise ValueError("test_seasons must be non-empty, unique, and sorted")
        if min(
            self.minimum_train_rows,
            self.minimum_train_position_rows,
            self.minimum_test_rows,
        ) < 1:
            raise ValueError("defensive-opportunity sample minimums must be positive")
        if self.prior_games <= 0 or self.rate_prior_snaps <= 0:
            raise ValueError("defensive-opportunity prior strengths must be positive")
        for name in (
            "maximum_active_brier",
            "maximum_primary_role_brier",
            "minimum_prediction_availability",
            "minimum_interval_80_coverage",
            "maximum_snap_interval_80_coverage",
            "maximum_identity_quarantine_rate",
        ):
            if not 0 <= float(getattr(self, name)) <= 1:
                raise ValueError(f"{name} must be between zero and one")
        if self.minimum_interval_80_coverage > self.maximum_snap_interval_80_coverage:
            raise ValueError("defensive snap interval coverage bounds are invalid")


@dataclass(frozen=True)
class NFLDefensiveOpportunityLabels:
    player_labels: pd.DataFrame
    quarantines: pd.DataFrame
    input_hashes: dict[str, str]


@dataclass(frozen=True)
class NFLDefensiveOpportunityEvaluation:
    player_labels: pd.DataFrame
    quarantines: pd.DataFrame
    player_predictions: pd.DataFrame
    metrics: dict[str, Any]
    split_manifest: dict[str, Any]
    input_hashes: dict[str, str]
    evidence_kind: str
    source_commit: str


@dataclass(frozen=True)
class NFLDefensiveOpportunityArtifactFiles:
    output_dir: str
    files: dict[str, str]
    hashes: dict[str, str]


def build_nfl_defensive_opportunity_labels(
    schedules: pd.DataFrame,
    weekly_rosters: pd.DataFrame,
    players: pd.DataFrame,
    snap_counts: pd.DataFrame,
    pbp: pd.DataFrame,
) -> NFLDefensiveOpportunityLabels:
    """Build complete defender candidate rows from local nflverse inputs."""

    _require_columns(schedules, _SCHEDULE_COLUMNS, "schedules")
    _require_columns(weekly_rosters, _ROSTER_COLUMNS, "weekly rosters")
    _require_columns(players, _PLAYER_COLUMNS, "players")
    _require_columns(snap_counts, _SNAP_COLUMNS, "snap counts")
    _require_columns(pbp, _PBP_IDENTITY_COLUMNS, "play-by-play")
    defensive_label_frame = build_nfl_defensive_pbp_labels(pbp)
    input_hashes = {
        "schedules": _frame_sha256(schedules[list(sorted(_SCHEDULE_COLUMNS))]),
        "weekly_rosters": _frame_sha256(weekly_rosters[list(sorted(_ROSTER_COLUMNS))]),
        "players": _frame_sha256(players[list(sorted(_PLAYER_COLUMNS))]),
        "snap_counts": _frame_sha256(snap_counts[list(sorted(_SNAP_COLUMNS))]),
        "pbp_defensive_labels": _frame_sha256(defensive_label_frame),
    }

    quarantines: list[dict[str, Any]] = []
    games, team_games = _normalize_schedules(schedules, pbp)
    known_players, defender_players, pfr_players, ambiguous_pfr = _normalize_players(players)
    roster = _normalize_rosters(
        weekly_rosters,
        known_players=known_players,
        team_games=team_games,
        quarantines=quarantines,
    )
    _remove_cross_team_roster_duplicates(roster, quarantines)
    snaps = _normalize_snaps(
        snap_counts,
        games=games,
        pfr_players=pfr_players,
        ambiguous_pfr=ambiguous_pfr,
        quarantines=quarantines,
    )
    defensive_stats = _normalize_defensive_stats(
        defensive_label_frame,
        team_games=team_games,
        defender_players=defender_players,
        quarantines=quarantines,
    )

    roster_keys = set(roster)
    for source, records in (("snap_counts", snaps), ("defensive_labels", defensive_stats)):
        for key in sorted(set(records) - roster_keys):
            season, week, game_type, team, game_id, player_id = key
            quarantines.append(
                _quarantine(
                    source,
                    "defender_game_missing_from_weekly_roster",
                    season=season,
                    week=week,
                    game_type=game_type,
                    team=team,
                    game_id=game_id,
                    player_id=player_id,
                )
            )
            records.pop(key)

    snap_team_games = {key[:5] for key in snaps}
    eligible_team_games = {
        (game["season"], game["week"], game["game_type"], team, game_id)
        for game_id, game in games.items()
        for team in (game["home_team"], game["away_team"])
        if (game["season"], game["week"], game["game_type"], team, game_id)
        in snap_team_games
    }
    inconsistent_player_games: set[tuple[int, int, str, str, str, str]] = set()
    for key, stats in defensive_stats.items():
        snap = snaps.get(key)
        if sum(float(stats[target]) for target in DEFENSIVE_TARGETS) <= 0:
            continue
        if snap is not None and float(snap["defense_snaps"]) > 0:
            continue
        season, week, game_type, team, game_id, player_id = key
        quarantines.append(
            _quarantine(
                "defensive_opportunity_join",
                "positive_defensive_stat_without_defensive_snap",
                season=season,
                week=week,
                game_type=game_type,
                team=team,
                game_id=game_id,
                player_id=player_id,
            )
        )
        inconsistent_player_games.add(key)
    rows: list[dict[str, Any]] = []
    for key, roster_row in sorted(roster.items()):
        season, week, game_type, team, game_id, player_id = key
        if key[:5] not in eligible_team_games or key in inconsistent_player_games:
            continue
        game = games[game_id]
        snap = snaps.get(key)
        stats = defensive_stats.get(key, {target: 0.0 for target in DEFENSIVE_TARGETS})
        defense_snaps = float(snap["defense_snaps"]) if snap is not None else 0.0
        defense_pct = float(snap["defense_pct"]) if snap is not None else 0.0
        opponent = game["away_team"] if team == game["home_team"] else game["home_team"]
        rows.append(
            {
                "label_version": NFL_DEFENSIVE_OPPORTUNITY_LABEL_VERSION,
                "source_defensive_label_version": NFL_DEFENSIVE_LABEL_VERSION,
                "canonical_event_id": f"nfl:nflverse:{game_id}",
                "nflverse_game_id": game_id,
                "canonical_player_id": f"nfl:player:{player_id}",
                "nflverse_player_id": player_id,
                "player_name": roster_row["full_name"],
                "season": season,
                "week": week,
                "season_type": game_type,
                "game_date": game["game_date"],
                "team": team,
                "opponent": opponent,
                "position_group": roster_row["position_group"],
                "roster_status": roster_row["status"],
                "label_active": float(defense_snaps > 0),
                "label_primary_role": float(defense_pct >= 0.50),
                "defense_snaps": defense_snaps,
                "defense_snap_pct": defense_pct,
                **{target: float(stats[target]) for target in DEFENSIVE_TARGETS},
                "source_snap_counts_present": snap is not None,
                "source_defensive_stat_present": key in defensive_stats,
                "operating_mode": NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE,
                "stake_units": 0.0,
            }
        )
    if not rows:
        raise NFLDefensiveOpportunityContractError("no complete defender-game labels were produced")
    player_labels = _canonical_labels(pd.DataFrame(rows))
    quarantine_frame = pd.DataFrame(quarantines, columns=_QUARANTINE_COLUMNS)
    if not quarantine_frame.empty:
        quarantine_frame = quarantine_frame.sort_values(list(_QUARANTINE_COLUMNS)).reset_index(
            drop=True
        )
    return NFLDefensiveOpportunityLabels(
        player_labels=player_labels,
        quarantines=quarantine_frame,
        input_hashes=input_hashes,
    )


def run_nfl_defensive_opportunity_evaluation(
    labels: NFLDefensiveOpportunityLabels,
    *,
    config: NFLDefensiveOpportunityConfig,
    evidence_kind: str,
    source_commit: str,
) -> NFLDefensiveOpportunityEvaluation:
    """Fit expanding-season defensive opportunity baselines."""

    if evidence_kind not in NFL_DEFENSIVE_OPPORTUNITY_EVIDENCE_KINDS:
        raise NFLDefensiveOpportunityContractError(
            "evidence_kind must be one of: "
            + ", ".join(NFL_DEFENSIVE_OPPORTUNITY_EVIDENCE_KINDS)
        )
    if not _COMMIT_PATTERN.fullmatch(source_commit):
        raise NFLDefensiveOpportunityContractError("source_commit must be a 40-character commit")
    if set(labels.input_hashes) != {
        "schedules",
        "weekly_rosters",
        "players",
        "snap_counts",
        "pbp_defensive_labels",
    } or not all(_HASH_PATTERN.fullmatch(value) for value in labels.input_hashes.values()):
        raise NFLDefensiveOpportunityContractError("source frame hashes are incomplete or invalid")
    if tuple(labels.quarantines.columns) != _QUARANTINE_COLUMNS:
        raise NFLDefensiveOpportunityContractError("quarantine schema differs from contract")

    player_labels = _canonical_labels(labels.player_labels)
    predictions: list[pd.DataFrame] = []
    folds: list[dict[str, Any]] = []
    for test_season in config.test_seasons:
        train = player_labels[player_labels["season"] < test_season].copy()
        test = player_labels[player_labels["season"] == test_season].copy()
        if len(train) < config.minimum_train_rows or len(test) < config.minimum_test_rows:
            raise NFLDefensiveOpportunityContractError(
                f"test season {test_season} lacks required chronological rows"
            )
        if int(train["season"].max()) >= test_season:
            raise NFLDefensiveOpportunityContractError("training partition reaches test season")
        if pd.Timestamp(train["game_date"].max()) >= pd.Timestamp(test["game_date"].min()):
            raise NFLDefensiveOpportunityContractError(
                "training dates reach or exceed test partition"
            )
        fold_id = f"season-test-{test_season}"
        predictions.append(_predict_fold(train, test, fold_id=fold_id, config=config))
        folds.append(
            {
                "fold_id": fold_id,
                "test_season": test_season,
                "train_seasons": sorted(int(value) for value in train["season"].unique()),
                "train_date_max": pd.Timestamp(train["game_date"].max()).isoformat(),
                "test_date_min": pd.Timestamp(test["game_date"].min()).isoformat(),
                "train_rows": len(train),
                "test_rows": len(test),
                "train_sha256": defensive_opportunity_frame_sha256(train),
                "test_sha256": defensive_opportunity_frame_sha256(test),
                "test_outcomes_used_for_fit": False,
            }
        )
    prediction_frame = pd.concat(predictions, ignore_index=True).sort_values(
        ["test_season", "game_date", "nflverse_game_id", "canonical_player_id"]
    ).reset_index(drop=True)
    split_manifest = {
        "schema_version": 1,
        "model_version": NFL_DEFENSIVE_OPPORTUNITY_MODEL_VERSION,
        "config": _config_payload(config),
        "folds": folds,
        "player_labels_sha256": defensive_opportunity_frame_sha256(player_labels),
    }
    metrics = _evaluation_metrics(
        prediction_frame,
        labels.quarantines,
        config=config,
        evidence_kind=evidence_kind,
    )
    metrics["input_provenance"] = {
        "label_version": NFL_DEFENSIVE_OPPORTUNITY_LABEL_VERSION,
        "model_version": NFL_DEFENSIVE_OPPORTUNITY_MODEL_VERSION,
        "player_labels_sha256": split_manifest["player_labels_sha256"],
        "player_predictions_sha256": defensive_opportunity_frame_sha256(prediction_frame),
        "split_manifest_sha256": defensive_opportunity_json_sha256(split_manifest),
        "source_frames": dict(sorted(labels.input_hashes.items())),
        "sportsbook_prices_used": False,
    }
    metrics["promotion"] = {
        "eligible": False,
        "decision": "do_not_promote",
        "stake_units": 0,
        "blockers": [
            "this artifact validates a defensive opportunity baseline only",
            "Phase 5.2 does not yet generate coupled defensive player draws",
            "defensive pricing and prospective timestamp-matched validation are incomplete",
        ],
    }
    return NFLDefensiveOpportunityEvaluation(
        player_labels=player_labels,
        quarantines=labels.quarantines.copy(),
        player_predictions=prediction_frame,
        metrics=metrics,
        split_manifest=split_manifest,
        input_hashes=dict(labels.input_hashes),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )


def save_nfl_defensive_opportunity_artifacts(
    result: NFLDefensiveOpportunityEvaluation,
    output_dir: Path,
) -> NFLDefensiveOpportunityArtifactFiles:
    """Write create-once research artifacts and exact provenance."""

    if output_dir.exists():
        raise NFLDefensiveOpportunityContractError(
            f"output directory already exists: {output_dir}"
        )
    output_dir.mkdir(parents=True)
    paths = {
        "player_labels.csv": output_dir / "player_labels.csv",
        "player_predictions.csv": output_dir / "player_predictions.csv",
        "quarantines.csv": output_dir / "quarantines.csv",
        "metrics.json": output_dir / "metrics.json",
        "split_manifest.json": output_dir / "split_manifest.json",
    }
    result.player_labels.to_csv(paths["player_labels.csv"], index=False, lineterminator="\n")
    result.player_predictions.to_csv(
        paths["player_predictions.csv"], index=False, lineterminator="\n"
    )
    result.quarantines.to_csv(paths["quarantines.csv"], index=False, lineterminator="\n")
    _write_json(paths["metrics.json"], result.metrics)
    _write_json(paths["split_manifest.json"], result.split_manifest)
    hashes = {name: _file_sha256(path) for name, path in paths.items()}
    provenance = {
        "schema_version": 1,
        "label_version": NFL_DEFENSIVE_OPPORTUNITY_LABEL_VERSION,
        "source_defensive_label_version": NFL_DEFENSIVE_LABEL_VERSION,
        "model_version": NFL_DEFENSIVE_OPPORTUNITY_MODEL_VERSION,
        "evidence_kind": result.evidence_kind,
        "source_commit": result.source_commit,
        "operating_mode": NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "sportsbook_prices_used": False,
        "serialized_model_written": False,
        "source_frame_hashes": dict(sorted(result.input_hashes.items())),
        "files": {name: {"sha256": digest} for name, digest in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLDefensiveOpportunityArtifactFiles(
        output_dir=str(output_dir),
        files={
            **{name: str(path) for name, path in paths.items()},
            "provenance.json": str(provenance_path),
        },
        hashes=dict(sorted(hashes.items())),
    )


def defensive_opportunity_frame_sha256(frame: pd.DataFrame) -> str:
    return _frame_sha256(frame)


def defensive_opportunity_json_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _normalize_schedules(
    schedules: pd.DataFrame,
    pbp: pd.DataFrame,
) -> tuple[dict[str, dict[str, Any]], dict[tuple[int, int, str, str], list[str]]]:
    pbp_game_ids = set(pbp["game_id"].dropna().astype(str))
    frame = schedules[
        (schedules["game_type"].astype(str) == "REG")
        & schedules["game_id"].astype(str).isin(pbp_game_ids)
    ].copy()
    if frame.empty:
        raise NFLDefensiveOpportunityContractError(
            "schedules and play-by-play have no complete regular-season games"
        )
    frame["season"] = _integer_series(frame["season"], "schedules.season")
    frame["week"] = _integer_series(frame["week"], "schedules.week")
    frame["gameday"] = pd.to_datetime(frame["gameday"], utc=True, errors="raise")
    if frame["game_id"].duplicated().any():
        raise NFLDefensiveOpportunityContractError("schedule game_id values must be unique")
    games: dict[str, dict[str, Any]] = {}
    team_games: dict[tuple[int, int, str, str], list[str]] = {}
    for row in frame.itertuples(index=False):
        home = _team(row.home_team)
        away = _team(row.away_team)
        game_id = str(row.game_id)
        games[game_id] = {
            "season": int(row.season),
            "week": int(row.week),
            "game_type": str(row.game_type),
            "game_date": pd.Timestamp(row.gameday),
            "home_team": home,
            "away_team": away,
        }
        for team in (home, away):
            team_games.setdefault((int(row.season), int(row.week), str(row.game_type), team), []).append(
                game_id
            )
    return games, team_games


def _normalize_players(
    players: pd.DataFrame,
) -> tuple[set[str], set[str], dict[str, str], set[str]]:
    frame = players[players["gsis_id"].notna()].copy()
    frame["gsis_id"] = frame["gsis_id"].astype(str).str.strip()
    if frame["gsis_id"].eq("").any():
        raise NFLDefensiveOpportunityContractError("players contains an empty gsis_id")
    if frame.groupby("gsis_id")["display_name"].nunique(dropna=False).gt(1).any():
        raise NFLDefensiveOpportunityContractError("players contains conflicting GSIS identities")
    pfr = frame[frame["pfr_id"].notna()].copy()
    pfr["pfr_id"] = pfr["pfr_id"].astype(str).str.strip()
    groups = pfr.groupby("pfr_id")["gsis_id"].agg(lambda values: sorted(set(values)))
    ambiguous = {str(key) for key, values in groups.items() if len(values) != 1}
    mapping = {
        str(key): str(values[0])
        for key, values in groups.items()
        if len(values) == 1 and str(key)
    }
    defender_players = set(
        frame.loc[
            frame["position_group"].map(_position_group).isin(DEFENSIVE_POSITION_GROUPS),
            "gsis_id",
        ]
    )
    return set(frame["gsis_id"]), defender_players, mapping, ambiguous


def _normalize_rosters(
    weekly_rosters: pd.DataFrame,
    *,
    known_players: set[str],
    team_games: dict[tuple[int, int, str, str], list[str]],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, Any]]:
    frame = weekly_rosters[weekly_rosters["game_type"].astype(str) == "REG"].copy()
    frame["season"] = _integer_series(frame["season"], "weekly_rosters.season")
    frame["week"] = _integer_series(frame["week"], "weekly_rosters.week")
    frame["position_group"] = frame["position"].map(_position_group)
    frame = frame[frame["position_group"].isin(DEFENSIVE_POSITION_GROUPS)].copy()
    frame["team"] = frame["team"].map(_team)
    frame["gsis_id"] = frame["gsis_id"].fillna("").astype(str).str.strip()
    key_columns = ["season", "week", "game_type", "team", "gsis_id"]
    conflicts = {
        tuple(key)
        for key, group in frame.groupby(key_columns, dropna=False)
        if len(group[["position_group", "status", "full_name"]].drop_duplicates()) > 1
    }
    records: dict[tuple[int, int, str, str, str, str], dict[str, Any]] = {}
    for row in frame.drop_duplicates(key_columns).itertuples(index=False):
        base = (int(row.season), int(row.week), str(row.game_type), str(row.team), str(row.gsis_id))
        if base in conflicts:
            quarantines.append(
                _quarantine(
                    "weekly_rosters",
                    "conflicting_duplicate_player_week",
                    season=row.season,
                    week=row.week,
                    game_type=row.game_type,
                    team=row.team,
                    player_id=row.gsis_id,
                )
            )
            continue
        if not row.gsis_id or row.gsis_id not in known_players:
            quarantines.append(
                _quarantine(
                    "weekly_rosters",
                    "missing_or_unknown_gsis_identity",
                    season=row.season,
                    week=row.week,
                    game_type=row.game_type,
                    team=row.team,
                    player_id=row.gsis_id,
                )
            )
            continue
        game_ids = team_games.get((int(row.season), int(row.week), str(row.game_type), row.team), [])
        if not game_ids:
            continue
        if len(game_ids) != 1:
            quarantines.append(
                _quarantine(
                    "weekly_rosters",
                    "missing_or_ambiguous_team_game",
                    season=row.season,
                    week=row.week,
                    game_type=row.game_type,
                    team=row.team,
                    player_id=row.gsis_id,
                )
            )
            continue
        key = (*base[:4], game_ids[0], base[4])
        records[key] = {
            "position_group": row.position_group,
            "status": str(row.status),
            "full_name": str(row.full_name),
        }
    return records


def _remove_cross_team_roster_duplicates(
    roster: dict[tuple[int, int, str, str, str, str], dict[str, Any]],
    quarantines: list[dict[str, Any]],
) -> None:
    player_games: dict[tuple[str, str], list[tuple[int, int, str, str, str, str]]] = {}
    for key in roster:
        player_games.setdefault((key[4], key[5]), []).append(key)
    for keys in player_games.values():
        if len(keys) < 2:
            continue
        for key in keys:
            season, week, game_type, team, game_id, player_id = key
            quarantines.append(
                _quarantine(
                    "weekly_rosters",
                    "ambiguous_player_team_for_game",
                    season=season,
                    week=week,
                    game_type=game_type,
                    team=team,
                    game_id=game_id,
                    player_id=player_id,
                )
            )
            roster.pop(key)


def _normalize_snaps(
    snap_counts: pd.DataFrame,
    *,
    games: dict[str, dict[str, Any]],
    pfr_players: dict[str, str],
    ambiguous_pfr: set[str],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, float]]:
    frame = snap_counts[snap_counts["game_type"].astype(str) == "REG"].copy()
    frame["position_group"] = frame["position"].map(_position_group)
    frame = frame[frame["position_group"].isin(DEFENSIVE_POSITION_GROUPS)].copy()
    frame["defense_snaps"] = _nonnegative_numeric(frame["defense_snaps"], "snap_counts.defense_snaps")
    frame["defense_pct"] = _nonnegative_numeric(frame["defense_pct"], "snap_counts.defense_pct")
    if (frame["defense_pct"] > 1).any():
        raise NFLDefensiveOpportunityContractError("snap_counts.defense_pct must not exceed one")
    duplicates = set(
        frame.loc[
            frame.duplicated(["game_id", "team", "pfr_player_id"], keep=False),
            ["game_id", "team", "pfr_player_id"],
        ].itertuples(index=False, name=None)
    )
    records: dict[tuple[int, int, str, str, str, str], dict[str, float]] = {}
    seen: set[tuple[str, str, str]] = set()
    for row in frame.itertuples(index=False):
        game_id = str(row.game_id)
        if game_id not in games:
            continue
        team = _team(row.team)
        pfr_id = _identifier(row.pfr_player_id)
        identity = (game_id, team, pfr_id)
        game = games[game_id]
        reason: str | None = None
        if identity in duplicates:
            reason = "duplicate_player_game"
        elif pfr_id in ambiguous_pfr:
            reason = "ambiguous_pfr_identity"
        elif not pfr_id or pfr_id not in pfr_players:
            reason = "missing_pfr_identity_mapping"
        elif (
            team not in {game["home_team"], game["away_team"]}
            or int(row.season) != game["season"]
            or int(row.week) != game["week"]
            or str(row.game_type) != game["game_type"]
        ):
            reason = "missing_or_inconsistent_game_identity"
        if reason is not None:
            if identity not in seen:
                quarantines.append(
                    _quarantine(
                        "snap_counts",
                        reason,
                        season=row.season,
                        week=row.week,
                        game_type=row.game_type,
                        team=team,
                        game_id=game_id,
                        player_id=pfr_id,
                    )
                )
                seen.add(identity)
            continue
        key = (game["season"], game["week"], game["game_type"], team, game_id, pfr_players[pfr_id])
        records[key] = {
            "defense_snaps": float(row.defense_snaps),
            "defense_pct": float(row.defense_pct),
        }
    return records


def _normalize_defensive_stats(
    labels: pd.DataFrame,
    *,
    team_games: dict[tuple[int, int, str, str], list[str]],
    defender_players: set[str],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, float]]:
    frame = labels[labels["season_type"].astype(str) == "REG"].copy()
    frame = frame[frame["player_id"].astype(str).isin(defender_players)].copy()
    records: dict[tuple[int, int, str, str, str, str], dict[str, float]] = {}
    for row in frame.itertuples(index=False):
        season = int(row.season)
        week = int(row.week)
        game_type = str(row.season_type)
        team = _team(row.team)
        player_id = _identifier(row.player_id)
        game_ids = team_games.get((season, week, game_type, team), [])
        if len(game_ids) != 1 or not player_id:
            quarantines.append(
                _quarantine(
                    "defensive_labels",
                    "missing_identity_or_ambiguous_team_game",
                    season=season,
                    week=week,
                    game_type=game_type,
                    team=team,
                    player_id=player_id,
                )
            )
            continue
        key = (season, week, game_type, team, game_ids[0], player_id)
        if key in records:
            raise NFLDefensiveOpportunityContractError("duplicate defensive player-game label")
        records[key] = {target: float(getattr(row, target)) for target in DEFENSIVE_TARGETS}
    return records


def _canonical_labels(frame: pd.DataFrame) -> pd.DataFrame:
    required = {
        "label_version",
        "source_defensive_label_version",
        "canonical_event_id",
        "nflverse_game_id",
        "canonical_player_id",
        "nflverse_player_id",
        "season",
        "week",
        "game_date",
        "team",
        "position_group",
        "label_active",
        "label_primary_role",
        "defense_snaps",
        "defense_snap_pct",
        "operating_mode",
        "stake_units",
        *DEFENSIVE_TARGETS,
    }
    _require_columns(frame, required, "defensive opportunity labels")
    canonical = frame.copy()
    canonical["game_date"] = pd.to_datetime(canonical["game_date"], utc=True, errors="raise")
    canonical["season"] = _integer_series(canonical["season"], "labels.season")
    canonical["week"] = _integer_series(canonical["week"], "labels.week")
    if canonical.duplicated(["canonical_event_id", "canonical_player_id"]).any():
        raise NFLDefensiveOpportunityContractError("duplicate canonical player-game labels")
    if set(canonical["label_version"].astype(str)) != {NFL_DEFENSIVE_OPPORTUNITY_LABEL_VERSION}:
        raise NFLDefensiveOpportunityContractError("defensive opportunity label version mismatch")
    if set(canonical["source_defensive_label_version"].astype(str)) != {NFL_DEFENSIVE_LABEL_VERSION}:
        raise NFLDefensiveOpportunityContractError("source defensive label version mismatch")
    if set(canonical["position_group"].astype(str)) - set(DEFENSIVE_POSITION_GROUPS):
        raise NFLDefensiveOpportunityContractError("unsupported defensive position group")
    expected_events = "nfl:nflverse:" + canonical["nflverse_game_id"].astype(str)
    expected_players = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if (canonical["canonical_event_id"].astype(str) != expected_events).any():
        raise NFLDefensiveOpportunityContractError("canonical event identity disagrees with nflverse")
    if (canonical["canonical_player_id"].astype(str) != expected_players).any():
        raise NFLDefensiveOpportunityContractError("canonical player identity disagrees with nflverse")
    for column in ("label_active", "label_primary_role"):
        canonical[column] = pd.to_numeric(canonical[column], errors="raise")
        if not canonical[column].isin([0.0, 1.0]).all():
            raise NFLDefensiveOpportunityContractError(f"{column} must be binary")
    for column in ("defense_snaps", "defense_snap_pct", *DEFENSIVE_TARGETS):
        canonical[column] = _nonnegative_numeric(canonical[column], f"labels.{column}")
    if (canonical["defense_snap_pct"] > 1).any():
        raise NFLDefensiveOpportunityContractError("defense snap percentages must not exceed one")
    if set(canonical["operating_mode"].astype(str)) != {NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE}:
        raise NFLDefensiveOpportunityContractError("labels escaped zero-stake mode")
    stakes = pd.to_numeric(canonical["stake_units"], errors="coerce").to_numpy(float)
    if not np.isfinite(stakes).all() or not np.allclose(stakes, 0):
        raise NFLDefensiveOpportunityContractError("labels contain a nonzero or invalid stake")
    return canonical.sort_values(
        ["game_date", "nflverse_game_id", "team", "position_group", "canonical_player_id"]
    ).reset_index(drop=True)


def _predict_fold(
    train: pd.DataFrame,
    test: pd.DataFrame,
    *,
    fold_id: str,
    config: NFLDefensiveOpportunityConfig,
) -> pd.DataFrame:
    predictions = test.copy()
    predictions.insert(0, "fold_id", fold_id)
    predictions.insert(1, "test_season", predictions["season"].astype(int))
    predictions["training_season_max"] = int(train["season"].max())
    active = _binary_hierarchy(train, "label_active", config=config)
    primary = _binary_hierarchy(train, "label_primary_role", config=config)
    predictions["p_active"] = [active(row) for _, row in predictions.iterrows()]
    predictions["p_primary_role"] = [primary(row) for _, row in predictions.iterrows()]

    snap_model = _count_hierarchy(train, "defense_snaps", config=config)
    snap_values = [snap_model(row) for _, row in predictions.iterrows()]
    _assign_distribution(predictions, "pred_defense_snaps", snap_values)
    share_model = _bounded_hierarchy(train, "defense_snap_pct", config=config)
    predictions["pred_defense_snap_pct_mean"] = [share_model(row) for _, row in predictions.iterrows()]
    for target in DEFENSIVE_TARGETS:
        count_model = _count_hierarchy(train, target, config=config)
        values = [count_model(row) for _, row in predictions.iterrows()]
        _assign_distribution(predictions, f"pred_{target}", values)
        rate_model = _rate_hierarchy(train, target, config=config)
        predictions[f"pred_{target}_per_defense_snap"] = [
            rate_model(row) for _, row in predictions.iterrows()
        ]
    predictions["operating_mode"] = NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE
    predictions["stake_units"] = 0.0
    return predictions


def _binary_hierarchy(train: pd.DataFrame, target: str, *, config: NFLDefensiveOpportunityConfig):
    overall = (float(train[target].sum()) + 1.0) / (len(train) + 2.0)
    positions = train.groupby("position_group")[target].agg(["sum", "count"])
    players = train.groupby("canonical_player_id")[target].agg(["sum", "count"])

    def predict(row: pd.Series) -> float:
        position = row["position_group"]
        if position not in positions.index:
            return math.nan
        group = positions.loc[position]
        if int(group["count"]) < config.minimum_train_position_rows:
            return math.nan
        group_rate = (float(group["sum"]) + 2.0 * overall) / (float(group["count"]) + 2.0)
        player_id = row["canonical_player_id"]
        if player_id not in players.index:
            return group_rate
        player = players.loc[player_id]
        return (float(player["sum"]) + config.prior_games * group_rate) / (
            float(player["count"]) + config.prior_games
        )

    return predict


def _count_hierarchy(train: pd.DataFrame, target: str, *, config: NFLDefensiveOpportunityConfig):
    positions = train.groupby("position_group")[target].agg(
        count="count", total="sum", second=lambda values: float(np.square(values).sum())
    )
    players = train.groupby("canonical_player_id")[target].agg(
        count="count", total="sum", second=lambda values: float(np.square(values).sum())
    )

    def predict(row: pd.Series) -> tuple[float, float, float, float, float]:
        position = row["position_group"]
        if position not in positions.index:
            return (math.nan,) * 5
        group = positions.loc[position]
        if int(group["count"]) < config.minimum_train_position_rows:
            return (math.nan,) * 5
        group_mean = float(group["total"]) / float(group["count"])
        group_second = float(group["second"]) / float(group["count"])
        player_id = row["canonical_player_id"]
        if player_id in players.index:
            player = players.loc[player_id]
            denominator = float(player["count"]) + config.prior_games
            mean = (float(player["total"]) + config.prior_games * group_mean) / denominator
            second = (float(player["second"]) + config.prior_games * group_second) / denominator
        else:
            mean = group_mean
            second = group_second
        variance = max(second - mean * mean, mean, 0.0)
        q10, q50, q90 = _count_quantiles(mean, variance)
        return mean, variance, q10, q50, q90

    return predict


def _bounded_hierarchy(train: pd.DataFrame, target: str, *, config: NFLDefensiveOpportunityConfig):
    positions = train.groupby("position_group")[target].agg(["sum", "count"])
    players = train.groupby("canonical_player_id")[target].agg(["sum", "count"])

    def predict(row: pd.Series) -> float:
        position = row["position_group"]
        if position not in positions.index:
            return math.nan
        group = positions.loc[position]
        if int(group["count"]) < config.minimum_train_position_rows:
            return math.nan
        group_mean = float(group["sum"]) / float(group["count"])
        player_id = row["canonical_player_id"]
        if player_id not in players.index:
            return group_mean
        player = players.loc[player_id]
        return min(
            1.0,
            max(
                0.0,
                (float(player["sum"]) + config.prior_games * group_mean)
                / (float(player["count"]) + config.prior_games),
            ),
        )

    return predict


def _rate_hierarchy(train: pd.DataFrame, target: str, *, config: NFLDefensiveOpportunityConfig):
    positions = train.groupby("position_group")[[target, "defense_snaps"]].sum()
    players = train.groupby("canonical_player_id")[[target, "defense_snaps"]].sum()

    def predict(row: pd.Series) -> float:
        position = row["position_group"]
        if position not in positions.index:
            return math.nan
        group = positions.loc[position]
        group_rate = float(group[target]) / max(float(group["defense_snaps"]), 1.0)
        player_id = row["canonical_player_id"]
        if player_id not in players.index:
            return group_rate
        player = players.loc[player_id]
        return (float(player[target]) + config.rate_prior_snaps * group_rate) / (
            float(player["defense_snaps"]) + config.rate_prior_snaps
        )

    return predict


def _assign_distribution(
    frame: pd.DataFrame,
    prefix: str,
    values: list[tuple[float, float, float, float, float]],
) -> None:
    for index, suffix in enumerate(("mean", "variance", "q10", "q50", "q90")):
        frame[f"{prefix}_{suffix}"] = [value[index] for value in values]


def _count_quantiles(mean: float, variance: float) -> tuple[float, float, float]:
    if not math.isfinite(mean) or mean < 0:
        return (math.nan, math.nan, math.nan)
    if mean == 0:
        return (0.0, 0.0, 0.0)
    if variance <= mean + 1e-9:
        values = poisson.ppf((0.10, 0.50, 0.90), mean)
    else:
        probability = mean / variance
        size = mean * mean / (variance - mean)
        values = nbinom.ppf((0.10, 0.50, 0.90), size, probability)
    return tuple(float(value) for value in values)


def _evaluation_metrics(
    predictions: pd.DataFrame,
    quarantines: pd.DataFrame,
    *,
    config: NFLDefensiveOpportunityConfig,
    evidence_kind: str,
) -> dict[str, Any]:
    active = _binary_metrics(predictions, "label_active", "p_active")
    primary = _binary_metrics(predictions, "label_primary_role", "p_primary_role")
    snap_counts = _count_metrics(predictions, "defense_snaps", "pred_defense_snaps")
    targets = {
        target: _count_metrics(predictions, target, f"pred_{target}")
        for target in DEFENSIVE_TARGETS
    }
    test_seasons = set(int(value) for value in predictions["test_season"].unique())
    if quarantines.empty:
        test_quarantines = quarantines
    else:
        seasons = pd.to_numeric(quarantines["season"], errors="coerce")
        test_quarantines = quarantines[seasons.isin(test_seasons)]
    quarantine_count = len(test_quarantines)
    denominator = len(predictions) + quarantine_count
    quarantine_rate = quarantine_count / denominator if denominator else 1.0
    target_checks = {
        target: {
            "minimum_test_rows": int(metric["rows"]) >= config.minimum_test_rows,
            "prediction_availability": float(metric["availability"])
            >= config.minimum_prediction_availability,
            "minimum_interval_80_coverage": metric["interval_80_coverage"] is not None
            and float(metric["interval_80_coverage"])
            >= config.minimum_interval_80_coverage,
        }
        for target, metric in targets.items()
    }
    overall = {
        "identity_quarantine_rate": quarantine_rate <= config.maximum_identity_quarantine_rate,
        "active_probability_availability": active["availability"]
        >= config.minimum_prediction_availability,
        "active_brier": active["brier"] is not None
        and float(active["brier"]) <= config.maximum_active_brier,
        "primary_role_brier": primary["brier"] is not None
        and float(primary["brier"]) <= config.maximum_primary_role_brier,
        "defense_snap_prediction_availability": snap_counts["availability"]
        >= config.minimum_prediction_availability,
        "defense_snap_interval_80_coverage": snap_counts["interval_80_coverage"] is not None
        and config.minimum_interval_80_coverage
        <= float(snap_counts["interval_80_coverage"])
        <= config.maximum_snap_interval_80_coverage,
        "all_market_target_checks": all(all(values.values()) for values in target_checks.values()),
    }
    subgroups = []
    for dimension in ("test_season", "position_group", "team"):
        for value, group in predictions.groupby(dimension, sort=True):
            subgroups.append(
                {
                    "dimension": dimension,
                    "value": str(value),
                    "rows": len(group),
                    "active": _binary_metrics(group, "label_active", "p_active"),
                    "defense_snaps": _count_metrics(group, "defense_snaps", "pred_defense_snaps"),
                }
            )
    passes = all(overall.values())
    return {
        "schema_version": 1,
        "label_version": NFL_DEFENSIVE_OPPORTUNITY_LABEL_VERSION,
        "source_defensive_label_version": NFL_DEFENSIVE_LABEL_VERSION,
        "model_version": NFL_DEFENSIVE_OPPORTUNITY_MODEL_VERSION,
        "evidence_kind": evidence_kind,
        "operating_mode": NFL_DEFENSIVE_OPPORTUNITY_OPERATING_MODE,
        "stake_units": 0,
        "coverage": {
            "test_player_rows": len(predictions),
            "test_quarantined_rows": quarantine_count,
            "all_season_quarantined_rows": len(quarantines),
            "identity_quarantine_rate": quarantine_rate,
            "quarantine_reasons": (
                test_quarantines["reason"].value_counts().sort_index().to_dict()
                if not test_quarantines.empty
                else {}
            ),
            "position_groups": list(DEFENSIVE_POSITION_GROUPS),
        },
        "error_decomposition": {
            "availability_or_participation": {"active": active, "primary_role": primary},
            "defensive_opportunity": {
                "defense_snaps": snap_counts,
                "defense_snap_share_mae": _mae(
                    predictions["defense_snap_pct"], predictions["pred_defense_snap_pct_mean"]
                ),
            },
            "market_counts": targets,
            "efficiency_rates": {
                target: {
                    "prediction_column": f"pred_{target}_per_defense_snap",
                    "coupling_key": "pred_defense_snaps_mean",
                }
                for target in DEFENSIVE_TARGETS
            },
            "game_environment": {"status": "not_coupled_phase4_dependency_blocked"},
        },
        "subgroups": subgroups,
        "predeclared_gates": _config_payload(config),
        "gate_results": {
            "overall": overall,
            "targets": target_checks,
            "passes_all": passes,
        },
        "phase5_2_dependency": {
            "defensive_opportunity_input_accepted": passes and evidence_kind == "real_nflverse",
            "eligible": False,
            "status": "blocked",
            "blockers": [
                "Phase 4.2 game-environment readiness remains blocked",
                "a separate reviewed Phase 5.2 defensive coupling change is required",
            ],
        },
        "family_readiness": {"defensive": False},
    }


def _binary_metrics(frame: pd.DataFrame, actual: str, prediction: str) -> dict[str, Any]:
    eligible = frame[actual].notna()
    available = eligible & frame[prediction].notna()
    rows = int(eligible.sum())
    if not available.any():
        return {"rows": rows, "predicted_rows": 0, "availability": 0.0, "brier": None}
    truth = frame.loc[available, actual].to_numpy(float)
    probabilities = frame.loc[available, prediction].to_numpy(float)
    return {
        "rows": rows,
        "predicted_rows": int(available.sum()),
        "availability": float(available.sum() / rows) if rows else 0.0,
        "brier": float(np.mean(np.square(probabilities - truth))),
        "actual_rate": float(truth.mean()),
        "predicted_rate": float(probabilities.mean()),
    }


def _count_metrics(frame: pd.DataFrame, actual: str, prefix: str) -> dict[str, Any]:
    eligible = frame[actual].notna()
    available = eligible & frame[f"{prefix}_mean"].notna()
    rows = int(eligible.sum())
    if not available.any():
        return {
            "rows": rows,
            "predicted_rows": 0,
            "availability": 0.0,
            "mae": None,
            "rmse": None,
            "interval_80_coverage": None,
        }
    truth = frame.loc[available, actual].to_numpy(float)
    mean = frame.loc[available, f"{prefix}_mean"].to_numpy(float)
    q10 = frame.loc[available, f"{prefix}_q10"].to_numpy(float)
    q90 = frame.loc[available, f"{prefix}_q90"].to_numpy(float)
    return {
        "rows": rows,
        "predicted_rows": int(available.sum()),
        "availability": float(available.sum() / rows) if rows else 0.0,
        "mae": float(np.mean(np.abs(mean - truth))),
        "rmse": float(np.sqrt(np.mean(np.square(mean - truth)))),
        "interval_80_coverage": float(np.mean((truth >= q10) & (truth <= q90))),
        "actual_mean": float(truth.mean()),
        "predicted_mean": float(mean.mean()),
        "actual_zero_rate": float(np.mean(truth == 0)),
    }


def _mae(actual: pd.Series, predicted: pd.Series) -> float | None:
    available = actual.notna() & predicted.notna()
    if not available.any():
        return None
    return float(np.mean(np.abs(actual[available].to_numpy(float) - predicted[available].to_numpy(float))))


def _position_group(value: object) -> str:
    return _POSITION_GROUP.get(str(value or "").strip().upper(), "")


def _team(value: object) -> str:
    key = canonical_team_key(value)
    if key is None:
        raise NFLDefensiveOpportunityContractError(f"unknown NFL team identity: {value!r}")
    return key.rsplit(":", 1)[1]


def _identifier(value: object) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def _integer_series(values: pd.Series, label: str) -> pd.Series:
    parsed = pd.to_numeric(values, errors="raise")
    if parsed.isna().any() or not np.isfinite(parsed).all() or not np.equal(parsed, np.floor(parsed)).all():
        raise NFLDefensiveOpportunityContractError(f"{label} must contain finite integers")
    return parsed.astype(int)


def _nonnegative_numeric(values: pd.Series, label: str) -> pd.Series:
    try:
        parsed = pd.to_numeric(values, errors="raise").astype(float)
    except (TypeError, ValueError) as exc:
        raise NFLDefensiveOpportunityContractError(f"{label} must be numeric") from exc
    if parsed.isna().any() or not np.isfinite(parsed).all() or (parsed < 0).any():
        raise NFLDefensiveOpportunityContractError(f"{label} must be finite and nonnegative")
    return parsed


def _quarantine(
    source: str,
    reason: str,
    *,
    season: object = None,
    week: object = None,
    game_type: object = None,
    team: object = None,
    game_id: object = None,
    player_id: object = None,
) -> dict[str, Any]:
    return {
        "source": source,
        "reason": reason,
        "season": season,
        "week": week,
        "game_type": game_type,
        "team": team,
        "game_id": game_id,
        "provider_player_id": player_id,
    }


def _require_columns(frame: pd.DataFrame, required: Iterable[str], label: str) -> None:
    missing = sorted(set(required) - set(frame.columns))
    if missing:
        raise NFLDefensiveOpportunityContractError(f"{label} missing columns: " + ", ".join(missing))
    if frame.empty:
        raise NFLDefensiveOpportunityContractError(f"{label} cannot be empty")


def _config_payload(config: NFLDefensiveOpportunityConfig) -> dict[str, Any]:
    payload = asdict(config)
    payload["test_seasons"] = list(config.test_seasons)
    return payload


def _frame_sha256(frame: pd.DataFrame) -> str:
    canonical = frame[sorted(frame.columns)].copy()
    for column in canonical:
        if pd.api.types.is_datetime64_any_dtype(canonical[column]):
            canonical[column] = canonical[column].map(
                lambda value: value.isoformat() if pd.notna(value) else ""
            )
        elif canonical[column].dtype == object:
            canonical[column] = canonical[column].map(
                lambda value: "" if pd.isna(value) else str(value)
            )
    canonical = canonical.sort_values(list(canonical.columns), kind="mergesort").reset_index(drop=True)
    return hashlib.sha256(canonical.to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
