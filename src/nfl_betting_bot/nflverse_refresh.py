from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

import pandas as pd

from nfl_betting_bot.nflverse import NFLverseDownload, download_nflverse_asset


NFLVERSE_REFRESH_VERSION = "nflverse-current-season-refresh-v0.1.0"
NFLVERSE_REFRESH_ROLES = ("postgame", "overnight", "thursday_correction")
NFLVERSE_REFRESH_DATASETS = {
    "postgame": ("schedules", "pbp", "player_stats", "snap_counts"),
    "overnight": (
        "schedules",
        "pbp",
        "player_stats",
        "weekly_rosters",
        "rosters",
        "injuries",
        "depth_charts",
        "snap_counts",
    ),
    "thursday_correction": ("schedules", "pbp", "player_stats", "snap_counts"),
}
_IMMUTABLE_GRADING_DATASETS = frozenset({"schedules", "player_stats"})
_SCHEDULE_REQUIRED = {
    "game_id",
    "season",
    "game_type",
    "week",
    "gameday",
    "gametime",
    "home_team",
    "away_team",
    "home_score",
    "away_score",
}
_PBP_REQUIRED = {
    "game_id",
    "home_team",
    "away_team",
    "total_home_score",
    "total_away_score",
    "game_seconds_remaining",
}
_PLAYER_STATS_REQUIRED = {"game_id", "team", "player_id"}
_SNAP_COUNTS_REQUIRED = {
    "game_id",
    "team",
    "player",
    "offense_snaps",
    "defense_snaps",
}
_EASTERN = ZoneInfo("America/New_York")


class NFLverseRefreshContractError(ValueError):
    """Raised when a current-season refresh or completeness contract is invalid."""


@dataclass(frozen=True)
class NFLverseRefreshConfig:
    season: int
    postgame_delay_minutes: int = 270
    postgame_catchup_hours: int = 30
    overnight_hour_utc: int = 10
    thursday_correction_hour_utc: int = 13
    correction_catchup_hours: int = 72
    completeness_grace_hours: int = 36
    minimum_pbp_rows: int = 50
    minimum_player_stat_rows: int = 10
    minimum_snap_count_rows: int = 10

    def __post_init__(self) -> None:
        if self.season < 1999 or self.season > datetime.now(timezone.utc).year + 1:
            raise ValueError("season is outside supported nflverse bounds")
        if not 180 <= self.postgame_delay_minutes <= 720:
            raise ValueError("postgame_delay_minutes must be between 180 and 720")
        if not 1 <= self.postgame_catchup_hours <= 72:
            raise ValueError("postgame_catchup_hours must be between 1 and 72")
        for name in ("overnight_hour_utc", "thursday_correction_hour_utc"):
            if not 0 <= int(getattr(self, name)) <= 23:
                raise ValueError(f"{name} must be between 0 and 23")
        if not 24 <= self.correction_catchup_hours <= 168:
            raise ValueError("correction_catchup_hours must be between 24 and 168")
        if not 1 <= self.completeness_grace_hours <= 168:
            raise ValueError("completeness_grace_hours must be between 1 and 168")
        for name in (
            "minimum_pbp_rows",
            "minimum_player_stat_rows",
            "minimum_snap_count_rows",
        ):
            if int(getattr(self, name)) < 1:
                raise ValueError(f"{name} must be positive")


@dataclass(frozen=True)
class NFLverseRefreshJob:
    run_key: str
    role: str
    scheduled_for: datetime
    expires_at: datetime
    game_ids: tuple[str, ...]


@dataclass(frozen=True)
class NFLverseRefreshExecution:
    report_path: str
    report_sha256: str
    report: dict[str, Any]
    public_nflverse_requests_made: int
    reused_existing_report: bool


