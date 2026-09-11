from __future__ import annotations

from datetime import datetime, timezone

import duckdb
import pytest

from nfl_betting_bot.identity import (
    NFLIdentitySchemaDriftError,
    canonical_team_key,
    is_nflverse_game_id,
    load_nflverse_event_identity_batch,
    load_nflverse_event_records,
    load_nflverse_player_identity_records,
    match_provider_event,
)


def test_nfl_team_aliases_share_stable_canonical_keys() -> None:
    assert canonical_team_key("Los Angeles Rams") == "nfl:team:LA"
    assert canonical_team_key("LAR") == "nfl:team:LA"
    assert canonical_team_key("Washington Commanders") == "nfl:team:WAS"
    assert canonical_team_key("WSH") == "nfl:team:WAS"
    assert canonical_team_key("not a team") is None
    assert is_nflverse_game_id("2026_01_SEA_LA") is True
    assert is_nflverse_game_id("release-prospective-fixture") is False


def test_nflverse_schedule_builds_canonical_event_without_using_lines_as_prices(tmp_path) -> None:
    database = tmp_path / "nfl.duckdb"
    with duckdb.connect(str(database)) as conn:
        conn.execute(
            """
            CREATE TABLE stg_nfl_games AS SELECT
                '2026_01_SEA_LA'::VARCHAR AS nflverse_game_id,
                2026::INTEGER AS season,
                'REG'::VARCHAR AS season_phase,
                1::INTEGER AS week,
                DATE '2026-09-09' AS game_date,
                '20:20'::VARCHAR AS kickoff_time_eastern,
                'LA'::VARCHAR AS home_team,
                'SEA'::VARCHAR AS away_team,
                NULL::INTEGER AS home_score,
                NULL::INTEGER AS away_score,
                false AS neutral_site,
                'LAX01'::VARCHAR AS stadium_id,
                'SoFi Stadium'::VARCHAR AS stadium,
                '/fixture/games.parquet'::VARCHAR AS source_file
            """
        )

    records = load_nflverse_event_records(database)

    assert len(records) == 1
    assert records[0]["provider_event_id"] == "2026_01_SEA_LA"
    assert records[0]["home_participant_key"] == "nfl:team:LA"
    assert records[0]["away_participant_key"] == "nfl:team:SEA"
    assert records[0]["scheduled_start"].astimezone(timezone.utc) == datetime(
        2026, 9, 10, 0, 20, tzinfo=timezone.utc
    )
    assert records[0]["metadata"]["schedule_lines_are_diagnostic_only"] is True
    assert "line" not in records[0]


def test_nflverse_schedule_skips_rows_without_announced_kickoff(tmp_path) -> None:
    database = tmp_path / "nfl.duckdb"
    with duckdb.connect(str(database)) as conn:
        conn.execute(
            """
            CREATE TABLE stg_nfl_games AS
            SELECT * FROM (VALUES
                ('1999_01_ARI_PHI', 1999, 'REG', 1, DATE '1999-09-12', '',
                 'PHI', 'ARI', 24, 21, false, 'PHI01', 'Example Stadium',
                 '/fixture/games.parquet'),
                ('2026_01_NE_SEA', 2026, 'REG', 1, DATE '2026-09-09', '20:20',
                 'SEA', 'NE', NULL, NULL, false, 'SEA01', 'Lumen Field',
                 '/fixture/games.parquet')
            ) AS games(
                nflverse_game_id, season, season_phase, week, game_date,
                kickoff_time_eastern, home_team, away_team, home_score,
                away_score, neutral_site, stadium_id, stadium, source_file
            )
            """
        )

    records = load_nflverse_event_records(database)
    batch = load_nflverse_event_identity_batch(database)

    assert [record["provider_event_id"] for record in records] == ["2026_01_NE_SEA"]
    assert batch.event_rows_seen == 2
    assert batch.events_without_kickoff == 1


def test_nflverse_player_aliases_quarantine_duplicate_names(tmp_path) -> None:
    players = tmp_path / "players.parquet"
    with duckdb.connect() as conn:
        conn.execute(
            """
            CREATE TABLE players AS
            SELECT * FROM (VALUES
                ('00-1', 'Josh Allen', 'Joshua', 'Allen', 'Josh', 'QB'),
                ('00-2', 'Josh Allen', 'Josh', 'Allen', 'Josh', 'DE'),
                ('00-3', 'Patrick Mahomes', 'Patrick', 'Mahomes', 'Patrick', 'QB')
            ) AS p(gsis_id, display_name, first_name, last_name, football_name, position)
            """
        )
        conn.execute("COPY players TO ? (FORMAT PARQUET)", [str(players)])

    participants, mappings = load_nflverse_player_identity_records(players)

    assert len(participants) == 3
    josh = [
        record
        for record in mappings
        if record["provider"] == "the_odds_api" and record["provider_id"] == "joshallen"
    ]
    assert len(josh) == 2
    assert {record["mapping_status"] for record in josh} == {"ambiguous"}
    patrick = [
        record
        for record in mappings
        if record["provider"] == "the_odds_api"
        and record["provider_id"] == "patrickmahomes"
    ]
    assert len(patrick) == 1
    assert patrick[0]["mapping_status"] == "matched"
    direct = [
        record
        for record in mappings
        if record["provider"] == "nflverse" and record["provider_id"] == "00-3"
    ]
    assert len(direct) == 1
    assert direct[0]["canonical_key"] == "nfl:player:00-3"
    assert direct[0]["evidence"]["source_field"] == "gsis_id"
    generic_name = [
        record
        for record in mappings
        if record["provider"] == "nflverse_name"
        and record["provider_id"] == "patrickmahomes"
    ]
    assert len(generic_name) == 1
    assert generic_name[0]["mapping_status"] == "matched"


def test_nflverse_player_schema_drift_is_rejected(tmp_path) -> None:
    players = tmp_path / "players.parquet"
    with duckdb.connect() as conn:
        conn.execute("CREATE TABLE players AS SELECT '00-1'::VARCHAR AS gsis_id")
        conn.execute("COPY players TO ? (FORMAT PARQUET)", [str(players)])

    with pytest.raises(NFLIdentitySchemaDriftError, match="display_name"):
        load_nflverse_player_identity_records(players)


def test_nflverse_schedule_identity_schema_drift_is_rejected(tmp_path) -> None:
    database = tmp_path / "nfl.duckdb"
    with duckdb.connect(str(database)) as conn:
        conn.execute("CREATE TABLE stg_nfl_games AS SELECT 'event-1'::VARCHAR AS nflverse_game_id")

    with pytest.raises(NFLIdentitySchemaDriftError, match="scheduled_start|kickoff_time"):
        load_nflverse_event_records(database)


def test_event_mapping_quarantines_multiple_nflverse_candidates() -> None:
    provider_event = {
        "commence_time": "2026-09-10T00:20:00Z",
        "home_team": "Los Angeles Rams",
        "away_team": "Seattle Seahawks",
    }
    candidate = {
        "canonical_key": "nfl:nflverse:2026_01_SEA_LA",
        "scheduled_start": datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc),
        "home_participant_key": "nfl:team:LA",
        "away_participant_key": "nfl:team:SEA",
    }

    resolution = match_provider_event(
        provider_event,
        [candidate, {**candidate, "canonical_key": "nfl:nflverse:duplicate"}],
    )

    assert resolution["status"] == "ambiguous"
    assert resolution["reason"] == "multiple_team_time_candidates"
