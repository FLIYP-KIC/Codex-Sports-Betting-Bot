from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from nfl_betting_bot.cli import app
from nfl_betting_bot.nflverse import NFLverseDownload, nflverse_asset
from nfl_betting_bot.nflverse_refresh import (
    NFLverseRefreshConfig,
    NFLverseRefreshContractError,
    NFLverseRefreshJob,
    audit_nflverse_game_completeness,
    execute_nflverse_refresh_job,
    load_nflverse_refresh_state,
    plan_nflverse_refresh_jobs,
    run_nflverse_refresh_scheduler_cycle,
    save_nflverse_refresh_state,
)


AS_OF = datetime(2026, 9, 15, 22, tzinfo=timezone.utc)


def test_planner_coalesces_postgame_and_schedules_daily_refresh() -> None:
    schedules = _schedules(final=False)
    second = schedules.iloc[0].copy()
    second["game_id"] = "2026_01_BUF_NYJ"
    second["away_team"] = "BUF"
    second["home_team"] = "NYJ"
    schedules = pd.concat([schedules, pd.DataFrame([second])], ignore_index=True)
    config = NFLverseRefreshConfig(season=2026)

    jobs = plan_nflverse_refresh_jobs(schedules, config=config, as_of=AS_OF)

    assert [job.role for job in jobs] == ["overnight", "postgame"]
    postgame = next(job for job in jobs if job.role == "postgame")
    assert postgame.game_ids == ("2026_01_BUF_NYJ", "2026_01_CHI_CAR")
    assert postgame.scheduled_for == datetime(2026, 9, 15, 21, 30, tzinfo=timezone.utc)
    assert plan_nflverse_refresh_jobs(
        schedules,
        config=config,
        as_of=AS_OF,
        completed_run_keys={job.run_key for job in jobs},
    ) == ()


def test_planner_adds_distinct_thursday_correction() -> None:
    jobs = plan_nflverse_refresh_jobs(
        _schedules(final=False),
        config=NFLverseRefreshConfig(season=2026),
        as_of=datetime(2026, 9, 17, 14, tzinfo=timezone.utc),
    )

    assert "thursday_correction" in {job.role for job in jobs}


