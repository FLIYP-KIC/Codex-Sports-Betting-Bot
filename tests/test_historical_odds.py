from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from mlb_betting_bot.historical_odds import (
    MART_FEATURE_COLUMNS,
    build_historical_odds_stage,
    normalize_team_id,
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
    assert runline["unsupported_reason"] is None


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


def test_parse_sbro_supports_spaced_headers_and_legacy_team_aliases(tmp_path) -> None:
    xlsx_path = tmp_path / "mlb-odds-2019.xlsx"
    pd.DataFrame(
        [
            {
                "Date": 401,
                "Rot": 951,
                "VH": "V",
                "Team": "KAN",
                "Pitcher": "BSINGER-R",
                "Final": 2,
                "Open": 120,
                "Close": 125,
                "Run Line": 1.5,
                "Unnamed: 18": -175,
                "Open OU": 8.0,
                "Unnamed: 20": -105,
                "Close OU": 8.5,
                "Unnamed: 22": -110,
            },
            {
                "Date": 401,
                "Rot": 952,
                "VH": "H",
                "Team": "SFO",
                "Pitcher": "LWEBB-R",
                "Final": 4,
                "Open": -135,
                "Close": -140,
                "Run Line": -1.5,
                "Unnamed: 18": 155,
                "Open OU": 8.0,
                "Unnamed: 20": -115,
                "Close OU": 8.5,
                "Unnamed: 22": -110,
            },
        ]
    ).to_excel(xlsx_path, index=False)

    frame = parse_sbro_mlb_odds_xlsx(xlsx_path, 2019)

    assert set(frame["team_id"]) == {"KCA", "SFN"}
    assert set(frame[frame["market"] == "runline"]["line"]) == {-1.5, 1.5}
    assert set(frame[frame["market"] == "total"]["line"]) == {8.5}
    assert set(frame["source_team_role"]) == {"away", "home"}
    assert frame["source_event_key"].nunique() == 1
    assert normalize_team_id("BRS") == "BOS"
    assert normalize_team_id("LOS") == "LAN"
    assert normalize_team_id("SDG") == "SDN"
    assert normalize_team_id("TAM") == "TBA"


def test_kaggle_doubleheader_uses_companion_game_number_for_canonical_identity(
    tmp_path,
) -> None:
    data_dir = tmp_path / "data"
    duckdb_path = data_dir / "mlb.duckdb"
    odds_dir = data_dir / "historical" / "kaggle" / "mlb_vegas_odds" / "run"
    odds_dir.mkdir(parents=True)
    summary = pd.DataFrame(
        [
            _odds_row("2016-06-07", "NYM", "PIT", 125, 7.5, -120, 100, 1, 3, runline=1.5, runline_odds=-200),
            _odds_row("2016-06-07", "PIT", "NYM", -140, 7.5, -120, 100, 3, 1, runline=-1.5, runline_odds=170),
            _odds_row("2016-06-07", "NYM", "PIT", -134, 7.5, 100, -120, 1, 3, runline=-1.5, runline_odds=125),
            _odds_row("2016-06-07", "PIT", "NYM", 119, 7.5, 100, -120, 3, 1, runline=1.5, runline_odds=-145),
        ]
    )
    summary.to_csv(odds_dir / "oddsDataMLB.csv", index=False)
    pd.DataFrame(
        [
            _companion_row("NYM", "V", 1, 125, 1.5, -200, -120, 100),
            _companion_row("PIT", "H", 1, -140, -1.5, 170, -120, 100),
            _companion_row("NYM", "V", 2, -134, -1.5, 125, 100, -120),
            _companion_row("PIT", "H", 2, 119, 1.5, -145, 100, -120),
        ]
    ).to_csv(odds_dir / "oddsData.csv", index=False)
    _create_doubleheader_mart(duckdb_path)

    result = build_historical_odds_stage(
        duckdb_path,
        data_dir,
        start_season=2016,
        end_season=2016,
    )
    rerun = build_historical_odds_stage(
        duckdb_path,
        data_dir,
        start_season=2016,
        end_season=2016,
    )

    assert result.identity_version == 2
    assert rerun.rows == result.rows
    assert rerun.audit_metrics == result.audit_metrics
    assert result.audit_metrics["matched_events"] == 2
    assert result.audit_metrics["ambiguous_events"] == 0
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        mappings = conn.execute(
            """
            SELECT retrosheet_game_key, source_game_number, match_method
            FROM map_mlb_historical_odds_games
            ORDER BY source_game_number
            """
        ).fetchall()
        prices = conn.execute(
            """
            SELECT retrosheet_game_key, close_price
            FROM stg_mlb_historical_odds
            WHERE market = 'moneyline' AND selection_team_id = 'NYN'
            ORDER BY retrosheet_game_key
            """
        ).fetchall()
        quarantine_count = conn.execute(
            "SELECT count(*) FROM quarantine_mlb_historical_odds_games"
        ).fetchone()[0]

    assert mappings == [
        ("20160607-NYN-PIT-1", 1, "provider_game_number"),
        ("20160607-NYN-PIT-2", 2, "provider_game_number"),
    ]
    assert prices == [
        ("20160607-NYN-PIT-1", 125.0),
        ("20160607-NYN-PIT-2", -134.0),
    ]
    assert quarantine_count == 0


def test_kaggle_companion_sign_error_requires_reciprocal_resolution(tmp_path) -> None:
    csv_path = tmp_path / "oddsDataMLB.csv"
    pd.DataFrame(
        [
            _odds_row(
                "2020-09-18",
                "STL",
                "PIT",
                -111,
                7.0,
                105,
                -125,
                7,
                2,
                runline=-1.5,
                runline_odds=200,
            ),
            _odds_row(
                "2020-09-18",
                "PIT",
                "STL",
                128,
                7.0,
                105,
                -125,
                2,
                7,
                runline=1.5,
                runline_odds=-150,
            ),
        ]
    ).to_csv(csv_path, index=False)
    pd.DataFrame(
        [
            {
                "date": "2020-09-18",
                "at": "V",
                "team": "PIT",
                "gameNumber": 2,
                "line": 128,
                "runLine": 1.5,
                "runLineOdds": -150,
                "total": 7.0,
                "overOdds": 105,
                "underOdds": -125,
            },
            {
                "date": "2020-09-18",
                "at": "H",
                "team": "STL",
                "gameNumber": 2,
                "line": 111,
                "runLine": 1.5,
                "runLineOdds": -200,
                "total": 7.0,
                "overOdds": 105,
                "underOdds": -125,
            },
        ]
    ).to_csv(tmp_path / "oddsData.csv", index=False)

    frame = parse_kaggle_mlb_vegas_odds_csv(csv_path)
    event_rows = frame[frame["market"] == "moneyline"].sort_values("team_id")

    assert event_rows["source_event_key"].nunique() == 1
    assert set(event_rows["source_game_number"]) == {2}
    assert set(event_rows["source_home_team_id"]) == {"SLN"}
    assert set(event_rows["source_away_team_id"]) == {"PIT"}
    assert set(event_rows["source_enrichment_method"]) == {
        "companion_exact_prices",
        "companion_reciprocal",
    }


def test_reverse_ordered_sbro_doubleheader_matches_by_final_score(tmp_path) -> None:
    data_dir = tmp_path / "data"
    duckdb_path = data_dir / "mlb.duckdb"
    odds_dir = (
        data_dir
        / "historical"
        / "sportsbook_reviews_online"
        / "mlb_odds_archive"
        / "run"
    )
    odds_dir.mkdir(parents=True)
    rows = [
        _sbro_row(951, "V", "NYM", 5, 110, 1.5, -180, "JDEGROM-R"),
        _sbro_row(952, "H", "PIT", 2, -120, -1.5, 160, "JNIESE-L"),
        _sbro_row(953, "V", "NYM", 1, 125, 1.5, -200, "SMATZ-L"),
        _sbro_row(954, "H", "PIT", 3, -140, -1.5, 170, "JNICASIO-R"),
    ]
    pd.DataFrame(rows).to_excel(odds_dir / "mlb-odds-2016.xlsx", index=False)
    _create_doubleheader_mart(
        duckdb_path,
        game_one_scores=(3, 1),
        game_two_scores=(2, 5),
    )

    result = build_historical_odds_stage(
        duckdb_path,
        data_dir,
        start_season=2016,
        end_season=2016,
    )

    assert result.audit_metrics["matched_events"] == 2
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        methods = conn.execute(
            """
            SELECT retrosheet_game_key, match_method
            FROM map_mlb_historical_odds_games
            ORDER BY retrosheet_game_key
            """
        ).fetchall()
    assert methods == [
        ("20160607-NYN-PIT-1", "final_score_fingerprint"),
        ("20160607-NYN-PIT-2", "final_score_fingerprint"),
    ]


def test_unresolved_identical_score_doubleheader_is_quarantined(tmp_path) -> None:
    data_dir = tmp_path / "data"
    duckdb_path = data_dir / "mlb.duckdb"
    odds_dir = (
        data_dir
        / "historical"
        / "sportsbook_reviews_online"
        / "mlb_odds_archive"
        / "run"
    )
    odds_dir.mkdir(parents=True)
    pd.DataFrame(
        [
            _sbro_row(951, "V", "NYM", 1, 125, 1.5, -200, "UNKNOWN"),
            _sbro_row(952, "H", "PIT", 3, -140, -1.5, 170, "UNKNOWN"),
        ]
    ).to_excel(odds_dir / "mlb-odds-2016.xlsx", index=False)
    _create_doubleheader_mart(duckdb_path)

    result = build_historical_odds_stage(
        duckdb_path,
        data_dir,
        start_season=2016,
        end_season=2016,
    )

    assert result.rows == 0
    assert result.audit_metrics["ambiguous_events"] == 1
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        quarantine = conn.execute(
            """
            SELECT mapping_status, match_method, candidate_count
            FROM quarantine_mlb_historical_odds_games
            """
        ).fetchone()
    assert quarantine == ("ambiguous", "multiple_candidates_unresolved", 2)


def test_identical_score_doubleheader_can_resolve_by_both_starting_pitchers(tmp_path) -> None:
    data_dir = tmp_path / "data"
    duckdb_path = data_dir / "mlb.duckdb"
    odds_dir = (
        data_dir
        / "historical"
        / "sportsbook_reviews_online"
        / "mlb_odds_archive"
        / "run"
    )
    odds_dir.mkdir(parents=True)
    pd.DataFrame(
        [
            _sbro_row(951, "V", "NYM", 1, -134, -1.5, 125, "RKNEHR"),
            _sbro_row(952, "H", "PIT", 3, 119, 1.5, -145, "BWILSON"),
        ]
    ).to_excel(odds_dir / "mlb-odds-2016.xlsx", index=False)
    _create_doubleheader_mart(duckdb_path)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute(
            """
            UPDATE mart_mlb_game_backtest
            SET away_starting_pitcher_name = 'Reiss Knehr',
                home_starting_pitcher_name = 'Bryse Wilson'
            WHERE retrosheet_game_key = '20160607-NYN-PIT-2'
            """
        )

    result = build_historical_odds_stage(
        duckdb_path,
        data_dir,
        start_season=2016,
        end_season=2016,
    )

    assert result.audit_metrics["matched_events"] == 1
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        mapping = conn.execute(
            """
            SELECT retrosheet_game_key, match_method
            FROM map_mlb_historical_odds_games
            """
        ).fetchone()
    assert mapping == ("20160607-NYN-PIT-2", "starting_pitcher_fingerprint")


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
        staged_columns = {
            row[0] for row in conn.execute("DESCRIBE stg_mlb_historical_odds").fetchall()
        }

    assert row_count == result.metrics["pass_counts"]["evaluated_candidates"]
    assert "canonical_home_score" not in staged_columns
    assert "canonical_away_score" not in staged_columns
    assert not {"home_score", "away_score", "actual_runs_for"}.intersection(
        MART_FEATURE_COLUMNS
    )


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
    *,
    runline: float = -1.5,
    runline_odds: int = 150,
) -> dict:
    return {
        "date": game_date,
        "season": int(game_date[:4]),
        "team": team,
        "opponent": opponent,
        "runs": runs,
        "oppRuns": opp_runs,
        "moneyLine": moneyline,
        "runLine": runline,
        "runLineOdds": runline_odds,
        "total": total,
        "overOdds": over_odds,
        "underOdds": under_odds,
        "totalRuns": runs + opp_runs,
    }


