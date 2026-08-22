from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from mlb_betting_bot.statcast_features import (
    STATCAST_SCHEMA_VERSION,
    StatcastFeatureBundle,
    assert_feature_contract,
    build_bullpen_features,
    build_lineup_features,
    build_pitcher_features,
    load_statcast_frames,
    materialize_statcast_cache,
    merge_feature_bundles,
)


def _statcast_rows() -> list[dict]:
    base = {
        "game_pk": 10,
        "fielder_2": 900,
        "stand": "R",
        "p_throws": "L",
        "pitch_type": "FF",
        "release_spin_rate": 2300,
        "launch_angle": 15,
        "zone": 5,
        "plate_x": 0.1,
        "plate_z": 2.5,
        "sz_top": 3.5,
        "sz_bot": 1.5,
        "woba_denom": 1,
    }
    return [
        {
            **base,
            "game_date": "2025-06-25",
            "at_bat_number": 1,
            "pitch_number": 1,
            "batter": 101,
            "pitcher": 201,
            "events": None,
            "description": "called_strike",
            "release_speed": 95,
            "launch_speed": None,
            "launch_speed_angle": None,
            "estimated_woba_using_speedangle": None,
            "woba_value": None,
        },
        {
            **base,
            "game_date": "2025-06-25",
            "at_bat_number": 1,
            "pitch_number": 2,
            "batter": 101,
            "pitcher": 201,
            "events": "strikeout",
            "description": "swinging_strike",
            "release_speed": 96,
            "launch_speed": None,
            "launch_speed_angle": None,
            "estimated_woba_using_speedangle": None,
            "woba_value": 0.0,
        },
        {
            **base,
            "game_date": "2025-06-27",
            "game_pk": 11,
            "at_bat_number": 1,
            "pitch_number": 1,
            "batter": 102,
            "pitcher": 201,
            "events": "single",
            "description": "hit_into_play",
            "release_speed": 94,
            "launch_speed": 101,
            "launch_speed_angle": 6,
            "estimated_woba_using_speedangle": 0.65,
            "woba_value": 0.9,
        },
        {
            **base,
            "game_date": "2025-06-28",
            "game_pk": 12,
            "at_bat_number": 1,
            "pitch_number": 1,
            "batter": 101,
            "pitcher": 202,
            "events": "walk",
            "description": "ball",
            "release_speed": 93,
            "launch_speed": None,
            "launch_speed_angle": None,
            "estimated_woba_using_speedangle": None,
            "woba_value": 0.7,
        },
        {
            **base,
            "game_date": "2025-07-01",
            "game_pk": 13,
            "at_bat_number": 1,
            "pitch_number": 1,
            "batter": 103,
            "pitcher": 201,
            "events": "home_run",
            "description": "hit_into_play",
            "release_speed": 92,
            "launch_speed": 104,
            "launch_speed_angle": 6,
            "estimated_woba_using_speedangle": 1.8,
            "woba_value": 2.0,
        },
    ]


def _materialized_frames(tmp_path):
    csv_path = tmp_path / "statcast.csv"
    pd.DataFrame(_statcast_rows()).to_csv(csv_path, index=False)
    db_path = tmp_path / "statcast.duckdb"
    result = materialize_statcast_cache([csv_path], db_path)
    pitches, appearances = load_statcast_frames(db_path)
    return result, pitches, appearances


def test_materializes_cached_statcast_pitch_pa_and_manifest_without_network(tmp_path) -> None:
    result, pitches, appearances = _materialized_frames(tmp_path)

    assert result.files == 1
    assert result.pitch_rows == 5
    assert result.plate_appearance_rows == 4
    assert result.date_min == date(2025, 6, 25)
    assert set(pitches["schema_version"]) == {STATCAST_SCHEMA_VERSION}
    assert appearances.loc[appearances["events"] == "single", "pa_xwoba"].iloc[0] == 0.65


