from __future__ import annotations

import zipfile

import pytest

from mlb_betting_bot.historical_sources import (
    HistoricalSourceError,
    _discover_materializable_files,
    _safe_extract_zip,
    _safe_table_name,
    get_historical_source,
    list_historical_sources,
    materialize_csv_files_to_duckdb,
)


def test_historical_source_registry_has_unique_ids() -> None:
    sources = list_historical_sources()
    source_ids = [source.source_id for source in sources]

    assert "retrosheet_season_csvs" in source_ids
    assert "retrosheet_game_logs" in source_ids
    assert "chadwick_register" in source_ids
    assert "kaggle_umpire_scorecards" in source_ids
    assert len(source_ids) == len(set(source_ids))


def test_retrosheet_season_source_resolves_requested_year() -> None:
    source = get_historical_source("retrosheet_season_csvs")

    assert source.resolved_url(2025).endswith("/2025/2025csvs.zip")
    assert source.filename(2025) == "2025csvs.zip"


def test_retrosheet_season_source_requires_year() -> None:
    source = get_historical_source("retrosheet_season_csvs")

    with pytest.raises(HistoricalSourceError):
        source.resolved_url()


def test_retrosheet_game_log_source_resolves_requested_year() -> None:
    source = get_historical_source("retrosheet_game_logs")

    assert source.resolved_url(2016).endswith("/gamelogs/gl2016.zip")
    assert source.filename(2016) == "gl2016.zip"
    assert source.materialize_extensions == (".txt",)
    assert source.csv_has_header is False


def test_safe_table_name_normalizes_external_filenames() -> None:
    assert (
        _safe_table_name("raw_chadwick_register_people-0.csv")
        == "raw_chadwick_register_people_0_csv"
    )
    assert _safe_table_name("2025 gameinfo") == "t_2025_gameinfo"


def test_source_specific_materializable_file_discovery(tmp_path) -> None:
    csv_path = tmp_path / "file.csv"
    txt_path = tmp_path / "GL2016.TXT"
    md_path = tmp_path / "README.md"
    csv_path.write_text("a\n1\n")
    txt_path.write_text("20160403,0,Sun\n")
    md_path.write_text("ignore")

    assert _discover_materializable_files(tmp_path, (".csv",)) == [csv_path]
    assert _discover_materializable_files(tmp_path, (".txt",)) == [txt_path]


def test_materialize_no_header_game_log_txt(tmp_path) -> None:
    txt_path = tmp_path / "GL2016.TXT"
    txt_path.write_text("20160403,0,Sun,NYA,BOS,8,7\n")
    duckdb_path = tmp_path / "historical.duckdb"

    tables = materialize_csv_files_to_duckdb(
        [txt_path],
        duckdb_path,
        table_prefix="raw_retrosheet_game_logs",
        header=False,
    )

    assert tables == [
        {
            "table": "raw_retrosheet_game_logs_gl2016",
            "rows": 1,
            "source_path": str(txt_path),
        }
    ]


def test_zip_extraction_rejects_path_traversal(tmp_path) -> None:
    archive_path = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("../escape.csv", "x\n1\n")

    with pytest.raises(HistoricalSourceError):
        _safe_extract_zip(archive_path, tmp_path / "extract")


def test_zip_extraction_allows_normal_files(tmp_path) -> None:
    archive_path = tmp_path / "safe.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("folder/file.csv", "x\n1\n")

    extracted = _safe_extract_zip(archive_path, tmp_path / "extract")

    assert len(extracted) == 1
    assert extracted[0].name == "file.csv"
