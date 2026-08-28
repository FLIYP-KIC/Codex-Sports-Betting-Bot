from __future__ import annotations

import json
import subprocess
from pathlib import Path

import typer

from nfl_betting_bot.features import build_nfl_game_feature_mart, feature_mart_payload
from nfl_betting_bot.historical import (
    materialization_payload,
    materialize_nflverse_history,
)
from nfl_betting_bot.modeling import (
    artifact_files_payload,
    load_nfl_feature_mart,
    save_nfl_training_artifacts,
    train_nfl_game_distribution_model,
)
from nfl_betting_bot.nflverse import (
    download_nflverse_asset,
    list_nflverse_datasets,
)


app = typer.Typer(
    help="NFL research, nflverse ingestion, and zero-stake shadow model commands."
)


@app.command("sources")
def sources() -> None:
    """List the approved nflverse release-asset contracts."""
    typer.echo(json.dumps(list_nflverse_datasets(), indent=2))


@app.command("fetch-nflverse")
def fetch_nflverse(
    dataset: str = typer.Argument(..., help="schedules, pbp, player_stats, rosters, or players"),
    season: int | None = typer.Option(None, help="Required for season-scoped datasets."),
    output_dir: Path = typer.Option(Path("data/nflverse")),
) -> None:
    """Download and hash one explicit nflverse GitHub release asset."""
    result = download_nflverse_asset(dataset, output_dir, season=season)
    typer.echo(json.dumps(result.__dict__, indent=2))


@app.command("materialize-nflverse")
def materialize_nflverse(
    schedules_file: Path = typer.Option(..., exists=True, dir_okay=False),
    pbp_file: list[Path] = typer.Option(..., "--pbp-file", exists=True, dir_okay=False),
    duckdb_path: Path = typer.Option(Path("data/nfl/nfl_betting.duckdb")),
) -> None:
    """Build canonical local schedule and play tables from downloaded parquet assets."""
    result = materialize_nflverse_history(
        duckdb_path,
        schedules_file=schedules_file,
        pbp_files=pbp_file,
    )
    typer.echo(json.dumps(materialization_payload(result), indent=2))


@app.command("build-feature-mart")
def build_feature_mart(
    duckdb_path: Path = typer.Option(Path("data/nfl/nfl_betting.duckdb")),
    start_season: int = typer.Option(2016),
    end_season: int = typer.Option(2025),
) -> None:
    """Build the leakage-safe NFL game feature mart."""
    result = build_nfl_game_feature_mart(
        duckdb_path,
        start_season=start_season,
        end_season=end_season,
    )
    typer.echo(json.dumps(feature_mart_payload(result), indent=2))


@app.command("train-game-model")
def train_game_model(
    duckdb_path: Path = typer.Option(Path("data/nfl/nfl_betting.duckdb")),
    output_dir: Path = typer.Option(Path("data/artifacts/models")),
    train_end_season: int = typer.Option(2023),
    calibration_season: int = typer.Option(2024),
    holdout_season: int = typer.Option(2025),
    simulation_samples: int = typer.Option(4000, min=250),
) -> None:
    """Train and audit the zero-stake NFL moneyline/spread/total distribution model."""
    frame = load_nfl_feature_mart(duckdb_path)
    result = train_nfl_game_distribution_model(
        frame,
        train_end_season=train_end_season,
        calibration_season=calibration_season,
        holdout_season=holdout_season,
        simulation_samples=simulation_samples,
    )
    files = save_nfl_training_artifacts(
        result,
        output_dir,
        source_commit=_git_commit(),
    )
    typer.echo(
        json.dumps(
            {
                "artifacts": artifact_files_payload(files),
                "metrics": result.metrics,
            },
            indent=2,
        )
    )


def _git_commit() -> str | None:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    return completed.stdout.strip() if completed.returncode == 0 else None


if __name__ == "__main__":
    app()
