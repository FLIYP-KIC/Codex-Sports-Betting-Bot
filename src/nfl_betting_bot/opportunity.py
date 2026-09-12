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

from nfl_betting_bot.identity import canonical_team_key


NFL_OPPORTUNITY_LABEL_VERSION = "nfl-player-opportunity-label-v0.1.0"
NFL_OPPORTUNITY_MODEL_VERSION = "nfl-player-opportunity-baseline-v0.1.0"
NFL_OPPORTUNITY_OPERATING_MODE = "zero_stake_shadow"
NFL_OPPORTUNITY_EVIDENCE_KINDS = ("synthetic_fixture", "real_nflverse")

PLAYER_OPPORTUNITY_TARGETS = (
    "pass_attempts",
    "rush_attempts",
    "targets",
    "receptions",
    "field_goal_attempts",
    "extra_point_attempts",
)
TEAM_VOLUME_TARGETS = (
    "team_pass_attempts",
    "team_rush_attempts",
    "team_targets",
    "team_field_goal_attempts",
    "team_extra_point_attempts",
)
POSITION_TARGETS = {
    "QB": ("pass_attempts",),
    "RB": ("rush_attempts", "targets"),
    "FB": ("rush_attempts", "targets"),
    "WR": ("targets", "receptions"),
    "TE": ("targets", "receptions"),
    "K": ("field_goal_attempts", "extra_point_attempts"),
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
    "week",
    "game_type",
}
_PLAYER_COLUMNS = {"gsis_id", "display_name", "pfr_id"}
_PLAYER_STATS_COLUMNS = {
    "player_id",
    "player_display_name",
    "position",
    "season",
    "week",
    "season_type",
    "attempts",
    "carries",
    "targets",
    "receptions",
}
_SNAP_COLUMNS = {
    "game_id",
    "season",
    "game_type",
    "week",
    "player",
    "pfr_player_id",
    "position",
    "team",
    "opponent",
    "offense_snaps",
    "offense_pct",
    "defense_snaps",
    "defense_pct",
    "st_snaps",
    "st_pct",
}
_KICKING_COLUMNS = {
    "season",
    "week",
    "season_type",
    "player_id",
    "team",
    "player_display_name",
    "fg_att",
    "pat_att",
}
_POSITION_ALIASES = {"HB": "RB", "PK": "K"}
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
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


class NFLOpportunityContractError(ValueError):
    """Raised when player-opportunity inputs or artifacts violate their contract."""


@dataclass(frozen=True)
class NFLOpportunityLabelResult:
    player_labels: pd.DataFrame
    team_labels: pd.DataFrame
    quarantines: pd.DataFrame
    input_hashes: dict[str, str]


@dataclass(frozen=True)
class NFLOpportunityConfig:
    test_seasons: tuple[int, ...]
    minimum_train_player_rows: int = 500
    minimum_train_position_rows: int = 50
    minimum_train_team_rows: int = 16
    minimum_test_target_rows: int = 25
    prior_strength: float = 8.0
    maximum_active_brier: float = 0.25
    maximum_primary_role_brier: float = 0.25
    minimum_prediction_availability: float = 0.80
    interval_80_min_coverage: float = 0.65
    interval_80_max_coverage: float = 0.95
    maximum_identity_quarantine_rate: float = 0.02

    def __post_init__(self) -> None:
        if not self.test_seasons or tuple(sorted(set(self.test_seasons))) != self.test_seasons:
            raise ValueError("test_seasons must be non-empty, unique, and sorted")
        if (
            min(
                self.minimum_train_player_rows,
                self.minimum_train_position_rows,
                self.minimum_train_team_rows,
                self.minimum_test_target_rows,
            )
            < 1
        ):
            raise ValueError("opportunity sample minimums must be positive")
        if self.prior_strength <= 0:
            raise ValueError("prior_strength must be positive")
        for name in (
            "maximum_active_brier",
            "maximum_primary_role_brier",
            "minimum_prediction_availability",
            "interval_80_min_coverage",
            "interval_80_max_coverage",
            "maximum_identity_quarantine_rate",
        ):
            if not 0 <= float(getattr(self, name)) <= 1:
                raise ValueError(f"{name} must be between zero and one")
        if self.interval_80_min_coverage > self.interval_80_max_coverage:
            raise ValueError("interval coverage bounds are invalid")


@dataclass(frozen=True)
class NFLOpportunityEvaluation:
    player_labels: pd.DataFrame
    team_labels: pd.DataFrame
    quarantines: pd.DataFrame
    player_predictions: pd.DataFrame
    team_predictions: pd.DataFrame
    metrics: dict[str, Any]
    split_manifest: dict[str, Any]
    input_hashes: dict[str, str]
    evidence_kind: str
    source_commit: str


@dataclass(frozen=True)
class NFLOpportunityArtifactFiles:
    output_dir: str
    files: dict[str, str]
    hashes: dict[str, str]


