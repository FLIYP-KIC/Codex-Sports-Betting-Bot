from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Callable
from urllib.parse import urlparse
from urllib.request import Request, urlopen


NFLVERSE_RELEASE_BASE = "https://github.com/nflverse/nflverse-data/releases/download"
MAX_DOWNLOAD_BYTES = 750 * 1024 * 1024
ALLOWED_SOURCE_HOSTS = frozenset({"github.com"})


@dataclass(frozen=True)
class NFLverseAsset:
    dataset: str
    filename: str
    release_tag: str
    season: int | None
    description: str

    @property
    def url(self) -> str:
        return f"{NFLVERSE_RELEASE_BASE}/{self.release_tag}/{self.filename}"


@dataclass(frozen=True)
class NFLverseDownload:
    dataset: str
    season: int | None
    source_url: str
    local_path: str
    sha256: str
    bytes: int
    fetched_at: str
    manifest_path: str


def list_nflverse_datasets() -> list[dict[str, object]]:
    return [
        {
            "dataset": "schedules",
            "season_required": False,
            "coverage": "historical and current games",
            "format": "parquet",
        },
        {
            "dataset": "pbp",
            "season_required": True,
            "coverage": "play-by-play from 1999 onward",
            "format": "parquet",
        },
        {
            "dataset": "player_stats",
            "season_required": True,
            "coverage": "current and historical unified weekly player outcomes",
            "format": "parquet",
        },
        {
            "dataset": "player_stats_def",
            "season_required": True,
            "coverage": "defensive fields in the unified weekly player outcomes",
            "format": "parquet",
        },
        {
            "dataset": "rosters",
            "season_required": True,
            "coverage": "season rosters and player identifiers",
            "format": "parquet",
        },
        {
            "dataset": "weekly_rosters",
            "season_required": True,
            "coverage": "weekly roster candidate sets for player opportunity research",
            "format": "parquet",
        },
        {
            "dataset": "injuries",
            "season_required": True,
            "coverage": (
                "weekly official-report status and practice participation; local fetch time "
                "is the conservative first-known timestamp"
            ),
            "format": "parquet",
        },
        {
            "dataset": "depth_charts",
            "season_required": True,
            "coverage": "dated team depth-chart snapshots from 2001 onward",
            "format": "parquet",
        },
        {
            "dataset": "snap_counts",
            "season_required": True,
            "coverage": "offense, defense, and special-teams participation labels",
            "format": "parquet",
        },
        {
            "dataset": "player_stats_kicking",
            "season_required": True,
            "coverage": "weekly field-goal and extra-point opportunity labels",
            "format": "parquet",
        },
        {
            "dataset": "players",
            "season_required": False,
            "coverage": "cross-provider player identifiers",
            "format": "parquet",
        },
    ]