def plan_nflverse_refresh_jobs(
    schedules: pd.DataFrame,
    *,
    config: NFLverseRefreshConfig,
    as_of: datetime,
    completed_run_keys: Iterable[str] = (),
) -> tuple[NFLverseRefreshJob, ...]:
    """Plan coalesced current-season release refreshes without network access."""

    now = _aware_utc(as_of, "as_of")
    frame = _normalize_schedules(schedules, season=config.season)
    completed = set(completed_run_keys)
    jobs: list[NFLverseRefreshJob] = []
    postgame_groups: dict[datetime, list[str]] = {}
    kickoffs: list[datetime] = []
    for row in frame.itertuples(index=False):
        kickoff = _schedule_kickoff(row.gameday, row.gametime)
        kickoffs.append(kickoff)
        scheduled_for = kickoff + timedelta(minutes=config.postgame_delay_minutes)
        expires_at = scheduled_for + timedelta(hours=config.postgame_catchup_hours)
        if scheduled_for <= now < expires_at:
            postgame_groups.setdefault(scheduled_for, []).append(str(row.game_id))
    for scheduled_for, game_ids in sorted(postgame_groups.items()):
        run_key = _run_key(config.season, "postgame", scheduled_for)
        if run_key not in completed:
            jobs.append(
                NFLverseRefreshJob(
                    run_key=run_key,
                    role="postgame",
                    scheduled_for=scheduled_for,
                    expires_at=scheduled_for
                    + timedelta(hours=config.postgame_catchup_hours),
                    game_ids=tuple(sorted(game_ids)),
                )
            )

    active_season_window = min(kickoffs) - timedelta(days=7) <= now <= max(
        kickoffs
    ) + timedelta(days=7)
    if active_season_window:
        for day in _candidate_utc_dates(now, days=2):
            scheduled_for = datetime.combine(
                day,
                time(config.overnight_hour_utc),
                tzinfo=timezone.utc,
            )
            expires_at = scheduled_for + timedelta(hours=24)
            run_key = _run_key(config.season, "overnight", scheduled_for)
            if scheduled_for <= now < expires_at and run_key not in completed:
                jobs.append(
                    NFLverseRefreshJob(
                        run_key=run_key,
                        role="overnight",
                        scheduled_for=scheduled_for,
                        expires_at=expires_at,
                        game_ids=(),
                    )
                )

        thursday = now.date() - timedelta(days=(now.weekday() - 3) % 7)
        correction_at = datetime.combine(
            thursday,
            time(config.thursday_correction_hour_utc),
            tzinfo=timezone.utc,
        )
        correction_expires = correction_at + timedelta(
            hours=config.correction_catchup_hours
        )
        correction_key = _run_key(config.season, "thursday_correction", correction_at)
        if correction_at <= now < correction_expires and correction_key not in completed:
            jobs.append(
                NFLverseRefreshJob(
                    run_key=correction_key,
                    role="thursday_correction",
                    scheduled_for=correction_at,
                    expires_at=correction_expires,
                    game_ids=(),
                )
            )
    return tuple(sorted(jobs, key=lambda job: (job.scheduled_for, job.role, job.run_key)))