def test_pitcher_features_are_strictly_before_as_of_date(tmp_path) -> None:
    _, pitches, appearances = _materialized_frames(tmp_path)

    bundle = build_pitcher_features(
        pitches,
        appearances,
        pitcher_id=201,
        as_of=date(2025, 7, 1),
        prefix="home_sp",
    )

    assert bundle.values["home_sp_statcast_missing"] == 0
    assert bundle.values["home_sp_statcast_pa_90d"] == 2
    assert bundle.values["home_sp_xwoba_allowed_30d"] == pytest.approx(0.325)
    assert bundle.metadata["source_max_date"] == "2025-06-27"
    assert bundle.metadata["strictly_before_cutoff"] is True


def test_lineup_builder_weights_known_batters_and_preserves_confirmation(tmp_path) -> None:
    _, _, appearances = _materialized_frames(tmp_path)

    bundle = build_lineup_features(
        appearances,
        lineup_ids=[101, 102, 999],
        opposing_pitcher_hand="L",
        as_of=date(2025, 7, 1),
        prefix="away",
        confirmed=False,
    )

    assert bundle.values["away_lineup_known_batters"] == 2
    assert bundle.values["away_lineup_confirmed"] == 0
    assert bundle.values["away_lineup_missing"] == 1
    assert 0 <= bundle.values["away_lineup_xwoba_90d"] <= 1


def test_bullpen_workload_uses_only_prior_games_and_flags_busy_arm(tmp_path) -> None:
    _, pitches, appearances = _materialized_frames(tmp_path)
    repeated = pd.concat([pitches] * 30, ignore_index=True)

    bundle = build_bullpen_features(
        repeated,
        appearances,
        bullpen_ids=[201, 202],
        high_leverage_ids=[202],
        as_of=date(2025, 7, 1),
        prefix="home",
        unavailable_pitch_threshold_3d=20,
    )

    assert bundle.values["home_bullpen_arms_known"] == 2
    assert bundle.values["home_bullpen_arms_unavailable"] == 1
    assert bundle.values["home_bullpen_high_leverage_unavailable"] == 1
    assert bundle.metadata["strictly_before_cutoff"] is True


def test_bullpen_quality_is_90_days_and_nonconsecutive_days_are_not_back_to_back(
    tmp_path,
) -> None:
    _, pitches, appearances = _materialized_frames(tmp_path)
    old_pa = appearances.iloc[[0]].copy()
    old_pa["game_date"] = date(2024, 1, 1)
    old_pa["pitcher_id"] = 201
    old_pa["pa_xwoba"] = 2.0
    appearances = pd.concat([appearances, old_pa], ignore_index=True)

    bundle = build_bullpen_features(
        pitches,
        appearances,
        bullpen_ids=[201],
        as_of=date(2025, 7, 1),
        prefix="away",
        unavailable_pitch_threshold_3d=100,
    )

    assert bundle.values["away_bullpen_arms_unavailable"] == 0
    assert bundle.values["away_bullpen_available_xwoba_allowed_90d"] == pytest.approx(0.325)


def test_parity_contract_rejects_different_feature_names() -> None:
    historical = StatcastFeatureBundle(values={"x": 1.0}, metadata={})
    live = StatcastFeatureBundle(values={"y": 1.0}, metadata={})

    with pytest.raises(ValueError, match="parity mismatch"):
        assert_feature_contract(historical, live)


def test_parity_contract_requires_cutoff_and_missingness_declarations() -> None:
    no_cutoff = StatcastFeatureBundle(values={"x_missing": 0}, metadata={})
    with pytest.raises(ValueError, match="strict pregame cutoff"):
        assert_feature_contract(no_cutoff, no_cutoff)

    no_missingness = StatcastFeatureBundle(
        values={"x": 1.0},
        metadata={"strictly_before_cutoff": True},
    )
    with pytest.raises(ValueError, match="missingness"):
        assert_feature_contract(no_missingness, no_missingness)


def test_merge_feature_bundles_rejects_duplicate_names() -> None:
    one = StatcastFeatureBundle(values={"x": 1.0}, metadata={})

    with pytest.raises(ValueError, match="Duplicate"):
        merge_feature_bundles(one, one)