def build_nfl_opportunity_labels(
    schedules: pd.DataFrame,
    weekly_rosters: pd.DataFrame,
    players: pd.DataFrame,
    player_stats: pd.DataFrame,
    snap_counts: pd.DataFrame,
    *,
    kicking_stats: pd.DataFrame,
) -> NFLOpportunityLabelResult:
    """Build player-game opportunity labels without manufacturing missing identities."""

    _require_columns(schedules, _SCHEDULE_COLUMNS, "schedules")
    _require_columns(weekly_rosters, _ROSTER_COLUMNS, "weekly rosters")
    _require_columns(players, _PLAYER_COLUMNS, "players")
    _require_columns(player_stats, _PLAYER_STATS_COLUMNS, "player stats")
    if not {"recent_team", "team"} & set(player_stats.columns):
        raise NFLOpportunityContractError(
            "player stats requires recent_team or the current stats_player team column"
        )
    _require_columns(snap_counts, _SNAP_COLUMNS, "snap counts")
    _require_columns(kicking_stats, _KICKING_COLUMNS, "kicking stats")

    input_hashes = {
        "schedules": _frame_sha256(schedules),
        "weekly_rosters": _frame_sha256(weekly_rosters),
        "players": _frame_sha256(players),
        "player_stats": _frame_sha256(player_stats),
        "snap_counts": _frame_sha256(snap_counts),
        "kicking_stats": _frame_sha256(kicking_stats),
    }

    games, team_games = _normalize_schedules(schedules)
    known_players, pfr_players, ambiguous_pfr = _normalize_players(players)
    quarantines: list[dict[str, Any]] = []
    roster = _normalize_rosters(
        weekly_rosters,
        known_players=known_players,
        team_games=team_games,
        quarantines=quarantines,
    )
    player_game_rosters: dict[tuple[str, str], list[tuple[int, int, str, str, str, str]]] = {}
    for key in roster:
        player_game_rosters.setdefault((key[4], key[5]), []).append(key)
    for duplicate_keys in player_game_rosters.values():
        if len(duplicate_keys) < 2:
            continue
        for key in duplicate_keys:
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
    stats = _normalize_player_stats(
        player_stats,
        team_games=team_games,
        quarantines=quarantines,
    )
    snaps = _normalize_snap_counts(
        snap_counts,
        games=games,
        pfr_players=pfr_players,
        ambiguous_pfr=ambiguous_pfr,
        quarantines=quarantines,
    )
    kicking = _normalize_kicking_stats(
        kicking_stats,
        team_games=team_games,
        quarantines=quarantines,
    )
    team_stats = dict(stats)
    team_kicking = dict(kicking)

    roster_keys = set(roster)
    for source, records in (("player_stats", stats), ("kicking_stats", kicking)):
        for key in sorted(set(records) - roster_keys):
            season, week, game_type, team, game_id, player_id = key
            quarantines.append(
                _quarantine(
                    source,
                    "player_game_missing_from_weekly_roster",
                    season=season,
                    week=week,
                    game_type=game_type,
                    team=team,
                    game_id=game_id,
                    player_id=player_id,
                )
            )
            records.pop(key)
    for key in sorted(set(snaps) - roster_keys):
        season, week, game_type, team, game_id, player_id = key
        quarantines.append(
            _quarantine(
                "snap_counts",
                "player_game_missing_from_weekly_roster",
                season=season,
                week=week,
                game_type=game_type,
                team=team,
                game_id=game_id,
                player_id=player_id,
            )
        )
        snaps.pop(key)

    rows: list[dict[str, Any]] = []
    for key, roster_row in sorted(roster.items()):
        season, week, game_type, team, game_id, player_id = key
        game = games[game_id]
        position = roster_row["position"]
        stat = stats.get(key)
        snap = snaps.get(key)
        kick = kicking.get(key)
        active = bool(stat is not None or kick is not None or _has_observed_snap(snap))
        primary_role: float | None
        primary_source: str
        if not active:
            primary_role = 0.0
            primary_source = "no_observed_participation"
        elif snap is None:
            primary_role = None
            primary_source = "snap_count_unavailable"
        elif position == "K":
            primary_role = float(float(snap["st_pct"]) >= 0.50 or kick is not None)
            primary_source = "special_teams_snap_share_or_kicking_row"
        else:
            primary_role = float(float(snap["offense_pct"]) >= 0.50)
            primary_source = "offense_snap_share_at_least_0_50"

        opportunity = {
            "pass_attempts": float(stat["attempts"]) if stat is not None else 0.0,
            "rush_attempts": float(stat["carries"]) if stat is not None else 0.0,
            "targets": float(stat["targets"]) if stat is not None else 0.0,
            "receptions": float(stat["receptions"]) if stat is not None else 0.0,
            "field_goal_attempts": float(kick["fg_att"]) if kick is not None else 0.0,
            "extra_point_attempts": float(kick["pat_att"]) if kick is not None else 0.0,
        }
        opponent = game["away_team"] if team == game["home_team"] else game["home_team"]
        row: dict[str, Any] = {
            "label_version": NFL_OPPORTUNITY_LABEL_VERSION,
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
            "position": position,
            "roster_status": roster_row["status"],
            "label_active": float(active),
            "active_label_definition": "observed_snap_or_weekly_stat_participation",
            "label_primary_role": primary_role,
            "primary_role_label_definition": primary_source,
            "offense_snaps": float(snap["offense_snaps"]) if snap is not None else 0.0,
            "offense_snap_pct": float(snap["offense_pct"]) if snap is not None else math.nan,
            "defense_snaps": float(snap["defense_snaps"]) if snap is not None else 0.0,
            "special_teams_snaps": float(snap["st_snaps"]) if snap is not None else 0.0,
            "source_player_stats_present": stat is not None,
            "source_snap_counts_present": snap is not None,
            "source_kicking_stats_present": kick is not None,
            "routes_available": False,
            "defensive_opportunities_available": False,
            "operating_mode": NFL_OPPORTUNITY_OPERATING_MODE,
            "stake_units": 0.0,
        }
        supported = set(POSITION_TARGETS[position])
        for target in PLAYER_OPPORTUNITY_TARGETS:
            row[target] = opportunity[target] if target in supported else math.nan
        rows.append(row)

    player_labels = pd.DataFrame(rows)
    if player_labels.empty:
        raise NFLOpportunityContractError("no supported player-game roster labels were produced")
    player_labels = _canonical_player_labels(player_labels)
    team_labels = _build_team_labels(player_labels, stats=team_stats, kicking=team_kicking)
    quarantine_frame = pd.DataFrame(quarantines, columns=_QUARANTINE_COLUMNS)
    if not quarantine_frame.empty:
        quarantine_frame = quarantine_frame.sort_values(list(_QUARANTINE_COLUMNS)).reset_index(
            drop=True
        )
    return NFLOpportunityLabelResult(
        player_labels=player_labels,
        team_labels=team_labels,
        quarantines=quarantine_frame,
        input_hashes=input_hashes,
    )