def audit_nflverse_game_completeness(
    schedules: pd.DataFrame,
    pbp: pd.DataFrame,
    player_stats: pd.DataFrame,
    snap_counts: pd.DataFrame,
    *,
    config: NFLverseRefreshConfig,
    as_of: datetime,
) -> dict[str, Any]:
    """Audit whether every finalized current-season game has all three label feeds."""

    now = _aware_utc(as_of, "as_of")
    schedule_frame = _normalize_schedules(schedules, season=config.season)
    _require_columns(pbp, _PBP_REQUIRED, "play-by-play")
    _require_columns(player_stats, _PLAYER_STATS_REQUIRED, "player stats")
    _require_columns(snap_counts, _SNAP_COUNTS_REQUIRED, "snap counts")
    for label, frame in (
        ("play-by-play", pbp),
        ("player stats", player_stats),
        ("snap counts", snap_counts),
    ):
        if frame["game_id"].isna().any():
            raise NFLverseRefreshContractError(f"{label} game_id values must be non-null")

    finalized = schedule_frame[
        schedule_frame["home_score"].notna() & schedule_frame["away_score"].notna()
    ].copy()
    games: list[dict[str, Any]] = []
    for row in finalized.sort_values(["gameday", "gametime", "game_id"]).itertuples(
        index=False
    ):
        game_id = str(row.game_id)
        expected_teams = {str(row.home_team), str(row.away_team)}
        home_score = int(row.home_score)
        away_score = int(row.away_score)
        kickoff = _schedule_kickoff(row.gameday, row.gametime)
        estimated_final = kickoff + timedelta(hours=4)
        hours_since_estimated_final = max(
            0.0, (now - estimated_final).total_seconds() / 3600
        )

        game_pbp = pbp[pbp["game_id"].astype(str) == game_id]
        pbp_teams = _teams(game_pbp, "home_team", "away_team")
        pbp_score_matches = _pbp_score_matches(
            game_pbp,
            home_score=home_score,
            away_score=away_score,
        )
        pbp_clock_final = _numeric_min(game_pbp.get("game_seconds_remaining")) == 0
        pbp_checks = {
            "minimum_rows": len(game_pbp) >= config.minimum_pbp_rows,
            "teams_match_schedule": pbp_teams == expected_teams,
            "final_score_matches_schedule": pbp_score_matches,
            "final_clock_present": pbp_clock_final,
        }

        game_stats = player_stats[player_stats["game_id"].astype(str) == game_id]
        identified_stats = game_stats[game_stats["player_id"].notna()]
        stats_teams = set(identified_stats["team"].dropna().astype(str))
        stats_checks = {
            "minimum_identified_rows": len(identified_stats)
            >= config.minimum_player_stat_rows,
            "teams_match_schedule": stats_teams == expected_teams,
        }

        game_snaps = snap_counts[snap_counts["game_id"].astype(str) == game_id]
        snap_teams = set(game_snaps["team"].dropna().astype(str))
        snap_checks = {
            "minimum_rows": len(game_snaps) >= config.minimum_snap_count_rows,
            "teams_match_schedule": snap_teams == expected_teams,
            "positive_offense_and_defense_totals": _positive_snap_totals(
                game_snaps,
                expected_teams=expected_teams,
            ),
        }
        feed_complete = {
            "pbp": all(pbp_checks.values()),
            "player_stats": all(stats_checks.values()),
            "snap_counts": all(snap_checks.values()),
        }
        complete = all(feed_complete.values())
        status = (
            "complete"
            if complete
            else "pending_within_grace"
            if hours_since_estimated_final <= config.completeness_grace_hours
            else "incomplete_overdue"
        )
        games.append(
            {
                "game_id": game_id,
                "season": int(row.season),
                "week": int(row.week),
                "game_type": str(row.game_type),
                "kickoff": kickoff.isoformat(),
                "home_team": str(row.home_team),
                "away_team": str(row.away_team),
                "home_score": home_score,
                "away_score": away_score,
                "hours_since_estimated_final": hours_since_estimated_final,
                "status": status,
                "feed_complete": feed_complete,
                "pbp": {"rows": len(game_pbp), "checks": pbp_checks},
                "player_stats": {
                    "rows": len(game_stats),
                    "identified_player_rows": len(identified_stats),
                    "anonymous_aggregate_rows": len(game_stats) - len(identified_stats),
                    "checks": stats_checks,
                },
                "snap_counts": {"rows": len(game_snaps), "checks": snap_checks},
            }
        )

    complete_games = sum(game["status"] == "complete" for game in games)
    pending_games = sum(game["status"] == "pending_within_grace" for game in games)
    overdue_games = sum(game["status"] == "incomplete_overdue" for game in games)
    return {
        "schema_version": 1,
        "refresh_version": NFLVERSE_REFRESH_VERSION,
        "season": config.season,
        "as_of": now.isoformat(),
        "config": asdict(config),
        "summary": {
            "final_games": len(games),
            "complete_games": complete_games,
            "pending_games": pending_games,
            "incomplete_overdue_games": overdue_games,
            "all_final_games_complete": bool(games) and complete_games == len(games),
            "pbp_complete_games": sum(game["feed_complete"]["pbp"] for game in games),
            "player_stats_complete_games": sum(
                game["feed_complete"]["player_stats"] for game in games
            ),
            "snap_counts_complete_games": sum(
                game["feed_complete"]["snap_counts"] for game in games
            ),
        },
        "games": games,
        "operating_mode": "data_collection_only",
        "stakes_enabled": False,
        "stake_units": 0,
        "sportsbook_provider_requests_made": 0,
        "paid_credits_used": 0,
    }