def nflverse_asset(dataset: str, *, season: int | None = None) -> NFLverseAsset:
    normalized = dataset.strip().lower()
    if normalized == "schedules":
        _reject_season(normalized, season)
        return NFLverseAsset(
            dataset=normalized,
            filename="games.parquet",
            release_tag="schedules",
            season=None,
            description="NFL game and schedule spine",
        )
    if normalized == "players":
        _reject_season(normalized, season)
        return NFLverseAsset(
            dataset=normalized,
            filename="players.parquet",
            release_tag="players",
            season=None,
            description="NFL player identity spine",
        )
    if season is None:
        raise ValueError(f"season is required for nflverse dataset {normalized!r}")
    if season < 1999 or season > datetime.now(timezone.utc).year + 1:
        raise ValueError("season is outside supported nflverse bounds")
    if normalized == "pbp":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"play_by_play_{season}.parquet",
            release_tag="pbp",
            season=season,
            description="NFL play-by-play",
        )
    if normalized == "player_stats":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"stats_player_week_{season}.parquet",
            release_tag="stats_player",
            season=season,
            description="NFL unified weekly player statistics",
        )
    if normalized == "player_stats_def":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"stats_player_week_{season}.parquet",
            release_tag="stats_player",
            season=season,
            description="NFL defensive fields from unified weekly player statistics",
        )
    if normalized == "rosters":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"roster_{season}.parquet",
            release_tag="rosters",
            season=season,
            description="NFL season roster",
        )
    if normalized == "weekly_rosters":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"roster_weekly_{season}.parquet",
            release_tag="weekly_rosters",
            season=season,
            description="NFL weekly roster snapshots",
        )
    if normalized == "injuries":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"injuries_{season}.parquet",
            release_tag="injuries",
            season=season,
            description="NFL weekly injury and practice reports",
        )
    if normalized == "depth_charts":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"depth_charts_{season}.parquet",
            release_tag="depth_charts",
            season=season,
            description="Dated NFL team depth-chart snapshots",
        )
    if normalized == "snap_counts":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"snap_counts_{season}.parquet",
            release_tag="snap_counts",
            season=season,
            description="NFL weekly player snap counts",
        )
    if normalized == "player_stats_kicking":
        return NFLverseAsset(
            dataset=normalized,
            filename=f"stats_player_week_{season}.parquet",
            release_tag="stats_player",
            season=season,
            description="NFL kicking fields from unified weekly player statistics",
        )
    raise ValueError(f"unsupported nflverse dataset: {dataset}")


def download_nflverse_asset(
    dataset: str,
    output_dir: Path,
    *,
    season: int | None = None,
    timeout_seconds: int = 120,
    opener: Callable[..., BinaryIO] = urlopen,
) -> NFLverseDownload:
    """Download one explicit nflverse release asset with an atomic write and manifest."""
    asset = nflverse_asset(dataset, season=season)
    _validate_source_url(asset.url)
    target_dir = output_dir / asset.dataset
    if asset.season is not None:
        target_dir /= str(asset.season)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / asset.filename

    request = Request(
        asset.url,
        headers={"User-Agent": "codex-sports-betting-bot/0.1 nflverse-ingestion"},
    )
    digest = hashlib.sha256()
    byte_count = 0
    temp_path: Path | None = None
    try:
        with opener(request, timeout=timeout_seconds) as response:
            with tempfile.NamedTemporaryFile(
                dir=target_dir,
                prefix=f".{asset.filename}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                while chunk := response.read(1024 * 1024):
                    byte_count += len(chunk)
                    if byte_count > MAX_DOWNLOAD_BYTES:
                        raise ValueError("nflverse asset exceeded the download size limit")
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
        if byte_count == 0:
            raise ValueError("nflverse returned an empty asset")
        temp_path.replace(target)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()

    fetched_at = datetime.now(timezone.utc).isoformat()
    manifest_path = target_dir / "manifest.json"
    payload = {
        "schema_version": 1,
        "provider": "nflverse",
        "license_note": "Preserve upstream attribution and review each dataset's terms.",
        "asset": asdict(asset),
        "source_url": asset.url,
        "local_path": str(target),
        "sha256": digest.hexdigest(),
        "bytes": byte_count,
        "fetched_at": fetched_at,
    }
    _atomic_write_json(manifest_path, payload)
    return NFLverseDownload(
        dataset=asset.dataset,
        season=asset.season,
        source_url=asset.url,
        local_path=str(target),
        sha256=digest.hexdigest(),
        bytes=byte_count,
        fetched_at=fetched_at,
        manifest_path=str(manifest_path),
    )


def _reject_season(dataset: str, season: int | None) -> None:
    if season is not None:
        raise ValueError(f"season must be omitted for nflverse dataset {dataset!r}")


def _validate_source_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_SOURCE_HOSTS:
        raise ValueError("nflverse downloads must use the approved HTTPS GitHub release host")


def _atomic_write_json(path: Path, payload: dict[str, object]) -> None:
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
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temp_path.replace(path)
