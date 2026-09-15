from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Protocol

import pandas as pd

from nfl_betting_bot.features import NFL_FEATURE_VERSION
from nfl_betting_bot.identity import canonical_team_key
from nfl_betting_bot.pregame_features import (
    NFL_PREGAME_FEATURE_VERSION,
    nfl_pregame_feature_sha256,
    nfl_pregame_source_manifest_sha256,
)
from nfl_betting_bot.walk_forward import (
    NFL_PHASE4_MARKET_COLUMNS,
    NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS,
    NFL_PHASE4_MISSINGNESS_COLUMNS,
    NFL_PHASE4_MODEL_FEATURE_COLUMNS,
    nfl_walk_forward_input_sha256,
    validate_nfl_walk_forward_frame,
)


NFL_PHASE4_EVIDENCE_INPUT_VERSION = "nfl-phase4-evidence-input-v0.1.0"
_SCHEDULE_REQUIRED_COLUMNS = frozenset(
    {
        "game_id",
        "season",
        "game_type",
        "week",
        "gameday",
        "away_team",
        "home_team",
        "away_score",
        "home_score",
    }
)
_SNAPSHOT_REQUIRED_FIELDS = frozenset(
    {
        "canonical_event_id",
        "event_provider",
        "nflverse_game_id",
        "season",
        "week",
        "event_date",
        "scheduled_start",
        "home_participant_key",
        "away_participant_key",
        "sport_key",
        "feature_version",
        "cutoff_role",
        "as_of",
        "source_cutoff",
        "features",
        "missingness",
        "leakage_safe",
        "canonical_event_start",
        "context_source_cutoff",
        "market_source_cutoff",
        "baseline_source_cutoff",
        "source_manifest",
        "source_manifest_sha256",
        "feature_sha256",
        "operating_mode",
    }
)


class NFLPhase4EvidenceError(ValueError):
    """Raised when stored evidence cannot satisfy the Phase 4 input contract."""


class NFLPhase4EvidenceStore(Protocol):
    def fetch_nfl_walk_forward_feature_snapshots(
        self,
        *,
        start_season: int | None = None,
        end_season: int | None = None,
        include_release_test: bool = False,
    ) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class NFLPhase4EvidenceAssembly:
    frame: pd.DataFrame
    report: dict[str, Any]


@dataclass(frozen=True)
class NFLPhase4EvidenceFiles:
    output_dir: str
    input_path: str
    manifest_path: str
    input_file_sha256: str
    manifest_sha256: str