def execute_nflverse_refresh_job(
    job: NFLverseRefreshJob,
    *,
    output_dir: Path,
    config: NFLverseRefreshConfig,
    as_of: datetime,
    downloader: Callable[..., NFLverseDownload] = download_nflverse_asset,
) -> NFLverseRefreshExecution:
    """Download one role's public assets and save an immutable completeness report."""

    if job.role not in NFLVERSE_REFRESH_ROLES:
        raise NFLverseRefreshContractError(f"unsupported refresh role: {job.role}")
    if not job.run_key.startswith(f"nflverse:{config.season}:"):
        raise NFLverseRefreshContractError("refresh job does not match configured season")
    now = _aware_utc(as_of, "as_of")
    report_path = _report_path(output_dir, config.season, job)
    if report_path.exists():
        report = _load_json_object(report_path, "existing refresh report")
        if report.get("job", {}).get("run_key") != job.run_key:
            raise NFLverseRefreshContractError("existing refresh report run key drifted")
        return NFLverseRefreshExecution(
            report_path=str(report_path),
            report_sha256=_file_sha256(report_path),
            report=report,
            public_nflverse_requests_made=0,
            reused_existing_report=True,
        )
    scheduled_for = _aware_utc(job.scheduled_for, "job.scheduled_for")
    expires_at = _aware_utc(job.expires_at, "job.expires_at")
    if not scheduled_for <= now <= expires_at:
        raise NFLverseRefreshContractError("refresh job is outside its execution window")

    downloads: list[NFLverseDownload] = []
    for dataset in NFLVERSE_REFRESH_DATASETS[job.role]:
        season = None if dataset == "schedules" else config.season
        downloads.append(downloader(dataset, output_dir, season=season))
    download_records = [
        _download_report_record(download, output_dir=output_dir, season=config.season)
        for download in downloads
    ]
    by_dataset = {download.dataset: Path(download.local_path) for download in downloads}
    completeness = audit_nflverse_game_completeness(
        pd.read_parquet(by_dataset["schedules"]),
        pd.read_parquet(by_dataset["pbp"]),
        pd.read_parquet(by_dataset["player_stats"]),
        pd.read_parquet(by_dataset["snap_counts"]),
        config=config,
        as_of=now,
    )
    report = {
        **completeness,
        "job": {
            "run_key": job.run_key,
            "role": job.role,
            "scheduled_for": job.scheduled_for.isoformat(),
            "expires_at": job.expires_at.isoformat(),
            "game_ids": list(job.game_ids),
        },
        "downloads": download_records,
        "public_nflverse_requests_made": len(downloads),
    }
    _create_json(report_path, report)
    latest_path = report_path.parents[1] / "latest.json"
    _atomic_write_json(latest_path, report)
    return NFLverseRefreshExecution(
        report_path=str(report_path),
        report_sha256=_file_sha256(report_path),
        report=report,
        public_nflverse_requests_made=len(downloads),
        reused_existing_report=False,
    )


def run_nflverse_refresh_scheduler_cycle(
    *,
    output_dir: Path,
    config: NFLverseRefreshConfig,
    as_of: datetime,
    downloader: Callable[..., NFLverseDownload] = download_nflverse_asset,
) -> dict[str, Any]:
    """Run every currently due job once using a persistent local run ledger."""

    now = _aware_utc(as_of, "as_of")
    state_path = _state_path(output_dir, config.season)
    state = load_nflverse_refresh_state(state_path, season=config.season)
    schedule_path = output_dir / "schedules" / "games.parquet"
    bootstrap_requests = 0
    if not schedule_path.is_file():
        schedule_download = downloader("schedules", output_dir, season=None)
        schedule_path = Path(schedule_download.local_path)
        bootstrap_requests = 1
    schedules = pd.read_parquet(schedule_path)
    jobs = plan_nflverse_refresh_jobs(
        schedules,
        config=config,
        as_of=now,
        completed_run_keys=state["completed_runs"],
    )
    executions: list[NFLverseRefreshExecution] = []
    for job in jobs:
        execution = execute_nflverse_refresh_job(
            job,
            output_dir=output_dir,
            config=config,
            as_of=now,
            downloader=downloader,
        )
        executions.append(execution)
        state["completed_runs"][job.run_key] = {
            "role": job.role,
            "scheduled_for": job.scheduled_for.isoformat(),
            "completed_at": now.isoformat(),
            "report_path": execution.report_path,
            "report_sha256": execution.report_sha256,
        }
        state["updated_at"] = now.isoformat()
        save_nflverse_refresh_state(state_path, state)
    public_requests = bootstrap_requests + sum(
        execution.public_nflverse_requests_made for execution in executions
    )
    return {
        "schema_version": 1,
        "refresh_version": NFLVERSE_REFRESH_VERSION,
        "season": config.season,
        "as_of": now.isoformat(),
        "due_jobs": len(jobs),
        "executed_jobs": [
            {
                "run_key": job.run_key,
                "role": job.role,
                "report_path": execution.report_path,
                "report_sha256": execution.report_sha256,
                "reused_existing_report": execution.reused_existing_report,
                "completeness": execution.report["summary"],
            }
            for job, execution in zip(jobs, executions, strict=True)
        ],
        "state_path": str(state_path),
        "public_nflverse_requests_made": public_requests,
        "sportsbook_provider_requests_made": 0,
        "paid_credits_used": 0,
        "stakes_enabled": False,
        "stake_units": 0,
    }


