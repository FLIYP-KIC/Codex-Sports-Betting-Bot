from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from nfl_betting_bot.features import NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.modeling import train_nfl_game_distribution_model


def test_nfl_distribution_model_is_coherent_and_forced_shadow() -> None:
    frame = _training_frame()

    result = train_nfl_game_distribution_model(
        frame,
        train_end_season=2023,
        calibration_season=2024,
        holdout_season=2025,
        simulation_samples=250,
    )

    predictions = result.holdout_predictions
    assert len(predictions) == 40
    assert np.allclose(
        predictions[["p_home_win", "p_away_win", "p_tie"]].sum(axis=1),
        1.0,
    )
    assert np.allclose(
        predictions[["p_home_cover", "p_spread_push", "p_away_cover"]].sum(axis=1),
        1.0,
    )
    assert np.allclose(
        predictions[["p_over", "p_total_push", "p_under"]].sum(axis=1),
        1.0,
    )
    assert set(predictions["operating_mode"]) == {"zero_stake_shadow"}
    assert predictions["stake_units"].sum() == 0
    assert result.metrics["promotion"]["eligible"] is False
    assert result.metrics["holdout"]["games"] == 40
    assert 0 <= result.metrics["holdout"]["moneyline_home_ece"] <= 1
    assert sum(
        row["count"]
        for row in result.metrics["holdout"]["moneyline_home_calibration_bins"]
    ) == 40
    assert len(result.metrics["input_provenance"]["canonical_training_frame_sha256"]) == 64


def test_nfl_distribution_model_rejects_non_chronological_splits() -> None:
    with pytest.raises(ValueError, match="strictly chronological"):
        train_nfl_game_distribution_model(
            _training_frame(),
            train_end_season=2024,
            calibration_season=2023,
            holdout_season=2025,
            simulation_samples=250,
        )


def _training_frame() -> pd.DataFrame:
    rng = np.random.default_rng(42)
    rows: list[dict[str, object]] = []
    for season in range(2021, 2026):
        for game_number in range(40):
            features = {
                column: float(rng.normal())
                for column in NFL_GAME_FEATURE_COLUMNS
            }
            latent_margin = 2.0 + 3.0 * features["elo_diff"] + rng.normal(0, 9)
            latent_total = 44.0 + 2.0 * features["home_plays_prior"] + rng.normal(0, 8)
            margin = int(round(latent_margin))
            total = max(abs(margin), int(round(latent_total)))
            if (total - margin) % 2:
                total += 1
            home_score = (total + margin) // 2
            away_score = (total - margin) // 2
            rows.append(
                {
                    "nflverse_game_id": f"{season}_{game_number:02d}_AAA_BBB",
                    "season": season,
                    "game_date": pd.Timestamp(season, 9, 1) + pd.Timedelta(days=game_number),
                    "home_team": "BBB",
                    "away_team": "AAA",
                    "home_score": home_score,
                    "away_score": away_score,
                    "home_margin": margin,
                    "total_points": total,
                    "closing_home_favorite_points": 3.0,
                    "closing_total_points": 44.5,
                    "label_home_win": int(margin > 0),
                    "label_away_win": int(margin < 0),
                    "label_tie": int(margin == 0),
                    **features,
                }
            )
    return pd.DataFrame(rows)