def run_nfl_opportunity_evaluation(
    labels: NFLOpportunityLabelResult,
    *,
    config: NFLOpportunityConfig,
    evidence_kind: str,
    source_commit: str,
) -> NFLOpportunityEvaluation:
    """Evaluate hierarchical count baselines in expanding season holdouts."""

    if evidence_kind not in NFL_OPPORTUNITY_EVIDENCE_KINDS:
        raise NFLOpportunityContractError(
            "evidence_kind must be one of: " + ", ".join(NFL_OPPORTUNITY_EVIDENCE_KINDS)
        )
    if not _COMMIT_PATTERN.fullmatch(source_commit):
        raise NFLOpportunityContractError("source_commit must be a 40-character commit")
    required_input_hashes = {
        "schedules",
        "weekly_rosters",
        "players",
        "player_stats",
        "snap_counts",
        "kicking_stats",
    }
    if set(labels.input_hashes) != required_input_hashes or not all(
        _HASH_PATTERN.fullmatch(value) for value in labels.input_hashes.values()
    ):
        raise NFLOpportunityContractError("source frame hashes are incomplete or invalid")
    if set(labels.quarantines.columns) != set(_QUARANTINE_COLUMNS):
        raise NFLOpportunityContractError("quarantine schema differs from the Phase 5.1 contract")
    player_labels = _canonical_player_labels(labels.player_labels)
    team_labels = _canonical_team_labels(labels.team_labels)
    player_predictions: list[pd.DataFrame] = []
    team_predictions: list[pd.DataFrame] = []
    folds: list[dict[str, Any]] = []
    for test_season in config.test_seasons:
        train_players = player_labels[player_labels["season"] < test_season].copy()
        test_players = player_labels[player_labels["season"] == test_season].copy()
        train_teams = team_labels[team_labels["season"] < test_season].copy()
        test_teams = team_labels[team_labels["season"] == test_season].copy()
        if len(train_players) < config.minimum_train_player_rows or test_players.empty:
            raise NFLOpportunityContractError(
                f"test season {test_season} lacks the required chronological player rows"
            )
        if len(train_teams) < config.minimum_train_team_rows or test_teams.empty:
            raise NFLOpportunityContractError(
                f"test season {test_season} lacks the required chronological team rows"
            )
        if int(train_players["season"].max()) >= test_season:
            raise NFLOpportunityContractError("training partition reaches the test season")
        if pd.Timestamp(train_players["game_date"].max()) >= pd.Timestamp(
            test_players["game_date"].min()
        ):
            raise NFLOpportunityContractError("training dates reach or exceed the test partition")
        fold_id = f"season-test-{test_season}"
        player_predictions.append(
            _predict_player_fold(
                train_players,
                test_players,
                fold_id=fold_id,
                config=config,
            )
        )
        team_predictions.append(
            _predict_team_fold(
                train_teams,
                test_teams,
                fold_id=fold_id,
                config=config,
            )
        )
        folds.append(
            {
                "fold_id": fold_id,
                "test_season": test_season,
                "train_seasons": sorted(int(value) for value in train_players["season"].unique()),
                "train_date_max": pd.Timestamp(train_players["game_date"].max()).isoformat(),
                "test_date_min": pd.Timestamp(test_players["game_date"].min()).isoformat(),
                "train_player_rows": len(train_players),
                "test_player_rows": len(test_players),
                "train_team_rows": len(train_teams),
                "test_team_rows": len(test_teams),
                "train_player_sha256": nfl_opportunity_frame_sha256(train_players),
                "test_player_sha256": nfl_opportunity_frame_sha256(test_players),
                "train_team_sha256": nfl_opportunity_frame_sha256(train_teams),
                "test_team_sha256": nfl_opportunity_frame_sha256(test_teams),
                "test_outcomes_used_for_fit": False,
            }
        )

    player_prediction_frame = pd.concat(player_predictions, ignore_index=True)
    team_prediction_frame = pd.concat(team_predictions, ignore_index=True)
    player_prediction_frame = player_prediction_frame.sort_values(
        ["test_season", "game_date", "nflverse_game_id", "canonical_player_id"]
    ).reset_index(drop=True)
    team_prediction_frame = team_prediction_frame.sort_values(
        ["test_season", "game_date", "nflverse_game_id", "team"]
    ).reset_index(drop=True)
    split_manifest = {
        "schema_version": 1,
        "model_version": NFL_OPPORTUNITY_MODEL_VERSION,
        "config": _config_payload(config),
        "folds": folds,
        "player_labels_sha256": nfl_opportunity_frame_sha256(player_labels),
        "team_labels_sha256": nfl_opportunity_frame_sha256(team_labels),
    }
    metrics = _evaluation_metrics(
        player_prediction_frame,
        team_prediction_frame,
        labels.quarantines,
        config=config,
        evidence_kind=evidence_kind,
    )
    metrics["input_provenance"] = {
        "label_version": NFL_OPPORTUNITY_LABEL_VERSION,
        "model_version": NFL_OPPORTUNITY_MODEL_VERSION,
        "player_labels_sha256": split_manifest["player_labels_sha256"],
        "team_labels_sha256": split_manifest["team_labels_sha256"],
        "player_predictions_sha256": nfl_opportunity_frame_sha256(player_prediction_frame),
        "team_predictions_sha256": nfl_opportunity_frame_sha256(team_prediction_frame),
        "split_manifest_sha256": nfl_opportunity_json_sha256(split_manifest),
        "source_frames": dict(sorted(labels.input_hashes.items())),
        "nflverse_schedule_lines_used_as_prices": False,
    }
    metrics["promotion"] = {
        "eligible": False,
        "decision": "do_not_promote",
        "stake_units": 0,
        "blockers": [
            "Phase 5.1 evaluates opportunity baselines but cannot authorize staking",
            "efficiency and coupled game-environment simulation are not implemented in Phase 5.1",
            "prop-family pricing and prospective Phase 6 evidence are incomplete",
        ],
    }
    return NFLOpportunityEvaluation(
        player_labels=player_labels,
        team_labels=team_labels,
        quarantines=labels.quarantines.copy(),
        player_predictions=player_prediction_frame,
        team_predictions=team_prediction_frame,
        metrics=metrics,
        split_manifest=split_manifest,
        input_hashes=dict(labels.input_hashes),
        evidence_kind=evidence_kind,
        source_commit=source_commit,
    )


def save_nfl_opportunity_artifacts(
    result: NFLOpportunityEvaluation,
    output_dir: Path,
) -> NFLOpportunityArtifactFiles:
    """Persist one immutable, non-executable Phase 5.1 evidence directory."""

    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise NFLOpportunityContractError("opportunity artifact directory already exists") from exc
    paths = {
        "player_labels.csv": output_dir / "player_labels.csv",
        "team_labels.csv": output_dir / "team_labels.csv",
        "quarantines.csv": output_dir / "quarantines.csv",
        "player_predictions.csv": output_dir / "player_predictions.csv",
        "team_predictions.csv": output_dir / "team_predictions.csv",
        "metrics.json": output_dir / "metrics.json",
        "split_manifest.json": output_dir / "split_manifest.json",
    }
    result.player_labels.to_csv(paths["player_labels.csv"], index=False, lineterminator="\n")
    result.team_labels.to_csv(paths["team_labels.csv"], index=False, lineterminator="\n")
    result.quarantines.to_csv(paths["quarantines.csv"], index=False, lineterminator="\n")
    result.player_predictions.to_csv(
        paths["player_predictions.csv"], index=False, lineterminator="\n"
    )
    result.team_predictions.to_csv(paths["team_predictions.csv"], index=False, lineterminator="\n")
    _write_json(paths["metrics.json"], result.metrics)
    _write_json(paths["split_manifest.json"], result.split_manifest)
    hashes = {name: _file_sha256(path) for name, path in paths.items()}
    provenance = {
        "schema_version": 1,
        "label_version": NFL_OPPORTUNITY_LABEL_VERSION,
        "model_version": NFL_OPPORTUNITY_MODEL_VERSION,
        "evidence_kind": result.evidence_kind,
        "source_commit": result.source_commit,
        "operating_mode": NFL_OPPORTUNITY_OPERATING_MODE,
        "stake_units": 0,
        "stakes_enabled": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "nflverse_schedule_lines_used_as_prices": False,
        "sportsbook_prices_used": False,
        "serialized_model_written": False,
        "source_frame_hashes": dict(sorted(result.input_hashes.items())),
        "files": {name: {"sha256": digest} for name, digest in sorted(hashes.items())},
    }
    provenance_path = output_dir / "provenance.json"
    _write_json(provenance_path, provenance)
    hashes["provenance.json"] = _file_sha256(provenance_path)
    return NFLOpportunityArtifactFiles(
        output_dir=str(output_dir),
        files={
            **{name: str(path) for name, path in paths.items()},
            "provenance.json": str(provenance_path),
        },
        hashes=dict(sorted(hashes.items())),
    )


def nfl_opportunity_frame_sha256(frame: pd.DataFrame) -> str:
    return _frame_sha256(frame)