def load_nflverse_refresh_state(path: Path, *, season: int) -> dict[str, Any]:
    if not path.exists():
        return {
            "schema_version": 1,
            "refresh_version": NFLVERSE_REFRESH_VERSION,
            "season": season,
            "updated_at": None,
            "completed_runs": {},
        }
    state = _load_json_object(path, "refresh state")
    if state.get("schema_version") != 1:
        raise NFLverseRefreshContractError("refresh state schema version drifted")
    if state.get("refresh_version") != NFLVERSE_REFRESH_VERSION:
        raise NFLverseRefreshContractError("refresh state version drifted")
    if state.get("season") != season:
        raise NFLverseRefreshContractError("refresh state season drifted")
    if not isinstance(state.get("completed_runs"), dict):
        raise NFLverseRefreshContractError("refresh state completed_runs must be an object")
    return state


def save_nflverse_refresh_state(path: Path, state: dict[str, Any]) -> None:
    _atomic_write_json(path, state)


def _normalize_schedules(schedules: pd.DataFrame, *, season: int) -> pd.DataFrame:
    _require_columns(schedules, _SCHEDULE_REQUIRED, "schedules")
    frame = schedules.copy()
    if frame["game_id"].isna().any() or frame["game_id"].astype(str).duplicated().any():
        raise NFLverseRefreshContractError(
            "schedule game_id values must be non-null and unique"
        )
    frame["season"] = pd.to_numeric(frame["season"], errors="raise").astype(int)
    frame["week"] = pd.to_numeric(frame["week"], errors="raise").astype(int)
    frame = frame[
        (frame["season"] == season)
        & frame["game_type"].astype(str).str.upper().isin({"REG", "POST"})
    ].copy()
    if frame.empty:
        raise NFLverseRefreshContractError(
            f"schedules contain no regular/postseason games for {season}"
        )
    if (frame["home_team"].astype(str) == frame["away_team"].astype(str)).any():
        raise NFLverseRefreshContractError("schedule home and away teams must differ")
    return frame


def _schedule_kickoff(gameday: object, gametime: object) -> datetime:
    try:
        day = date.fromisoformat(str(gameday)[:10])
    except ValueError as exc:
        raise NFLverseRefreshContractError("invalid nflverse gameday") from exc
    raw_time = str(gametime or "").strip()
    parsed_time: time | None = None
    for pattern in ("%H:%M", "%H:%M:%S", "%I:%M %p"):
        try:
            parsed_time = datetime.strptime(raw_time, pattern).time()
            break
        except ValueError:
            continue
    if parsed_time is None:
        raise NFLverseRefreshContractError(
            f"invalid nflverse gametime: {raw_time!r}"
        )
    return datetime.combine(day, parsed_time, tzinfo=_EASTERN).astimezone(timezone.utc)


def _candidate_utc_dates(as_of: datetime, *, days: int) -> tuple[date, ...]:
    return tuple(as_of.date() - timedelta(days=offset) for offset in range(days))


def _run_key(season: int, role: str, scheduled_for: datetime) -> str:
    return f"nflverse:{season}:{role}:{scheduled_for.astimezone(timezone.utc).isoformat()}"


def _teams(frame: pd.DataFrame, home_column: str, away_column: str) -> set[str]:
    if frame.empty:
        return set()
    return set(frame[home_column].dropna().astype(str)) | set(
        frame[away_column].dropna().astype(str)
    )


def _pbp_score_matches(
    frame: pd.DataFrame,
    *,
    home_score: int,
    away_score: int,
) -> bool:
    if frame.empty:
        return False
    observed_home = _numeric_max(frame["total_home_score"])
    observed_away = _numeric_max(frame["total_away_score"])
    return observed_home == home_score and observed_away == away_score


