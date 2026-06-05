from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from mlb_betting_bot.historical_odds import (
    MART_FEATURE_COLUMNS,
    build_historical_odds_stage,
    parse_kaggle_mlb_vegas_odds_csv,
    parse_sbro_mlb_odds_xlsx,
    run_historical_odds_backtest,
)


def test_parse_kaggle_mlb_vegas_odds_csv_maps_core_markets(tmp_path) -> None:
    csv_path = tmp_path / "oddsDataMLB.csv"
    pd.DataFrame(
        [
            {
                "date": "2017-04-03",
                "season": 2017,
                "team": "CHC",
                "opponent": "STL",
                "runs": 3,
                "oppRuns": 4,
                "moneyLine": -140,
                "runLine": -1.5,
                "runLineOdds": 150,
                "total": 7.5,
                "overOdds": -110,
                "underOdds": -105,
                "totalRuns": 7,
            }
        ]
    ).to_csv(csv_path, index=False)

    frame = parse_kaggle_mlb_vegas_odds_csv(csv_path)

    assert len(frame) == 4
    assert set(frame["market"]) == {"moneyline", "runline", "total"}
    assert set(frame["team_id"]) == {"CHN"}
    runline = frame[frame["market"] == "runline"].iloc[0]
    assert runline["unsupported_reason"] == "unsupported_model_target"


def test_parse_sbro_mlb_odds_xlsx_handles_paired_rows(tmp_path) -> None:
    xlsx_path = tmp_path / "mlb-odds-2021.xlsx"
    pd.DataFrame(
        [
            {
                "Date": 401,
                "Rot": 961,
                "VH": "V",
                "Team": "PIT",
                "Final": 5,
                "Open": 183,
                "Close": 190,
                "RunLine": 1.5,
                "Unnamed: 18": -120,
                "OpenOU": 7.0,
                "Unnamed: 20": -110,
                "CloseOU": 6.5,
                "Unnamed: 22": -115,
            },
            {
                "Date": 401,
                "Rot": 962,
                "VH": "H",
                "Team": "CHC",
                "Final": 3,
                "Open": -205,
                "Close": -210,
                "RunLine": -1.5,
                "Unnamed: 18": 100,
                "OpenOU": 7.0,
                "Unnamed: 20": -110,
                "CloseOU": 6.5,
                "Unnamed: 22": -105,
            },
        ]
    ).to_excel(xlsx_path, index=False)

    frame = parse_sbro_mlb_odds_xlsx(xlsx_path, 2021)

    assert len(frame) == 6
    assert set(frame["team_id"]) == {"PIT", "CHN"}
    totals = frame[frame["market"] == "total"]
    assert set(totals["side"]) == {"over", "under"}
    assert set(totals["line"]) == {6.5}


def test_historical_odds_stage_and_backtest_build_artifacts(tmp_path) -> None:
    data_dir = tmp_path / "data"
    duckdb_path = data_dir / "mlb.duckdb"
    odds_dir = data_dir / "historical" / "kaggle" / "mlb_vegas_odds" / "run"
    odds_dir.mkdir(parents=True)
    pd.DataFrame(
        [
            _odds_row("2017-04-03", "KCR", "NYM", -300, 8.5, 105, -115, 6, 3),
            _odds_row("2017-04-03", "NYM", "KCR", 260, 8.5, 105, -115, 3, 6),
        ]
    ).to_csv(odds_dir / "oddsDataMLB.csv", index=False)
    _create_mart_table(duckdb_path)

    stage = build_historical_odds_stage(
        duckdb_path,
        data_dir,
        start_season=2016,
        end_season=2025,
    )
    result = run_historical_odds_backtest(
        duckdb_path,
        artifact_root=tmp_path / "artifacts",
    )

    assert stage.rows == 8
    assert "2022" in " ".join(stage.data_gaps)
    assert result.bets_artifact.exists()
    assert result.summary_artifact.exists()
    assert result.metrics["pass_counts"]["unsupported_runline_rows"] == 2
    assert result.metrics["pass_counts"]["evaluated_candidates"] > 0

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        row_count = conn.execute("SELECT count(*) FROM mart_mlb_priced_backtest").fetchone()[0]

    assert row_count == result.metrics["pass_counts"]["evaluated_candidates"]


def _odds_row(
    game_date: str,
    team: str,
    opponent: str,
    moneyline: int,
    total: float,
    over_odds: int,
    under_odds: int,
    runs: int,
    opp_runs: int,
) -> dict:
    return {
        "date": game_date,
        "season": int(game_date[:4]),
        "team": team,
        "opponent": opponent,
        "runs": runs,
        "oppRuns": opp_runs,
        "moneyLine": moneyline,
        "runLine": -1.5,
        "runLineOdds": 150,
        "total": total,
        "overOdds": over_odds,
        "underOdds": under_odds,
        "totalRuns": runs + opp_runs,
    }


def _create_mart_table(duckdb_path: Path) -> None:
    rows = [
        _mart_row("20160403-NYN-KCA-0", "2016-04-03", 2016, "KCA", "NYN", 1, 4, 2),
        _mart_row("20160404-NYN-KCA-0", "2016-04-04", 2016, "KCA", "NYN", 0, 2, 5),
        _mart_row("20170403-NYN-KCA-0", "2017-04-03", 2017, "KCA", "NYN", 1, 6, 3),
    ]
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("mart_fixture", pd.DataFrame(rows))
        conn.execute("CREATE OR REPLACE TABLE mart_mlb_game_backtest AS SELECT * FROM mart_fixture")


def _mart_row(
    game_key: str,
    game_date: str,
    season: int,
    home_team_id: str,
    away_team_id: str,
    home_win: int,
    home_score: int,
    away_score: int,
) -> dict:
    row = {
        "retrosheet_game_key": game_key,
        "game_date": game_date,
        "season": season,
        "home_team_id": home_team_id,
        "away_team_id": away_team_id,
        "home_score": home_score,
        "away_score": away_score,
        "label_home_win": home_win,
        "label_total_runs": home_score + away_score,
    }
    for index, column in enumerate(MART_FEATURE_COLUMNS):
        row[column] = 0.0 if "diff" in column or "run" in column else 1.0
        if column.endswith("win_pct_prior"):
            row[column] = 0.55 if home_win else 0.45
        if column == "is_doubleheader_game":
            row[column] = 0
        if column == "is_day_game":
            row[column] = 1
        if column == "is_night_game":
            row[column] = 0
        row[column] = row[column] + (index * 0.001)
    return row