def test_completeness_requires_all_three_game_feeds() -> None:
    config = NFLverseRefreshConfig(season=2026)
    player_stats = pd.concat(
        [
            _player_stats(),
            pd.DataFrame(
                [
                    {
                        "game_id": "2026_01_CHI_CAR",
                        "team": "CAR",
                        "player_id": None,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )

    report = audit_nflverse_game_completeness(
        _schedules(),
        _pbp(),
        player_stats,
        _snap_counts(),
        config=config,
        as_of=AS_OF,
    )

    assert report["summary"] == {
        "final_games": 1,
        "complete_games": 1,
        "pending_games": 0,
        "incomplete_overdue_games": 0,
        "all_final_games_complete": True,
        "pbp_complete_games": 1,
        "player_stats_complete_games": 1,
        "snap_counts_complete_games": 1,
    }
    assert report["games"][0]["status"] == "complete"
    assert report["games"][0]["player_stats"]["anonymous_aggregate_rows"] == 1
    assert report["sportsbook_provider_requests_made"] == 0
    assert report["paid_credits_used"] == 0


def test_missing_feed_is_pending_then_becomes_overdue() -> None:
    config = NFLverseRefreshConfig(season=2026, completeness_grace_hours=36)
    empty_snaps = _snap_counts().iloc[0:0]

    pending = audit_nflverse_game_completeness(
        _schedules(),
        _pbp(),
        _player_stats(),
        empty_snaps,
        config=config,
        as_of=datetime(2026, 9, 15, 20, tzinfo=timezone.utc),
    )
    overdue = audit_nflverse_game_completeness(
        _schedules(),
        _pbp(),
        _player_stats(),
        empty_snaps,
        config=config,
        as_of=datetime(2026, 9, 17, 22, tzinfo=timezone.utc),
    )

    assert pending["games"][0]["status"] == "pending_within_grace"
    assert overdue["games"][0]["status"] == "incomplete_overdue"
    assert overdue["games"][0]["feed_complete"]["snap_counts"] is False


def test_score_drift_and_schema_drift_fail_closed() -> None:
    changed = _pbp()
    changed["total_home_score"] = 99
    report = audit_nflverse_game_completeness(
        _schedules(),
        changed,
        _player_stats(),
        _snap_counts(),
        config=NFLverseRefreshConfig(season=2026),
        as_of=AS_OF,
    )
    assert report["games"][0]["pbp"]["checks"]["final_score_matches_schedule"] is False

    with pytest.raises(NFLverseRefreshContractError, match="player stats missing"):
        audit_nflverse_game_completeness(
            _schedules(),
            _pbp(),
            _player_stats().drop(columns="game_id"),
            _snap_counts(),
            config=NFLverseRefreshConfig(season=2026),
            as_of=AS_OF,
        )


def test_refresh_execution_is_manifested_and_idempotent(tmp_path: Path) -> None:
    calls: list[str] = []

    def downloader(dataset: str, output_dir: Path, *, season: int | None):
        calls.append(dataset)
        asset = nflverse_asset(dataset, season=season)
        directory = output_dir / dataset
        if season is not None:
            directory /= str(season)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / asset.filename
        frame = {
            "schedules": _schedules(),
            "pbp": _pbp(),
            "player_stats": _player_stats(),
            "snap_counts": _snap_counts(),
        }[dataset]
        frame.to_parquet(path, index=False)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return NFLverseDownload(
            dataset=dataset,
            season=season,
            source_url=asset.url,
            local_path=str(path),
            sha256=digest,
            bytes=path.stat().st_size,
            fetched_at=AS_OF.isoformat(),
            manifest_path=str(directory / "manifest.json"),
        )

    job = NFLverseRefreshJob(
        run_key="nflverse:2026:postgame:2026-09-15T21:30:00+00:00",
        role="postgame",
        scheduled_for=AS_OF - timedelta(minutes=30),
        expires_at=AS_OF + timedelta(hours=24),
        game_ids=("2026_01_CHI_CAR",),
    )
    config = NFLverseRefreshConfig(season=2026)

    first = execute_nflverse_refresh_job(
        job,
        output_dir=tmp_path,
        config=config,
        as_of=AS_OF,
        downloader=downloader,
    )
    second = execute_nflverse_refresh_job(
        job,
        output_dir=tmp_path,
        config=config,
        as_of=AS_OF,
        downloader=downloader,
    )

    assert calls == ["schedules", "pbp", "player_stats", "snap_counts"]
    assert first.report["summary"]["all_final_games_complete"] is True
    assert first.public_nflverse_requests_made == 4
    assert second.reused_existing_report is True
    assert second.public_nflverse_requests_made == 0
    assert second.report_sha256 == first.report_sha256
    assert Path(first.report_path).is_file()
    grading_downloads = {
        row["dataset"]: row
        for row in first.report["downloads"]
        if row["dataset"] in {"schedules", "player_stats"}
    }
    assert set(grading_downloads) == {"schedules", "player_stats"}
    for row in grading_downloads.values():
        immutable = Path(row["immutable_path"])
        assert immutable.is_file()
        assert hashlib.sha256(immutable.read_bytes()).hexdigest() == row["sha256"]
        assert not Path(row["immutable_relative_path"]).is_absolute()
        assert not Path(row["local_relative_path"]).is_absolute()
    assert (
        tmp_path / "current_season" / "2026" / "audits" / "latest.json"
    ).is_file()


def test_refresh_state_rejects_version_or_season_drift(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = load_nflverse_refresh_state(state_path, season=2026)
    state["completed_runs"]["one"] = {"role": "overnight"}
    save_nflverse_refresh_state(state_path, state)

    assert "one" in load_nflverse_refresh_state(
        state_path, season=2026
    )["completed_runs"]
    with pytest.raises(NFLverseRefreshContractError, match="season drifted"):
        load_nflverse_refresh_state(state_path, season=2025)


def test_scheduler_cycle_persists_run_key_and_does_not_repeat(tmp_path: Path) -> None:
    schedule_path = tmp_path / "schedules" / "games.parquet"
    schedule_path.parent.mkdir(parents=True)
    _schedules().to_parquet(schedule_path, index=False)
    calls: list[str] = []

    def downloader(dataset: str, output_dir: Path, *, season: int | None):
        calls.append(dataset)
        asset = nflverse_asset(dataset, season=season)
        directory = output_dir / dataset
        if season is not None:
            directory /= str(season)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / asset.filename
        frame = {
            "schedules": _schedules(),
            "pbp": _pbp(),
            "player_stats": _player_stats(),
            "snap_counts": _snap_counts(),
        }.get(dataset, pd.DataFrame({"fixture": [dataset]}))
        frame.to_parquet(path, index=False)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return NFLverseDownload(
            dataset=dataset,
            season=season,
            source_url=asset.url,
            local_path=str(path),
            sha256=digest,
            bytes=path.stat().st_size,
            fetched_at=AS_OF.isoformat(),
            manifest_path=str(directory / "manifest.json"),
        )

    as_of = datetime(2026, 9, 15, 12, tzinfo=timezone.utc)
    first = run_nflverse_refresh_scheduler_cycle(
        output_dir=tmp_path,
        config=NFLverseRefreshConfig(season=2026),
        as_of=as_of,
        downloader=downloader,
    )
    second = run_nflverse_refresh_scheduler_cycle(
        output_dir=tmp_path,
        config=NFLverseRefreshConfig(season=2026),
        as_of=as_of,
        downloader=downloader,
    )

    assert first["due_jobs"] == 1
    assert first["executed_jobs"][0]["role"] == "overnight"
    assert first["public_nflverse_requests_made"] == 8
    assert second["due_jobs"] == 0
    assert second["public_nflverse_requests_made"] == 0
    assert calls == [
        "schedules",
        "pbp",
        "player_stats",
        "weekly_rosters",
        "rosters",
        "injuries",
        "depth_charts",
        "snap_counts",
    ]


def test_local_audit_cli_makes_no_network_requests(tmp_path: Path) -> None:
    paths = {
        "schedules": tmp_path / "schedules" / "games.parquet",
        "pbp": tmp_path / "pbp" / "2026" / "play_by_play_2026.parquet",
        "player_stats": tmp_path
        / "player_stats"
        / "2026"
        / "stats_player_week_2026.parquet",
        "snap_counts": tmp_path / "snap_counts" / "2026" / "snap_counts_2026.parquet",
    }
    frames = {
        "schedules": _schedules(),
        "pbp": _pbp(),
        "player_stats": _player_stats(),
        "snap_counts": _snap_counts(),
    }
    for name, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        frames[name].to_parquet(path, index=False)

    result = CliRunner().invoke(
        app,
        [
            "audit-current-season-nflverse",
            "--season",
            "2026",
            "--output-dir",
            str(tmp_path),
            "--as-of",
            AS_OF.isoformat(),
        ],
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["summary"]["all_final_games_complete"] is True
    assert payload["sportsbook_provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0


def test_config_rejects_unsafe_schedule_values() -> None:
    with pytest.raises(ValueError, match="postgame_delay"):
        replace(NFLverseRefreshConfig(season=2026), postgame_delay_minutes=10)


def test_committed_readiness_card_preserves_live_validation_contract() -> None:
    path = (
        Path(__file__).parents[1]
        / "docs"
        / "model-cards"
        / "nflverse-current-season-v0.1.0-readiness.json"
    )
    card = json.loads(path.read_text())

    assert card["readiness_version"] == "nflverse-current-season-v0.1.0"
    assert card["source_provenance"]["implementation_commit"] == (
        "c83a0504572b30faa7ea15068bceeff8f61d3ecd"
    )
    assert card["live_validation"]["all_final_games_complete"] is True
    assert card["live_validation"]["complete_games"] == 2
    assert card["provider_usage"] == {
        "accepted_validation_public_nflverse_downloads": 4,
        "implementation_session_public_nflverse_downloads": 12,
        "sportsbook_provider_requests": 0,
        "paid_credits_used": 0,
    }
    assert card["readiness_decision"]["promotion_eligible"] is False


def _schedules(*, final: bool = True) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "game_id": "2026_01_CHI_CAR",
                "season": 2026,
                "game_type": "REG",
                "week": 1,
                "gameday": "2026-09-15",
                "gametime": "13:00",
                "away_team": "CHI",
                "home_team": "CAR",
                "away_score": 20 if final else None,
                "home_score": 24 if final else None,
            }
        ]
    )


def _pbp() -> pd.DataFrame:
    rows = []
    for play in range(60):
        rows.append(
            {
                "game_id": "2026_01_CHI_CAR",
                "home_team": "CAR",
                "away_team": "CHI",
                "total_home_score": 24 if play == 59 else min(play // 10, 3) * 7,
                "total_away_score": 20 if play == 59 else min(play // 14, 2) * 7,
                "game_seconds_remaining": 0 if play == 59 else 3600 - play * 60,
            }
        )
    return pd.DataFrame(rows)


def _player_stats() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "game_id": "2026_01_CHI_CAR",
                "team": "CHI" if index % 2 == 0 else "CAR",
                "player_id": f"00-{index:04d}",
            }
            for index in range(12)
        ]
    )


def _snap_counts() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "game_id": "2026_01_CHI_CAR",
                "team": "CHI" if index % 2 == 0 else "CAR",
                "player": f"Player {index}",
                "offense_snaps": 10,
                "defense_snaps": 10,
            }
            for index in range(12)
        ]
    )