def _numeric_min(values: pd.Series | None) -> float | None:
    if values is None or values.empty:
        return None
    numeric = pd.to_numeric(values, errors="coerce").dropna()
    return float(numeric.min()) if not numeric.empty else None


def _numeric_max(values: pd.Series | None) -> float | None:
    if values is None or values.empty:
        return None
    numeric = pd.to_numeric(values, errors="coerce").dropna()
    return float(numeric.max()) if not numeric.empty else None


def _positive_snap_totals(
    frame: pd.DataFrame,
    *,
    expected_teams: set[str],
) -> bool:
    if frame.empty:
        return False
    normalized = frame.copy()
    normalized["offense_snaps"] = pd.to_numeric(
        normalized["offense_snaps"], errors="coerce"
    ).fillna(0)
    normalized["defense_snaps"] = pd.to_numeric(
        normalized["defense_snaps"], errors="coerce"
    ).fillna(0)
    totals = normalized.groupby(normalized["team"].astype(str))[
        ["offense_snaps", "defense_snaps"]
    ].sum()
    return all(
        team in totals.index
        and float(totals.loc[team, "offense_snaps"]) > 0
        and float(totals.loc[team, "defense_snaps"]) > 0
        for team in expected_teams
    )


def _require_columns(frame: pd.DataFrame, required: set[str], label: str) -> None:
    missing = sorted(required - set(frame.columns))
    if missing:
        raise NFLverseRefreshContractError(
            f"{label} missing required columns: " + ", ".join(missing)
        )


def _aware_utc(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise NFLverseRefreshContractError(f"{label} must include a timezone")
    return value.astimezone(timezone.utc)


def _state_path(output_dir: Path, season: int) -> Path:
    return output_dir / "current_season" / str(season) / "refresh-state.json"


def _report_path(output_dir: Path, season: int, job: NFLverseRefreshJob) -> Path:
    suffix = hashlib.sha256(job.run_key.encode()).hexdigest()[:12]
    return (
        output_dir
        / "current_season"
        / str(season)
        / "audits"
        / job.role
        / f"{job.scheduled_for:%Y%m%dT%H%M%SZ}-{suffix}.json"
    )


def _create_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise NFLverseRefreshContractError(
            f"refresh report already exists: {path}"
        ) from exc


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temp_path = Path(handle.name)
        json.dump(payload, handle, indent=2, sort_keys=True, default=str)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temp_path.replace(path)


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise NFLverseRefreshContractError(f"cannot read {label}: {path}") from exc
    if not isinstance(value, dict):
        raise NFLverseRefreshContractError(f"{label} must contain a JSON object")
    return value


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _download_report_record(
    download: NFLverseDownload,
    *,
    output_dir: Path,
    season: int,
) -> dict[str, Any]:
    record = {
        **asdict(download),
        "local_relative_path": str(Path(download.local_path).relative_to(output_dir)),
    }
    source = Path(download.local_path)
    if not source.is_file() or _file_sha256(source) != download.sha256:
        raise NFLverseRefreshContractError(
            f"downloaded {download.dataset} asset does not match its manifest hash"
        )
    if download.dataset not in _IMMUTABLE_GRADING_DATASETS:
        return record
    suffix = source.suffix.lower() or ".bin"
    immutable = (
        output_dir
        / "current_season"
        / str(season)
        / "grading_assets"
        / download.dataset
        / f"{download.sha256}{suffix}"
    )
    immutable.parent.mkdir(parents=True, exist_ok=True)
    if immutable.exists():
        if _file_sha256(immutable) != download.sha256:
            raise NFLverseRefreshContractError(
                f"immutable {download.dataset} grading asset hash drifted"
            )
    else:
        with tempfile.NamedTemporaryFile(
            dir=immutable.parent,
            prefix=f".{immutable.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
        try:
            shutil.copyfile(source, temporary)
            if _file_sha256(temporary) != download.sha256:
                raise NFLverseRefreshContractError(
                    f"immutable {download.dataset} grading copy hash drifted"
                )
            temporary.replace(immutable)
        finally:
            if temporary.exists():
                temporary.unlink()
    return {
        **record,
        "immutable_path": str(immutable),
        "immutable_relative_path": str(immutable.relative_to(output_dir)),
    }