def nfl_opportunity_json_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _normalize_schedules(
    schedules: pd.DataFrame,
) -> tuple[dict[str, dict[str, Any]], dict[tuple[int, int, str, str], list[str]]]:
    frame = schedules.copy()
    frame = frame[frame["game_type"].astype(str) == "REG"].copy()
    if frame.empty:
        raise NFLOpportunityContractError("schedules has no regular-season games")
    frame["season"] = pd.to_numeric(frame["season"], errors="raise").astype(int)
    frame["week"] = pd.to_numeric(frame["week"], errors="raise").astype(int)
    frame["gameday"] = pd.to_datetime(frame["gameday"], utc=True, errors="raise")
    if frame["game_id"].astype(str).str.strip().eq("").any() or frame["game_id"].duplicated().any():
        raise NFLOpportunityContractError("schedule game_id values must be non-empty and unique")
    games: dict[str, dict[str, Any]] = {}
    team_games: dict[tuple[int, int, str, str], list[str]] = {}
    for row in frame.itertuples(index=False):
        home = _team_abbreviation(row.home_team)
        away = _team_abbreviation(row.away_team)
        if home == away:
            raise NFLOpportunityContractError("schedule home and away teams must differ")
        game_id = str(row.game_id)
        game_type = str(row.game_type)
        games[game_id] = {
            "season": int(row.season),
            "week": int(row.week),
            "game_type": game_type,
            "game_date": pd.Timestamp(row.gameday),
            "home_team": home,
            "away_team": away,
        }
        for team in (home, away):
            key = (int(row.season), int(row.week), game_type, team)
            team_games.setdefault(key, []).append(game_id)
    return games, team_games


def _normalize_players(
    players: pd.DataFrame,
) -> tuple[set[str], dict[str, str], set[str]]:
    frame = players.copy()
    frame = frame[frame["gsis_id"].notna()].copy()
    frame["gsis_id"] = frame["gsis_id"].astype(str).str.strip()
    if frame["gsis_id"].eq("").any():
        raise NFLOpportunityContractError("players contains an empty gsis_id")
    if frame.groupby("gsis_id", dropna=False)["display_name"].nunique(dropna=False).gt(1).any():
        raise NFLOpportunityContractError("players contains conflicting gsis identities")
    known = set(frame["gsis_id"])
    pfr_rows = frame[frame["pfr_id"].notna()].copy()
    pfr_rows["pfr_id"] = pfr_rows["pfr_id"].astype(str).str.strip()
    pfr_groups = pfr_rows.groupby("pfr_id")["gsis_id"].agg(lambda values: sorted(set(values)))
    ambiguous = {str(key) for key, values in pfr_groups.items() if len(values) != 1}
    mapping = {
        str(key): str(values[0])
        for key, values in pfr_groups.items()
        if len(values) == 1 and str(key)
    }
    return known, mapping, ambiguous


def _normalize_rosters(
    weekly_rosters: pd.DataFrame,
    *,
    known_players: set[str],
    team_games: dict[tuple[int, int, str, str], list[str]],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, Any]]:
    frame = weekly_rosters.copy()
    frame = frame[frame["game_type"].astype(str) == "REG"].copy()
    frame["season"] = pd.to_numeric(frame["season"], errors="raise").astype(int)
    frame["week"] = pd.to_numeric(frame["week"], errors="raise").astype(int)
    frame["position"] = frame["position"].map(_position)
    frame = frame[frame["position"].isin(POSITION_TARGETS)].copy()
    frame["team"] = frame["team"].map(_team_abbreviation)
    frame["gsis_id"] = frame["gsis_id"].fillna("").astype(str).str.strip()
    key_columns = ["season", "week", "game_type", "team", "gsis_id"]
    conflicting: set[tuple[Any, ...]] = set()
    for key, group in frame.groupby(key_columns, dropna=False):
        if len(group[["position", "status", "full_name"]].drop_duplicates()) > 1:
            conflicting.add(tuple(key))
    records: dict[tuple[int, int, str, str, str, str], dict[str, Any]] = {}
    for row in frame.drop_duplicates(key_columns).itertuples(index=False):
        base_key = (
            int(row.season),
            int(row.week),
            str(row.game_type),
            str(row.team),
            str(row.gsis_id),
        )
        if base_key in conflicting:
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
        game_ids = team_games.get(
            (int(row.season), int(row.week), str(row.game_type), row.team), []
        )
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
        key = (*base_key[:4], game_ids[0], base_key[4])
        records[key] = {
            "position": row.position,
            "status": str(row.status),
            "full_name": str(row.full_name),
        }
    return records


def _normalize_player_stats(
    player_stats: pd.DataFrame,
    *,
    team_games: dict[tuple[int, int, str, str], list[str]],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, Any]]:
    frame = player_stats.copy()
    if "recent_team" not in frame.columns:
        frame["recent_team"] = frame["team"]
    frame = frame[frame["season_type"].astype(str) == "REG"].copy()
    frame["season"] = pd.to_numeric(frame["season"], errors="raise").astype(int)
    frame["week"] = pd.to_numeric(frame["week"], errors="raise").astype(int)
    frame["recent_team"] = frame["recent_team"].map(_team_abbreviation)
    for column in ("attempts", "carries", "targets", "receptions"):
        frame[column] = _nonnegative_numeric(frame[column], f"player_stats.{column}")
    return _source_records(
        frame,
        source="player_stats",
        team_column="recent_team",
        player_column="player_id",
        game_type_column="season_type",
        value_columns=("attempts", "carries", "targets", "receptions"),
        team_games=team_games,
        quarantines=quarantines,
    )


def _normalize_kicking_stats(
    kicking_stats: pd.DataFrame,
    *,
    team_games: dict[tuple[int, int, str, str], list[str]],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, Any]]:
    frame = kicking_stats.copy()
    frame = frame[frame["season_type"].astype(str) == "REG"].copy()
    frame["season"] = pd.to_numeric(frame["season"], errors="raise").astype(int)
    frame["week"] = pd.to_numeric(frame["week"], errors="raise").astype(int)
    frame["team"] = frame["team"].map(_team_abbreviation)
    for column in ("fg_att", "pat_att"):
        frame[column] = _nonnegative_numeric(frame[column], f"kicking_stats.{column}")
    return _source_records(
        frame,
        source="kicking_stats",
        team_column="team",
        player_column="player_id",
        game_type_column="season_type",
        value_columns=("fg_att", "pat_att"),
        team_games=team_games,
        quarantines=quarantines,
    )