def audit_nfl_phase4_evidence_inventory(
    snapshot_rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Summarize local immutable inputs without claiming statistical qualification."""

    rows = list(snapshot_rows)
    roles: dict[str, int] = {}
    seasons: dict[str, int] = {}
    events: set[str] = set()
    market_available = {"moneyline": 0, "spread": 0, "total": 0}
    for row in rows:
        missing = sorted(_SNAPSHOT_REQUIRED_FIELDS - row.keys())
        if missing:
            raise NFLPhase4EvidenceError(
                "stored feature snapshot missing fields: " + ", ".join(missing)
            )
        role = str(row["cutoff_role"])
        season = str(int(row["season"]))
        roles[role] = roles.get(role, 0) + 1
        seasons[season] = seasons.get(season, 0) + 1
        events.add(str(row["canonical_event_id"]))
        missingness = _dict(row["missingness"], "missingness")
        for market in market_available:
            if missingness.get(f"market_{market}") is False:
                market_available[market] += 1
    blockers: list[str] = []
    if not rows:
        blockers.append("no_stored_nfl_v0_2_feature_snapshots")
    if len(seasons) < 2:
        blockers.append("fewer_than_two_seasons_with_timestamp_matched_features")
    for market, count in market_available.items():
        if count == 0:
            blockers.append(f"no_timestamp_matched_{market}_features")
    return {
        "schema_version": 1,
        "evidence_input_version": NFL_PHASE4_EVIDENCE_INPUT_VERSION,
        "snapshot_rows": len(rows),
        "events": len(events),
        "rows_by_role": dict(sorted(roles.items())),
        "rows_by_season": dict(sorted(seasons.items())),
        "market_available_rows": market_available,
        "ready_for_outcome_assembly": not blockers,
        "blockers": blockers,
        "statistical_gates_evaluated": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "operating_mode": "zero_stake_shadow",
        "stake_units": 0,
    }


def load_nflverse_schedule_outcomes(path: Path) -> pd.DataFrame:
    """Load only the nflverse fields used as identities and realized labels."""

    if path.suffix.lower() == ".parquet":
        frame = pd.read_parquet(path)
    elif path.suffix.lower() == ".csv":
        frame = pd.read_csv(path)
    else:
        raise NFLPhase4EvidenceError("nflverse schedules must be parquet or CSV")
    missing = sorted(_SCHEDULE_REQUIRED_COLUMNS - set(frame.columns))
    if missing:
        raise NFLPhase4EvidenceError(
            "nflverse schedules missing outcome columns: " + ", ".join(missing)
        )
    return frame[list(sorted(_SCHEDULE_REQUIRED_COLUMNS))].copy()


def assemble_nfl_phase4_evidence(
    snapshot_rows: Iterable[dict[str, Any]],
    schedule_outcomes: pd.DataFrame,
) -> NFLPhase4EvidenceAssembly:
    """Join immutable stored features to nflverse outcomes without reading schedule lines."""

    snapshots = list(snapshot_rows)
    if not snapshots:
        raise NFLPhase4EvidenceError("no stored NFL v0.2 feature snapshots are available")
    outcomes = _normalize_schedule_outcomes(schedule_outcomes)
    outcome_by_id = {
        str(row.game_id): row for row in outcomes.itertuples(index=False, name="Outcome")
    }
    assembled: list[dict[str, Any]] = []
    pending_event_ids: set[str] = set()

    for snapshot in snapshots:
        missing = sorted(_SNAPSHOT_REQUIRED_FIELDS - snapshot.keys())
        if missing:
            raise NFLPhase4EvidenceError(
                "stored feature snapshot missing fields: " + ", ".join(missing)
            )
        game_id = str(snapshot["nflverse_game_id"])
        outcome = outcome_by_id.get(game_id)
        if outcome is None:
            pending_event_ids.add(game_id)
            continue
        assembled.append(_assemble_row(snapshot, outcome))

    if not assembled:
        raise NFLPhase4EvidenceError(
            "no stored NFL feature snapshots have completed nflverse outcomes"
        )
    canonical = validate_nfl_walk_forward_frame(pd.DataFrame(assembled))
    role_counts = {
        str(role): int(count)
        for role, count in canonical.groupby("cutoff_role", sort=True).size().items()
    }
    season_counts = {
        str(int(season)): int(count)
        for season, count in canonical.groupby("season", sort=True).size().items()
    }
    availability = {
        market.removeprefix("missing_market_"): float(
            1.0 - canonical[market].astype(bool).mean()
        )
        for market in NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS
    }
    report = {
        "schema_version": 1,
        "evidence_input_version": NFL_PHASE4_EVIDENCE_INPUT_VERSION,
        "feature_version": NFL_PREGAME_FEATURE_VERSION,
        "baseline_feature_version": NFL_FEATURE_VERSION,
        "snapshot_rows_seen": len(snapshots),
        "completed_rows": len(canonical),
        "completed_events": int(canonical["canonical_event_id"].nunique()),
        "pending_event_count": len(pending_event_ids),
        "pending_event_ids_sha256": _sha256(sorted(pending_event_ids)),
        "rows_by_role": role_counts,
        "rows_by_season": season_counts,
        "market_availability": availability,
        "canonical_input_sha256": nfl_walk_forward_input_sha256(canonical),
        "nflverse_schedule_lines_used_as_prices": False,
        "provider_requests_made": 0,
        "paid_credits_used": 0,
        "operating_mode": "zero_stake_shadow",
        "stake_units": 0,
    }
    return NFLPhase4EvidenceAssembly(frame=canonical, report=report)


def collect_nfl_phase4_evidence(
    store: NFLPhase4EvidenceStore,
    *,
    schedule_outcomes: pd.DataFrame,
    start_season: int | None = None,
    end_season: int | None = None,
) -> NFLPhase4EvidenceAssembly:
    """Read immutable local storage and assemble an offline evaluation frame."""

    rows = store.fetch_nfl_walk_forward_feature_snapshots(
        start_season=start_season,
        end_season=end_season,
    )
    return assemble_nfl_phase4_evidence(rows, schedule_outcomes)


def save_nfl_phase4_evidence(
    assembly: NFLPhase4EvidenceAssembly,
    output_dir: Path,
    *,
    source_commit: str,
) -> NFLPhase4EvidenceFiles:
    """Write a create-once, sanitized Phase 4 input and provenance manifest."""

    if not source_commit or len(source_commit) != 40:
        raise NFLPhase4EvidenceError("an exact 40-character source commit is required")
    output_dir.mkdir(parents=True, exist_ok=False)
    input_path = output_dir / "pregame-v0.2.csv"
    manifest_path = output_dir / "input-manifest.json"
    assembly.frame.to_csv(input_path, index=False, lineterminator="\n")
    input_file_sha256 = _file_sha256(input_path)
    manifest = {
        **assembly.report,
        "source_commit": source_commit,
        "input_file": input_path.name,
        "input_file_sha256": input_file_sha256,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return NFLPhase4EvidenceFiles(
        output_dir=str(output_dir),
        input_path=str(input_path),
        manifest_path=str(manifest_path),
        input_file_sha256=input_file_sha256,
        manifest_sha256=_file_sha256(manifest_path),
    )


def _normalize_schedule_outcomes(frame: pd.DataFrame) -> pd.DataFrame:
    missing = sorted(_SCHEDULE_REQUIRED_COLUMNS - set(frame.columns))
    if missing:
        raise NFLPhase4EvidenceError(
            "nflverse schedules missing outcome columns: " + ", ".join(missing)
        )
    selected = frame[list(sorted(_SCHEDULE_REQUIRED_COLUMNS))].copy()
    selected = selected[selected["game_type"].astype(str) == "REG"]
    selected["home_score"] = pd.to_numeric(selected["home_score"], errors="coerce")
    selected["away_score"] = pd.to_numeric(selected["away_score"], errors="coerce")
    selected = selected[selected[["home_score", "away_score"]].notna().all(axis=1)]
    if selected["game_id"].astype(str).duplicated().any():
        raise NFLPhase4EvidenceError("nflverse schedules contain duplicate completed game IDs")
    if not selected.empty:
        scores = selected[["home_score", "away_score"]].to_numpy(dtype=float)
        if not all(math.isfinite(float(value)) and value >= 0 for value in scores.flat):
            raise NFLPhase4EvidenceError("nflverse outcomes contain invalid scores")
    return selected.sort_values(["gameday", "game_id"]).reset_index(drop=True)


def _assemble_row(snapshot: dict[str, Any], outcome: Any) -> dict[str, Any]:
    if snapshot["event_provider"] != "nflverse" or snapshot["sport_key"] != "nfl":
        raise NFLPhase4EvidenceError("Phase 4 evidence requires nflverse canonical NFL events")
    if snapshot["feature_version"] != NFL_PREGAME_FEATURE_VERSION:
        raise NFLPhase4EvidenceError("stored feature version drifted")
    event_id = str(snapshot["canonical_event_id"])
    role = str(snapshot["cutoff_role"])
    as_of = _aware(snapshot["as_of"], "snapshot.as_of")
    event_start = _aware(snapshot["canonical_event_start"], "snapshot.canonical_event_start")
    if _aware(snapshot["scheduled_start"], "event.scheduled_start") != event_start:
        raise NFLPhase4EvidenceError("stored feature kickoff differs from canonical event")

    source_manifest = _dict(snapshot["source_manifest"], "source_manifest")
    source_hash = nfl_pregame_source_manifest_sha256(source_manifest)
    if source_hash != str(snapshot["source_manifest_sha256"]):
        raise NFLPhase4EvidenceError("stored source manifest hash mismatch")
    features = _dict(snapshot["features"], "features")
    missingness = _dict(snapshot["missingness"], "missingness")
    feature_hash = nfl_pregame_feature_sha256(
        event_id=event_id,
        cutoff_role=role,
        as_of=as_of,
        features=features,
        missingness=missingness,
        source_manifest_sha256=source_hash,
    )
    if feature_hash != str(snapshot["feature_sha256"]):
        raise NFLPhase4EvidenceError("stored feature hash mismatch")
    _validate_manifest(source_manifest, event_id=event_id, role=role, as_of=as_of)

    expected_home = canonical_team_key(outcome.home_team)
    expected_away = canonical_team_key(outcome.away_team)
    if expected_home is None or expected_away is None:
        raise NFLPhase4EvidenceError("nflverse outcome contains an unknown team")
    if snapshot["home_participant_key"] != expected_home:
        raise NFLPhase4EvidenceError("home identity differs between snapshot and nflverse")
    if snapshot["away_participant_key"] != expected_away:
        raise NFLPhase4EvidenceError("away identity differs between snapshot and nflverse")
    if int(snapshot["season"]) != int(outcome.season) or int(snapshot["week"]) != int(
        outcome.week
    ):
        raise NFLPhase4EvidenceError("season/week differs between snapshot and nflverse")
    if pd.Timestamp(snapshot["event_date"]).date() != pd.Timestamp(outcome.gameday).date():
        raise NFLPhase4EvidenceError("event date differs between snapshot and nflverse")

    required_features = tuple(
        dict.fromkeys(
            (
                *(
                    column
                    for column in NFL_PHASE4_MODEL_FEATURE_COLUMNS
                    if column not in NFL_PHASE4_MISSINGNESS_COLUMNS
                ),
                *NFL_PHASE4_MARKET_COLUMNS,
            )
        )
    )
    missing_features = sorted(set(required_features) - features.keys())
    if missing_features:
        raise NFLPhase4EvidenceError(
            "stored snapshot missing model features: " + ", ".join(missing_features)
        )
    required_missingness = {
        column.removeprefix("missing_")
        for column in (*NFL_PHASE4_MISSINGNESS_COLUMNS, *NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS)
    }
    missing_flags = sorted(required_missingness - missingness.keys())
    if missing_flags:
        raise NFLPhase4EvidenceError(
            "stored snapshot missing availability flags: " + ", ".join(missing_flags)
        )
    market_is_available = any(
        not bool(missingness[column.removeprefix("missing_")])
        for column in NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS
    )
    market_manifest = source_manifest.get("market_quotes")
    if market_is_available and (
        not isinstance(market_manifest, list)
        or not market_manifest
        or any(not str(item).startswith("the_odds_api:") for item in market_manifest)
    ):
        raise NFLPhase4EvidenceError(
            "available market features lack The Odds API quote provenance"
        )

    home_score = int(outcome.home_score)
    away_score = int(outcome.away_score)
    home_margin = home_score - away_score
    row: dict[str, Any] = {
        "canonical_event_id": event_id,
        "nflverse_game_id": str(outcome.game_id),
        "season": int(outcome.season),
        "week": int(outcome.week),
        "game_date": _utc_date(outcome.gameday),
        "home_team": str(outcome.home_team),
        "away_team": str(outcome.away_team),
        "canonical_event_start": event_start,
        "cutoff_role": role,
        "as_of": as_of,
        "source_cutoff": snapshot["source_cutoff"],
        "context_source_cutoff": snapshot["context_source_cutoff"],
        "market_source_cutoff": snapshot["market_source_cutoff"],
        "baseline_source_cutoff": snapshot["baseline_source_cutoff"],
        "feature_version": snapshot["feature_version"],
        "baseline_feature_version": source_manifest.get("baseline", {}).get(
            "feature_version"
        ),
        "source_manifest_sha256": source_hash,
        "feature_sha256": feature_hash,
        "operating_mode": snapshot["operating_mode"],
        "leakage_safe": snapshot["leakage_safe"],
        "nflverse_schedule_lines_used_as_prices": False,
        "market_price_source": "sports_market_quotes",
        "market_snapshot_role": role,
        "home_margin": home_margin,
        "total_points": home_score + away_score,
        "label_home_win": int(home_margin > 0),
        "label_away_win": int(home_margin < 0),
        "label_tie": int(home_margin == 0),
        **{column: features[column] for column in required_features},
    }
    row.update(
        {
            column: bool(missingness[column.removeprefix("missing_")])
            for column in (*NFL_PHASE4_MISSINGNESS_COLUMNS, *NFL_PHASE4_MARKET_MISSINGNESS_COLUMNS)
        }
    )
    return row


def _validate_manifest(
    manifest: dict[str, Any], *, event_id: str, role: str, as_of: pd.Timestamp
) -> None:
    if manifest.get("canonical_event_id") != event_id:
        raise NFLPhase4EvidenceError("source manifest event identity mismatch")
    if manifest.get("cutoff_role") != role:
        raise NFLPhase4EvidenceError("source manifest cutoff role mismatch")
    if _aware(manifest.get("as_of"), "source_manifest.as_of") != as_of:
        raise NFLPhase4EvidenceError("source manifest cutoff timestamp mismatch")
    if manifest.get("nflverse_schedule_lines_used_as_prices") is not False:
        raise NFLPhase4EvidenceError("source manifest permits nflverse schedule lines as prices")
    baseline = manifest.get("baseline")
    if not isinstance(baseline, dict) or baseline.get("feature_version") != NFL_FEATURE_VERSION:
        raise NFLPhase4EvidenceError("source manifest baseline version drifted")


def _aware(value: object, label: str) -> pd.Timestamp:
    try:
        parsed = pd.Timestamp(value)
    except (TypeError, ValueError) as exc:
        raise NFLPhase4EvidenceError(f"{label} is not a timestamp") from exc
    if parsed.tzinfo is None:
        raise NFLPhase4EvidenceError(f"{label} must include a timezone")
    return parsed.tz_convert("UTC")


def _utc_date(value: object) -> pd.Timestamp:
    parsed = pd.Timestamp(value)
    if parsed.tzinfo is None:
        return parsed.tz_localize("UTC").normalize()
    return parsed.tz_convert("UTC").normalize()


def _dict(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise NFLPhase4EvidenceError(f"{label} must be an object")
    return value


def _sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