def _companion_row(
    team: str,
    at: str,
    game_number: int,
    moneyline: int,
    runline: float,
    runline_odds: int,
    over_odds: int,
    under_odds: int,
) -> dict:
    return {
        "date": "2016-06-07",
        "at": at,
        "team": team,
        "gameNumber": game_number,
        "line": moneyline,
        "runLine": runline,
        "runLineOdds": runline_odds,
        "total": 7.5,
        "overOdds": over_odds,
        "underOdds": under_odds,
    }


def _sbro_row(
    rotation: int,
    vh: str,
    team: str,
    final: int,
    close: int,
    runline: float,
    runline_odds: int,
    pitcher: str,
) -> dict:
    return {
        "Date": 607,
        "Rot": rotation,
        "VH": vh,
        "Team": team,
        "Pitcher": pitcher,
        "Final": final,
        "Open": close,
        "Close": close,
        "Run Line": runline,
        "Unnamed: 18": runline_odds,
        "Open OU": 7.5,
        "Unnamed: 20": -110,
        "Close OU": 7.5,
        "Unnamed: 22": -110,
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


def _create_doubleheader_mart(
    duckdb_path: Path,
    *,
    game_one_scores: tuple[int, int] = (3, 1),
    game_two_scores: tuple[int, int] = (3, 1),
) -> None:
    game_one_home, game_one_away = game_one_scores
    game_two_home, game_two_away = game_two_scores
    rows = [
        {
            "retrosheet_game_key": "20160607-NYN-PIT-1",
            "game_date": "2016-06-07",
            "season": 2016,
            "game_number": "1",
            "away_team_id": "NYN",
            "home_team_id": "PIT",
            "away_score": game_one_away,
            "home_score": game_one_home,
            "away_starting_pitcher_name": "Steven Matz",
            "home_starting_pitcher_name": "Jon Niese",
        },
        {
            "retrosheet_game_key": "20160607-NYN-PIT-2",
            "game_date": "2016-06-07",
            "season": 2016,
            "game_number": "2",
            "away_team_id": "NYN",
            "home_team_id": "PIT",
            "away_score": game_two_away,
            "home_score": game_two_home,
            "away_starting_pitcher_name": "Jacob deGrom",
            "home_starting_pitcher_name": "Juan Nicasio",
        },
    ]
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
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