def _source_records(
    frame: pd.DataFrame,
    *,
    source: str,
    team_column: str,
    player_column: str,
    game_type_column: str,
    value_columns: tuple[str, ...],
    team_games: dict[tuple[int, int, str, str], list[str]],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, Any]]:
    base_keys = ["season", "week", game_type_column, team_column, player_column]
    duplicate_keys = {
        tuple(row)
        for row in frame.loc[frame.duplicated(base_keys, keep=False), base_keys].itertuples(
            index=False, name=None
        )
    }
    records: dict[tuple[int, int, str, str, str, str], dict[str, Any]] = {}
    for row in frame.itertuples(index=False):
        season = int(row.season)
        week = int(row.week)
        game_type = str(getattr(row, game_type_column))
        team = str(getattr(row, team_column))
        player_id = _identifier(getattr(row, player_column))
        base_key = (season, week, game_type, team, player_id)
        if base_key in duplicate_keys:
            if base_key not in {
                (
                    value["season"],
                    value["week"],
                    value["game_type"],
                    value["team"],
                    value["provider_player_id"],
                )
                for value in quarantines
                if value["source"] == source and value["reason"] == "duplicate_player_week"
            }:
                quarantines.append(
                    _quarantine(
                        source,
                        "duplicate_player_week",
                        season=season,
                        week=week,
                        game_type=game_type,
                        team=team,
                        player_id=player_id,
                    )
                )
            continue
        game_ids = team_games.get((season, week, game_type, team), [])
        if len(game_ids) != 1 or not player_id:
            quarantines.append(
                _quarantine(
                    source,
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
        records[key] = {name: getattr(row, name) for name in value_columns}
    return records


def _normalize_snap_counts(
    snap_counts: pd.DataFrame,
    *,
    games: dict[str, dict[str, Any]],
    pfr_players: dict[str, str],
    ambiguous_pfr: set[str],
    quarantines: list[dict[str, Any]],
) -> dict[tuple[int, int, str, str, str, str], dict[str, Any]]:
    frame = snap_counts.copy()
    frame["position"] = frame["position"].map(_position)
    frame = frame[
        (frame["game_type"].astype(str) == "REG") & frame["position"].isin(POSITION_TARGETS)
    ].copy()
    for column in (
        "offense_snaps",
        "offense_pct",
        "defense_snaps",
        "defense_pct",
        "st_snaps",
        "st_pct",
    ):
        frame[column] = _nonnegative_numeric(frame[column], f"snap_counts.{column}")
    for column in ("offense_pct", "defense_pct", "st_pct"):
        if (frame[column] > 1.0).any():
            raise NFLOpportunityContractError(f"snap_counts.{column} must not exceed one")
    duplicate_keys = set(
        frame.loc[
            frame.duplicated(["game_id", "team", "pfr_player_id"], keep=False),
            ["game_id", "team", "pfr_player_id"],
        ].itertuples(index=False, name=None)
    )
    records: dict[tuple[int, int, str, str, str, str], dict[str, Any]] = {}
    seen_quarantines: set[tuple[str, str, str]] = set()
    for row in frame.itertuples(index=False):
        game_id = str(row.game_id)
        team = _team_abbreviation(row.team)
        pfr_id = _identifier(row.pfr_player_id)
        identity = (game_id, team, pfr_id)
        game = games.get(game_id)
        reason: str | None = None
        if identity in duplicate_keys:
            reason = "duplicate_player_game"
        elif pfr_id in ambiguous_pfr:
            reason = "ambiguous_pfr_identity"
        elif not pfr_id or pfr_id not in pfr_players:
            reason = "missing_pfr_identity_mapping"
        elif (
            game is None
            or team not in {game["home_team"], game["away_team"]}
            or int(row.season) != int(game["season"])
            or int(row.week) != int(game["week"])
            or str(row.game_type) != str(game["game_type"])
        ):
            reason = "missing_or_inconsistent_game_identity"
        if reason is not None:
            if identity not in seen_quarantines:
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
                seen_quarantines.add(identity)
            continue
        player_id = pfr_players[pfr_id]
        key = (
            int(game["season"]),
            int(game["week"]),
            str(game["game_type"]),
            team,
            game_id,
            player_id,
        )
        records[key] = {
            "offense_snaps": row.offense_snaps,
            "offense_pct": row.offense_pct,
            "defense_snaps": row.defense_snaps,
            "defense_pct": row.defense_pct,
            "st_snaps": row.st_snaps,
            "st_pct": row.st_pct,
        }
    return records


def _canonical_player_labels(frame: pd.DataFrame) -> pd.DataFrame:
    required = {
        "label_version",
        "canonical_event_id",
        "nflverse_game_id",
        "canonical_player_id",
        "nflverse_player_id",
        "season",
        "week",
        "game_date",
        "team",
        "position",
        "label_active",
        "label_primary_role",
        "operating_mode",
        "stake_units",
        *PLAYER_OPPORTUNITY_TARGETS,
    }
    _require_columns(frame, required, "player labels")
    canonical = frame.copy()
    canonical["game_date"] = pd.to_datetime(canonical["game_date"], utc=True, errors="raise")
    canonical["season"] = pd.to_numeric(canonical["season"], errors="raise").astype(int)
    canonical["week"] = pd.to_numeric(canonical["week"], errors="raise").astype(int)
    if canonical.duplicated(["canonical_event_id", "canonical_player_id"]).any():
        raise NFLOpportunityContractError("duplicate canonical player-game labels")
    if set(canonical["label_version"].astype(str)) != {NFL_OPPORTUNITY_LABEL_VERSION}:
        raise NFLOpportunityContractError("player label version mismatch")
    expected_event_ids = "nfl:nflverse:" + canonical["nflverse_game_id"].astype(str)
    expected_player_ids = "nfl:player:" + canonical["nflverse_player_id"].astype(str)
    if (canonical["canonical_event_id"].astype(str) != expected_event_ids).any():
        raise NFLOpportunityContractError("canonical event identity disagrees with nflverse")
    if (canonical["canonical_player_id"].astype(str) != expected_player_ids).any():
        raise NFLOpportunityContractError("canonical player identity disagrees with nflverse")
    if not set(canonical["position"].astype(str)) <= set(POSITION_TARGETS):
        raise NFLOpportunityContractError("player labels contain an unsupported position")
    canonical["label_active"] = pd.to_numeric(canonical["label_active"], errors="raise")
    canonical["label_primary_role"] = pd.to_numeric(
        canonical["label_primary_role"], errors="coerce"
    )
    if not canonical["label_active"].isin([0.0, 1.0]).all():
        raise NFLOpportunityContractError("active labels must be binary")
    if not canonical["label_primary_role"].dropna().isin([0.0, 1.0]).all():
        raise NFLOpportunityContractError("primary-role labels must be binary or unavailable")
    for target in PLAYER_OPPORTUNITY_TARGETS:
        canonical[target] = pd.to_numeric(canonical[target], errors="coerce")
        available = canonical[target].dropna().to_numpy(float)
        if not np.isfinite(available).all() or (available < 0).any():
            raise NFLOpportunityContractError(f"{target} labels must be nonnegative")
        expected_available = canonical["position"].map(
            lambda value: target in POSITION_TARGETS[str(value)]
        )
        if (
            canonical.loc[expected_available, target].isna().any()
            or canonical.loc[~expected_available, target].notna().any()
        ):
            raise NFLOpportunityContractError(
                f"{target} availability disagrees with the position contract"
            )
    if set(canonical["operating_mode"].astype(str)) != {NFL_OPPORTUNITY_OPERATING_MODE}:
        raise NFLOpportunityContractError("player labels escaped zero-stake mode")
    stake = pd.to_numeric(canonical["stake_units"], errors="coerce").to_numpy(float)
    if not np.isfinite(stake).all() or not np.allclose(stake, 0.0):
        raise NFLOpportunityContractError("player labels contain a nonzero or invalid stake")
    return canonical.sort_values(
        ["game_date", "nflverse_game_id", "team", "position", "canonical_player_id"]
    ).reset_index(drop=True)


def _canonical_team_labels(frame: pd.DataFrame) -> pd.DataFrame:
    required = {
        "label_version",
        "canonical_event_id",
        "nflverse_game_id",
        "season",
        "week",
        "game_date",
        "team",
        "opponent",
        "operating_mode",
        "stake_units",
        *TEAM_VOLUME_TARGETS,
    }
    _require_columns(frame, required, "team labels")
    canonical = frame.copy()
    canonical["game_date"] = pd.to_datetime(canonical["game_date"], utc=True, errors="raise")
    canonical["season"] = pd.to_numeric(canonical["season"], errors="raise").astype(int)
    canonical["week"] = pd.to_numeric(canonical["week"], errors="raise").astype(int)
    if canonical.duplicated(["canonical_event_id", "team"]).any():
        raise NFLOpportunityContractError("duplicate canonical team-game labels")
    if set(canonical["label_version"].astype(str)) != {NFL_OPPORTUNITY_LABEL_VERSION}:
        raise NFLOpportunityContractError("team label version mismatch")
    expected_event_ids = "nfl:nflverse:" + canonical["nflverse_game_id"].astype(str)
    if (canonical["canonical_event_id"].astype(str) != expected_event_ids).any():
        raise NFLOpportunityContractError("canonical team event identity disagrees with nflverse")
    if set(canonical["operating_mode"].astype(str)) != {NFL_OPPORTUNITY_OPERATING_MODE}:
        raise NFLOpportunityContractError("team labels escaped zero-stake mode")
    stake = pd.to_numeric(canonical["stake_units"], errors="coerce").to_numpy(float)
    if not np.isfinite(stake).all() or not np.allclose(stake, 0.0):
        raise NFLOpportunityContractError("team labels contain a nonzero or invalid stake")
    for target in TEAM_VOLUME_TARGETS:
        canonical[target] = pd.to_numeric(canonical[target], errors="raise")
        values = canonical[target].to_numpy(float)
        if not np.isfinite(values).all() or (values < 0).any():
            raise NFLOpportunityContractError(f"{target} labels must be finite and nonnegative")
    return canonical.sort_values(["game_date", "nflverse_game_id", "team"]).reset_index(drop=True)


def _build_team_labels(
    player_labels: pd.DataFrame,
    *,
    stats: dict[tuple[int, int, str, str, str, str], dict[str, Any]],
    kicking: dict[tuple[int, int, str, str, str, str], dict[str, Any]],
) -> pd.DataFrame:
    stat_totals: dict[tuple[int, int, str, str, str], dict[str, float]] = {}
    for key, values in stats.items():
        total = stat_totals.setdefault(key[:5], {"attempts": 0.0, "carries": 0.0, "targets": 0.0})
        for column in total:
            total[column] += float(values[column])
    kicking_totals: dict[tuple[int, int, str, str, str], dict[str, float]] = {}
    for key, values in kicking.items():
        total = kicking_totals.setdefault(key[:5], {"fg_att": 0.0, "pat_att": 0.0})
        for column in total:
            total[column] += float(values[column])

    rows: list[dict[str, Any]] = []
    for (_, team), group in player_labels.groupby(["canonical_event_id", "team"], sort=True):
        first = group.iloc[0]
        volume_key = (
            int(first["season"]),
            int(first["week"]),
            str(first["season_type"]),
            str(team),
            str(first["nflverse_game_id"]),
        )
        if volume_key not in stat_totals:
            raise NFLOpportunityContractError(
                "player stats are missing for a rostered team-game volume label"
            )
        stat = stat_totals[volume_key]
        kick = kicking_totals.get(volume_key, {"fg_att": 0.0, "pat_att": 0.0})
        rows.append(
            {
                "label_version": NFL_OPPORTUNITY_LABEL_VERSION,
                "canonical_event_id": first["canonical_event_id"],
                "nflverse_game_id": first["nflverse_game_id"],
                "season": int(first["season"]),
                "week": int(first["week"]),
                "season_type": first["season_type"],
                "game_date": first["game_date"],
                "team": team,
                "opponent": first["opponent"],
                "roster_player_count": len(group),
                "observed_active_players": int(group["label_active"].sum()),
                "team_pass_attempts": stat["attempts"],
                "team_rush_attempts": stat["carries"],
                "team_targets": stat["targets"],
                "team_field_goal_attempts": kick["fg_att"],
                "team_extra_point_attempts": kick["pat_att"],
                "operating_mode": NFL_OPPORTUNITY_OPERATING_MODE,
                "stake_units": 0.0,
            }
        )
    return _canonical_team_labels(pd.DataFrame(rows))


def _predict_player_fold(
    train: pd.DataFrame,
    test: pd.DataFrame,
    *,
    fold_id: str,
    config: NFLOpportunityConfig,
) -> pd.DataFrame:
    predictions = test.copy()
    predictions.insert(0, "fold_id", fold_id)
    predictions.insert(1, "test_season", predictions["season"].astype(int))
    predictions["training_season_max"] = int(train["season"].max())
    active_model = _binary_hierarchy(train, "label_active", config=config)
    primary_model = _binary_hierarchy(
        train[train["label_primary_role"].notna()],
        "label_primary_role",
        config=config,
    )
    predictions["p_active"] = [active_model(row) for _, row in predictions.iterrows()]
    predictions["p_primary_role"] = [primary_model(row) for _, row in predictions.iterrows()]
    for target in PLAYER_OPPORTUNITY_TARGETS:
        model = _count_hierarchy(train, target, entity_column="canonical_player_id", config=config)
        values = [
            model(row) if target in POSITION_TARGETS[str(row["position"])] else None
            for _, row in predictions.iterrows()
        ]
        for index, suffix in enumerate(("mean", "variance", "q10", "q50", "q90")):
            predictions[f"pred_{target}_{suffix}"] = [
                value[index] if value is not None else math.nan for value in values
            ]
    predictions["operating_mode"] = NFL_OPPORTUNITY_OPERATING_MODE
    predictions["stake_units"] = 0.0
    return predictions


def _predict_team_fold(
    train: pd.DataFrame,
    test: pd.DataFrame,
    *,
    fold_id: str,
    config: NFLOpportunityConfig,
) -> pd.DataFrame:
    predictions = test.copy()
    predictions.insert(0, "fold_id", fold_id)
    predictions.insert(1, "test_season", predictions["season"].astype(int))
    predictions["training_season_max"] = int(train["season"].max())
    train = train.assign(position="TEAM", canonical_player_id=train["team"])
    scoring = predictions.assign(position="TEAM", canonical_player_id=predictions["team"])
    for target in TEAM_VOLUME_TARGETS:
        model = _count_hierarchy(
            train,
            target,
            entity_column="canonical_player_id",
            config=config,
            minimum_group_rows=config.minimum_train_team_rows,
        )
        values = [model(row) for _, row in scoring.iterrows()]
        for index, suffix in enumerate(("mean", "variance", "q10", "q50", "q90")):
            predictions[f"pred_{target}_{suffix}"] = [value[index] for value in values]
    predictions["operating_mode"] = NFL_OPPORTUNITY_OPERATING_MODE
    predictions["stake_units"] = 0.0
    return predictions


def _binary_hierarchy(
    train: pd.DataFrame,
    target: str,
    *,
    config: NFLOpportunityConfig,
):
    overall = (float(train[target].sum()) + 1.0) / (len(train) + 2.0)
    position = train.groupby("position")[target].agg(["sum", "count"])
    player = train.groupby("canonical_player_id")[target].agg(["sum", "count"])

    def predict(row: pd.Series) -> float:
        if len(train) < config.minimum_train_player_rows or row["position"] not in position.index:
            return math.nan
        pos = position.loc[row["position"]]
        if int(pos["count"]) < config.minimum_train_position_rows:
            return math.nan
        position_rate = (float(pos["sum"]) + 2.0 * overall) / (float(pos["count"]) + 2.0)
        if row["canonical_player_id"] not in player.index:
            return position_rate
        entity = player.loc[row["canonical_player_id"]]
        return (float(entity["sum"]) + config.prior_strength * position_rate) / (
            float(entity["count"]) + config.prior_strength
        )

    return predict


def _count_hierarchy(
    train: pd.DataFrame,
    target: str,
    *,
    entity_column: str,
    config: NFLOpportunityConfig,
    minimum_group_rows: int | None = None,
):
    available = train[train[target].notna()].copy()
    group_minimum = minimum_group_rows or config.minimum_train_position_rows
    group_moments = available.groupby("position")[target].agg(
        count="count", total="sum", second=lambda values: float(np.square(values).sum())
    )
    entity_moments = available.groupby(entity_column)[target].agg(
        count="count", total="sum", second=lambda values: float(np.square(values).sum())
    )

    def predict(row: pd.Series) -> tuple[float, float, float, float, float]:
        if row["position"] not in group_moments.index:
            return (math.nan,) * 5
        group = group_moments.loc[row["position"]]
        if int(group["count"]) < group_minimum:
            return (math.nan,) * 5
        group_mean = float(group["total"]) / float(group["count"])
        group_second = float(group["second"]) / float(group["count"])
        if row[entity_column] in entity_moments.index:
            entity = entity_moments.loc[row[entity_column]]
            denominator = float(entity["count"]) + config.prior_strength
            mean = (float(entity["total"]) + config.prior_strength * group_mean) / denominator
            second = (float(entity["second"]) + config.prior_strength * group_second) / denominator
        else:
            mean = group_mean
            second = group_second
        variance = max(second - mean * mean, mean, 0.0)
        q10, q50, q90 = _count_quantiles(mean, variance)
        return mean, variance, q10, q50, q90

    return predict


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
    player_predictions: pd.DataFrame,
    team_predictions: pd.DataFrame,
    quarantines: pd.DataFrame,
    *,
    config: NFLOpportunityConfig,
    evidence_kind: str,
) -> dict[str, Any]:
    active = _binary_metrics(player_predictions, "label_active", "p_active")
    primary = _binary_metrics(
        player_predictions[player_predictions["label_primary_role"].notna()],
        "label_primary_role",
        "p_primary_role",
    )
    player_targets = {
        target: _count_metrics(player_predictions, target, f"pred_{target}")
        for target in PLAYER_OPPORTUNITY_TARGETS
    }
    team_targets = {
        target: _count_metrics(team_predictions, target, f"pred_{target}")
        for target in TEAM_VOLUME_TARGETS
    }
    team_target_checks: dict[str, dict[str, bool]] = {}
    for target, metric in team_targets.items():
        team_target_checks[target] = {
            "minimum_test_rows": int(metric["rows"]) >= config.minimum_test_target_rows,
            "prediction_availability": float(metric["availability"])
            >= config.minimum_prediction_availability,
            "interval_80_coverage": (
                metric["interval_80_coverage"] is not None
                and config.interval_80_min_coverage
                <= float(metric["interval_80_coverage"])
                <= config.interval_80_max_coverage
            ),
        }
    subgroups: list[dict[str, Any]] = []
    for dimension in ("test_season", "position", "team"):
        for value, group in player_predictions.groupby(dimension, sort=True):
            subgroups.append(
                {
                    "dimension": dimension,
                    "value": str(value),
                    "rows": len(group),
                    "active": _binary_metrics(group, "label_active", "p_active"),
                    "opportunity": {
                        target: _count_metrics(group, target, f"pred_{target}")
                        for target in PLAYER_OPPORTUNITY_TARGETS
                        if group[target].notna().any()
                    },
                }
            )
    test_seasons = set(int(value) for value in player_predictions["test_season"].unique())
    if quarantines.empty:
        test_quarantines = quarantines
    else:
        quarantine_seasons = pd.to_numeric(quarantines["season"], errors="coerce")
        test_quarantines = quarantines[quarantine_seasons.isin(test_seasons)]
    quarantine_count = len(test_quarantines)
    identity_denominator = len(player_predictions) + quarantine_count
    quarantine_rate = quarantine_count / identity_denominator if identity_denominator else 1.0
    target_checks: dict[str, dict[str, bool]] = {}
    for target, metric in player_targets.items():
        target_checks[target] = {
            "minimum_test_rows": int(metric["rows"]) >= config.minimum_test_target_rows,
            "prediction_availability": float(metric["availability"])
            >= config.minimum_prediction_availability,
            "interval_80_coverage": (
                metric["interval_80_coverage"] is not None
                and config.interval_80_min_coverage
                <= float(metric["interval_80_coverage"])
                <= config.interval_80_max_coverage
            ),
        }
    all_checks = {
        "identity_quarantine_rate": quarantine_rate <= config.maximum_identity_quarantine_rate,
        "active_probability_availability": active["availability"]
        >= config.minimum_prediction_availability,
        "active_brier": active["brier"] is not None
        and float(active["brier"]) <= config.maximum_active_brier,
        "primary_role_brier": primary["brier"] is not None
        and float(primary["brier"]) <= config.maximum_primary_role_brier,
        "all_supported_target_checks": all(
            all(values.values()) for values in target_checks.values()
        ),
        "all_team_volume_checks": all(
            all(values.values()) for values in team_target_checks.values()
        ),
    }
    return {
        "schema_version": 1,
        "label_version": NFL_OPPORTUNITY_LABEL_VERSION,
        "model_version": NFL_OPPORTUNITY_MODEL_VERSION,
        "evidence_kind": evidence_kind,
        "operating_mode": NFL_OPPORTUNITY_OPERATING_MODE,
        "stake_units": 0,
        "config": _config_payload(config),
        "coverage": {
            "test_player_rows": len(player_predictions),
            "test_team_rows": len(team_predictions),
            "test_quarantined_rows": quarantine_count,
            "all_season_quarantined_rows": len(quarantines),
            "identity_quarantine_rate": quarantine_rate,
            "quarantine_reasons": (
                test_quarantines["reason"].value_counts().sort_index().to_dict()
                if not test_quarantines.empty
                else {}
            ),
            "routes": {"available": False, "reason": "not present in approved Phase 5.1 sources"},
            "defensive_opportunities": {
                "available": False,
                "reason": "defensive player-stat contract deferred pending source-quality review",
            },
        },
        "error_decomposition": {
            "availability_or_participation": {"active": active, "primary_role": primary},
            "opportunity_counts": player_targets,
            "team_play_volume": team_targets,
            "efficiency": {"status": "not_modeled_in_phase5_1"},
            "game_environment": {"status": "not_coupled_phase4_dependency_blocked"},
        },
        "subgroups": subgroups,
        "predeclared_gates": {
            "maximum_active_brier": config.maximum_active_brier,
            "maximum_primary_role_brier": config.maximum_primary_role_brier,
            "minimum_prediction_availability": config.minimum_prediction_availability,
            "interval_80_min_coverage": config.interval_80_min_coverage,
            "interval_80_max_coverage": config.interval_80_max_coverage,
            "maximum_identity_quarantine_rate": config.maximum_identity_quarantine_rate,
            "minimum_test_target_rows": config.minimum_test_target_rows,
        },
        "gate_results": {
            "overall": all_checks,
            "targets": target_checks,
            "team_volumes": team_target_checks,
            "passes_all": all(all_checks.values()),
        },
        "phase5_2_dependency": {
            "eligible": False,
            "status": "blocked",
            "blockers": [
                "Phase 4.2 game-environment readiness card remains blocked",
                "Phase 5.1 does not implement efficiency or joint simulation",
                "a separate reviewed Phase 5.2 PR is required",
            ],
        },
    }


def _binary_metrics(frame: pd.DataFrame, label: str, prediction: str) -> dict[str, Any]:
    eligible = frame[label].notna()
    available = eligible & frame[prediction].notna()
    rows = int(eligible.sum())
    if not available.any():
        return {
            "rows": rows,
            "predicted_rows": 0,
            "availability": 0.0,
            "brier": None,
            "log_loss": None,
        }
    actual = frame.loc[available, label].to_numpy(float)
    probability = np.clip(frame.loc[available, prediction].to_numpy(float), 1e-9, 1 - 1e-9)
    return {
        "rows": rows,
        "predicted_rows": int(available.sum()),
        "availability": float(available.sum() / rows) if rows else 0.0,
        "brier": float(np.mean(np.square(probability - actual))),
        "log_loss": float(
            -np.mean(actual * np.log(probability) + (1 - actual) * np.log(1 - probability))
        ),
        "observed_rate": float(actual.mean()),
        "mean_probability": float(probability.mean()),
    }


def _count_metrics(
    frame: pd.DataFrame, actual_column: str, prediction_prefix: str
) -> dict[str, Any]:
    eligible = frame[actual_column].notna()
    predicted = eligible & frame[f"{prediction_prefix}_mean"].notna()
    rows = int(eligible.sum())
    if not predicted.any():
        return {
            "rows": rows,
            "predicted_rows": 0,
            "availability": 0.0,
            "mae": None,
            "rmse": None,
            "pinball_mean": None,
            "interval_80_coverage": None,
        }
    actual = frame.loc[predicted, actual_column].to_numpy(float)
    mean = frame.loc[predicted, f"{prediction_prefix}_mean"].to_numpy(float)
    quantiles = frame.loc[
        predicted,
        [f"{prediction_prefix}_q10", f"{prediction_prefix}_q50", f"{prediction_prefix}_q90"],
    ].to_numpy(float)
    return {
        "rows": rows,
        "predicted_rows": int(predicted.sum()),
        "availability": float(predicted.sum() / rows) if rows else 0.0,
        "mae": float(np.mean(np.abs(mean - actual))),
        "rmse": float(np.sqrt(np.mean(np.square(mean - actual)))),
        "pinball_mean": float(
            np.mean(
                [
                    _pinball(actual, quantiles[:, index], quantile)
                    for index, quantile in enumerate((0.10, 0.50, 0.90))
                ]
            )
        ),
        "interval_80_coverage": float(
            np.mean((actual >= quantiles[:, 0]) & (actual <= quantiles[:, 2]))
        ),
        "actual_mean": float(actual.mean()),
        "predicted_mean": float(mean.mean()),
        "actual_zero_rate": float(np.mean(actual == 0)),
    }


def _pinball(actual: np.ndarray, predicted: np.ndarray, quantile: float) -> float:
    error = actual - predicted
    return float(np.mean(np.maximum(quantile * error, (quantile - 1) * error)))


def _has_observed_snap(snap: dict[str, Any] | None) -> bool:
    return bool(
        snap is not None
        and float(snap["offense_snaps"] + snap["defense_snaps"] + snap["st_snaps"]) > 0
    )


def _position(value: object) -> str:
    normalized = str(value or "").strip().upper()
    return _POSITION_ALIASES.get(normalized, normalized)


def _identifier(value: object) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def _team_abbreviation(value: object) -> str:
    key = canonical_team_key(value)
    if key is None:
        raise NFLOpportunityContractError(f"unknown NFL team identity: {value!r}")
    return key.rsplit(":", 1)[1]


def _nonnegative_numeric(values: pd.Series, label: str) -> pd.Series:
    try:
        parsed = pd.to_numeric(values, errors="raise").astype(float)
    except (TypeError, ValueError) as exc:
        raise NFLOpportunityContractError(f"{label} must be numeric") from exc
    if not np.isfinite(parsed.to_numpy()).all() or (parsed < 0).any():
        raise NFLOpportunityContractError(f"{label} must be finite and nonnegative")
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
        raise NFLOpportunityContractError(f"{label} missing columns: " + ", ".join(missing))
    if frame.empty:
        raise NFLOpportunityContractError(f"{label} cannot be empty")


def _config_payload(config: NFLOpportunityConfig) -> dict[str, Any]:
    payload = asdict(config)
    payload["test_seasons"] = list(config.test_seasons)
    return payload


def _frame_sha256(frame: pd.DataFrame | None) -> str:
    if frame is None:
        return hashlib.sha256(b"not_provided").hexdigest()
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
    if len(canonical.columns):
        canonical = canonical.sort_values(list(canonical.columns), kind="mergesort").reset_index(
            drop=True
        )
    return hashlib.sha256(canonical.to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
