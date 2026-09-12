from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest

from nfl_betting_bot.nflverse import (
    download_nflverse_asset,
    nflverse_asset,
)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False


def test_nflverse_asset_contract_uses_explicit_github_release_urls() -> None:
    pbp = nflverse_asset("pbp", season=2025)
    assert pbp.filename == "play_by_play_2025.parquet"
    assert pbp.url == (
        "https://github.com/nflverse/nflverse-data/releases/download/"
        "pbp/play_by_play_2025.parquet"
    )
    assert nflverse_asset("schedules").filename == "games.parquet"
    assert nflverse_asset("players").filename == "players.parquet"
    assert nflverse_asset("weekly_rosters", season=2025).url.endswith(
        "/weekly_rosters/roster_weekly_2025.parquet"
    )
    assert nflverse_asset("injuries", season=2026).url.endswith(
        "/injuries/injuries_2026.parquet"
    )
    assert nflverse_asset("depth_charts", season=2026).url.endswith(
        "/depth_charts/depth_charts_2026.parquet"
    )
    assert nflverse_asset("snap_counts", season=2025).url.endswith(
        "/snap_counts/snap_counts_2025.parquet"
    )
    assert nflverse_asset("player_stats", season=2026).url.endswith(
        "/stats_player/stats_player_week_2026.parquet"
    )
    assert nflverse_asset("player_stats_kicking", season=2025).url.endswith(
        "/stats_player/stats_player_week_2025.parquet"
    )
    assert nflverse_asset("player_stats_def", season=2024).url.endswith(
        "/stats_player/stats_player_week_2024.parquet"
    )
    with pytest.raises(ValueError, match="season is required"):
        nflverse_asset("player_stats")


def test_nflverse_download_is_hashed_and_manifested(tmp_path: Path) -> None:
    body = b"PAR1-test-parquet-payload"

    def opener(request, *, timeout):
        assert request.full_url.endswith("/schedules/games.parquet")
        assert timeout == 120
        return _Response(body)

    result = download_nflverse_asset("schedules", tmp_path, opener=opener)
    target = Path(result.local_path)
    manifest = json.loads(Path(result.manifest_path).read_text())
    assert target.read_bytes() == body
    assert result.sha256 == hashlib.sha256(body).hexdigest()
    assert manifest["sha256"] == result.sha256
    assert manifest["provider"] == "nflverse"
    assert not list(target.parent.glob("*.tmp"))
