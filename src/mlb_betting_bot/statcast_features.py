from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd


STATCAST_SCHEMA_VERSION = "statcast-canonical-v1"
PITCH_TABLE = "stg_statcast_pitches"
PLATE_APPEARANCE_TABLE = "stg_statcast_plate_appearances"
MANIFEST_TABLE = "statcast_source_manifests"

CANONICAL_SOURCE_COLUMNS = (
    "game_date",
    "game_pk",
    "at_bat_number",
    "pitch_number",
    "batter",
    "pitcher",
    "fielder_2",
    "stand",
    "p_throws",
    "events",
    "description",
    "pitch_type",
    "release_speed",
    "release_spin_rate",
    "launch_speed",
    "launch_angle",
    "launch_speed_angle",
    "estimated_woba_using_speedangle",
    "woba_value",
    "woba_denom",
    "zone",
    "plate_x",
    "plate_z",
    "sz_top",
    "sz_bot",
)

PITCHER_METRICS = (
    "xwoba_allowed",
    "k_minus_bb_rate",
    "whiff_rate",
    "csw_rate",
    "barrel_rate",
    "hard_hit_rate",
    "avg_fastball_velocity",
)

LINEUP_METRICS = (
    "xwoba",
    "k_rate",
    "bb_rate",
    "barrel_rate",
    "platoon_xwoba",
)


@dataclass(frozen=True)
class StatcastMaterializationResult:
    raw_table: str
    pitch_table: str
    plate_appearance_table: str
    files: int
    pitch_rows: int
    plate_appearance_rows: int
    date_min: date | None
    date_max: date | None


@dataclass(frozen=True)
class StatcastFeatureBundle:
    values: dict[str, float | int]
    metadata: dict[str, Any]

    def merged(self) -> dict[str, float | int]:
        return dict(self.values)


def materialize_statcast_cache(
    files: Sequence[Path],
    duckdb_path: Path,
    *,
    provider: str = "pybaseball",
    raw_table: str = "raw_statcast_pitches",
    pitch_table: str = PITCH_TABLE,
    plate_appearance_table: str = PLATE_APPEARANCE_TABLE,
) -> StatcastMaterializationResult:
    """Materialize cached provider CSVs without making any network request."""
    paths = [Path(path) for path in files]
    if not paths:
        raise ValueError("At least one cached Statcast CSV is required")
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing Statcast files: " + ", ".join(missing))

    import duckdb

    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    path_sql = ", ".join(_sql_literal(str(path)) for path in paths)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{raw_table}" AS
            SELECT *
            FROM read_csv_auto([{path_sql}], union_by_name=true, filename=true)
            """
        )
        available = {
            row[0] for row in conn.execute(f'DESCRIBE "{raw_table}"').fetchall()
        }
        required = {"game_date", "game_pk", "at_bat_number", "pitch_number", "batter", "pitcher"}
        absent = sorted(required - available)
        if absent:
            raise ValueError("Statcast input is missing required columns: " + ", ".join(absent))

        expr = lambda column, cast: _source_expression(column, cast, available)  # noqa: E731
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{pitch_table}" AS
            SELECT
                try_cast(game_date AS DATE) AS game_date,
                {expr('game_pk', 'BIGINT')} AS game_pk,
                {expr('at_bat_number', 'INTEGER')} AS at_bat_number,
                {expr('pitch_number', 'INTEGER')} AS pitch_number,
                {expr('batter', 'BIGINT')} AS batter_id,
                {expr('pitcher', 'BIGINT')} AS pitcher_id,
                {expr('fielder_2', 'BIGINT')} AS catcher_id,
                {expr('stand', 'VARCHAR')} AS batter_side,
                {expr('p_throws', 'VARCHAR')} AS pitcher_hand,
                {expr('events', 'VARCHAR')} AS events,
                {expr('description', 'VARCHAR')} AS description,
                {expr('pitch_type', 'VARCHAR')} AS pitch_type,
                {expr('release_speed', 'DOUBLE')} AS release_speed,
                {expr('release_spin_rate', 'DOUBLE')} AS release_spin_rate,
                {expr('launch_speed', 'DOUBLE')} AS launch_speed,
                {expr('launch_angle', 'DOUBLE')} AS launch_angle,
                {expr('launch_speed_angle', 'INTEGER')} AS launch_speed_angle,
                {expr('estimated_woba_using_speedangle', 'DOUBLE')}
                    AS estimated_woba_using_speedangle,
                {expr('woba_value', 'DOUBLE')} AS woba_value,
                {expr('woba_denom', 'DOUBLE')} AS woba_denom,
                {expr('zone', 'INTEGER')} AS zone,
                {expr('plate_x', 'DOUBLE')} AS plate_x,
                {expr('plate_z', 'DOUBLE')} AS plate_z,
                {expr('sz_top', 'DOUBLE')} AS sz_top,
                {expr('sz_bot', 'DOUBLE')} AS sz_bot,
                CASE WHEN lower(coalesce({expr('description', 'VARCHAR')}, ''))
                    IN ('swinging_strike', 'swinging_strike_blocked', 'missed_bunt')
                    THEN 1 ELSE 0 END AS is_whiff,
                CASE WHEN lower(coalesce({expr('description', 'VARCHAR')}, ''))
                    IN ('called_strike', 'swinging_strike', 'swinging_strike_blocked',
                        'foul', 'foul_tip', 'foul_bunt', 'missed_bunt', 'bunt_foul_tip')
                    THEN 1 ELSE 0 END AS is_csw,
                CASE WHEN lower(coalesce({expr('description', 'VARCHAR')}, ''))
                    LIKE '%swing%' OR lower(coalesce({expr('description', 'VARCHAR')}, ''))
                    LIKE 'foul%' OR lower(coalesce({expr('description', 'VARCHAR')}, ''))
                    IN ('hit_into_play', 'hit_into_play_no_out', 'hit_into_play_score')
                    THEN 1 ELSE 0 END AS is_swing,
                CASE WHEN {expr('launch_speed_angle', 'INTEGER')} = 6 THEN 1 ELSE 0 END
                    AS is_barrel,
                CASE WHEN {expr('launch_speed', 'DOUBLE')} >= 95 THEN 1 ELSE 0 END
                    AS is_hard_hit,
                CAST(filename AS VARCHAR) AS source_file,
                '{STATCAST_SCHEMA_VERSION}' AS schema_version
            FROM "{raw_table}"
            WHERE try_cast(game_date AS DATE) IS NOT NULL
              AND try_cast(game_pk AS BIGINT) IS NOT NULL
            """
        )
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{plate_appearance_table}" AS
            WITH ranked AS (
                SELECT *, row_number() OVER (
                    PARTITION BY game_pk, at_bat_number
                    ORDER BY pitch_number DESC NULLS LAST
                ) AS row_number_in_pa
                FROM "{pitch_table}"
            )
            SELECT
                game_date, game_pk, at_bat_number, batter_id, pitcher_id,
                catcher_id, batter_side, pitcher_hand, events,
                coalesce(estimated_woba_using_speedangle, woba_value) AS pa_xwoba,
                woba_value, woba_denom, is_barrel, is_hard_hit, source_file,
                schema_version
            FROM ranked
            WHERE row_number_in_pa = 1
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS "{MANIFEST_TABLE}" (
                provider VARCHAR,
                schema_version VARCHAR,
                source_file VARCHAR,
                sha256 VARCHAR,
                bytes BIGINT,
                materialized_at TIMESTAMPTZ
            )
            """
        )
        for path in paths:
            conn.execute(
                f"""
                DELETE FROM "{MANIFEST_TABLE}"
                WHERE provider = ? AND schema_version = ? AND source_file = ?
                """,
                [provider, STATCAST_SCHEMA_VERSION, str(path)],
            )
            conn.execute(
                f'INSERT INTO "{MANIFEST_TABLE}" VALUES (?, ?, ?, ?, ?, now())',
                [provider, STATCAST_SCHEMA_VERSION, str(path), _sha256(path), path.stat().st_size],
            )
        pitch_summary = conn.execute(
            f'SELECT count(*), min(game_date), max(game_date) FROM "{pitch_table}"'
        ).fetchone()
        pa_rows = int(
            conn.execute(f'SELECT count(*) FROM "{plate_appearance_table}"').fetchone()[0]
        )
    return StatcastMaterializationResult(
        raw_table=raw_table,
        pitch_table=pitch_table,
        plate_appearance_table=plate_appearance_table,
        files=len(paths),
        pitch_rows=int(pitch_summary[0]),
        plate_appearance_rows=pa_rows,
        date_min=pitch_summary[1],
        date_max=pitch_summary[2],
    )


def load_statcast_frames(
    duckdb_path: Path,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    pitch_table: str = PITCH_TABLE,
    plate_appearance_table: str = PLATE_APPEARANCE_TABLE,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    import duckdb

    clauses: list[str] = []
    params: list[Any] = []
    if start_date:
        clauses.append("game_date >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("game_date <= ?")
        params.append(end_date)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        pitches = conn.execute(
            f'SELECT * FROM "{pitch_table}" {where} ORDER BY game_date, game_pk, at_bat_number, pitch_number',
            params,
        ).df()
        appearances = conn.execute(
            f'SELECT * FROM "{plate_appearance_table}" {where} ORDER BY game_date, game_pk, at_bat_number',
            params,
        ).df()
    return pitches, appearances


def build_pitcher_features(
    pitches: pd.DataFrame,
    plate_appearances: pd.DataFrame,
    *,
    pitcher_id: int | None,
    as_of: date | datetime,
    prefix: str,
) -> StatcastFeatureBundle:
    cutoff = _as_date(as_of)
    if pitcher_id is None:
        return _missing_pitcher_bundle(prefix, reason="pitcher_unknown")
    pitcher_pitches = _history_before(pitches, cutoff)
    pitcher_pitches = pitcher_pitches[pitcher_pitches["pitcher_id"] == pitcher_id].copy()
    pitcher_pa = _history_before(plate_appearances, cutoff)
    pitcher_pa = pitcher_pa[pitcher_pa["pitcher_id"] == pitcher_id].copy()
    if pitcher_pitches.empty:
        return _missing_pitcher_bundle(prefix, reason="no_prior_statcast")

    values: dict[str, float | int] = {}
    sample_sizes: dict[str, int] = {}
    for days in (30, 90, 365):
        start = cutoff - timedelta(days=days)
        window_pitches = pitcher_pitches[
            pd.to_datetime(pitcher_pitches["game_date"]).dt.date >= start
        ]
        window_pa = pitcher_pa[pd.to_datetime(pitcher_pa["game_date"]).dt.date >= start]
        metrics = _pitcher_window_metrics(window_pitches, window_pa)
        for metric, value in metrics.items():
            values[f"{prefix}_{metric}_{days}d"] = value
        sample_sizes[f"{days}d_pitches"] = int(len(window_pitches))
        sample_sizes[f"{days}d_pa"] = int(len(window_pa))

    recent = pitcher_pitches[
        pd.to_datetime(pitcher_pitches["game_date"]).dt.date >= cutoff - timedelta(days=7)
    ]
    last_day = pd.to_datetime(pitcher_pitches["game_date"]).dt.date.max()
    values[f"{prefix}_pitch_count_7d"] = int(len(recent))
    values[f"{prefix}_days_since_appearance"] = int((cutoff - last_day).days)
    values[f"{prefix}_statcast_missing"] = 0
    values[f"{prefix}_statcast_pa_90d"] = sample_sizes["90d_pa"]
    return StatcastFeatureBundle(
        values=values,
        metadata={
            "as_of": cutoff.isoformat(),
            "strictly_before_cutoff": True,
            "source_max_date": last_day.isoformat(),
            "sample_sizes": sample_sizes,
            "missing_reason": None,
        },
    )


def build_lineup_features(
    plate_appearances: pd.DataFrame,
    *,
    lineup_ids: Sequence[int],
    opposing_pitcher_hand: str | None,
    as_of: date | datetime,
    prefix: str,
    confirmed: bool,
) -> StatcastFeatureBundle:
    cutoff = _as_date(as_of)
    history = _history_before(plate_appearances, cutoff)
    start = cutoff - timedelta(days=90)
    history = history[pd.to_datetime(history["game_date"]).dt.date >= start]
    ordered_ids = [int(player_id) for player_id in lineup_ids if player_id is not None][:9]
    weights = np.array([1.10, 1.08, 1.06, 1.03, 1.0, 0.97, 0.94, 0.91, 0.88])
    player_rows: list[dict[str, float]] = []
    known_weights: list[float] = []
    for index, player_id in enumerate(ordered_ids):
        batter = history[history["batter_id"] == player_id]
        if batter.empty:
            continue
        platoon = batter
        if opposing_pitcher_hand:
            split = batter[batter["pitcher_hand"] == opposing_pitcher_hand]
            if len(split) >= 20:
                platoon = split
        player_rows.append(
            {
                "xwoba": _mean_or_default(batter["pa_xwoba"], 0.320),
                "k_rate": _event_rate(batter, {"strikeout", "strikeout_double_play"}),
                "bb_rate": _event_rate(batter, {"walk", "intent_walk"}),
                "barrel_rate": _mean_or_default(batter["is_barrel"], 0.0),
                "platoon_xwoba": _mean_or_default(platoon["pa_xwoba"], 0.320),
            }
        )
        known_weights.append(float(weights[index]))

    values: dict[str, float | int] = {}
    if not player_rows:
        for metric in LINEUP_METRICS:
            values[f"{prefix}_lineup_{metric}_90d"] = 0.0
        missing_reason = "no_known_lineup_history"
    else:
        for metric in LINEUP_METRICS:
            values[f"{prefix}_lineup_{metric}_90d"] = float(
                np.average([row[metric] for row in player_rows], weights=known_weights)
            )
        missing_reason = None
    values[f"{prefix}_lineup_known_batters"] = len(player_rows)
    values[f"{prefix}_lineup_confirmed"] = int(confirmed)
    values[f"{prefix}_lineup_missing"] = int(len(player_rows) < 7)
    return StatcastFeatureBundle(
        values=values,
        metadata={
            "as_of": cutoff.isoformat(),
            "strictly_before_cutoff": True,
            "lineup_ids": ordered_ids,
            "known_batters": len(player_rows),
            "missing_reason": missing_reason,
        },
    )


def build_bullpen_features(
    pitches: pd.DataFrame,
    plate_appearances: pd.DataFrame,
    *,
    bullpen_ids: Sequence[int],
    high_leverage_ids: Sequence[int] = (),
    as_of: date | datetime,
    prefix: str,
    unavailable_pitch_threshold_3d: int = 55,
) -> StatcastFeatureBundle:
    cutoff = _as_date(as_of)
    ids = {int(player_id) for player_id in bullpen_ids if player_id is not None}
    high_leverage = {int(player_id) for player_id in high_leverage_ids if player_id is not None}
    history = _history_before(pitches, cutoff)
    history = history[history["pitcher_id"].isin(ids)].copy()
    pa_history = _history_before(plate_appearances, cutoff)
    pa_history = pa_history[pa_history["pitcher_id"].isin(ids)].copy()
    pa_history = pa_history[
        pd.to_datetime(pa_history["game_date"]).dt.date >= cutoff - timedelta(days=90)
    ]
    values: dict[str, float | int] = {}
    for days in (1, 3, 7):
        start = cutoff - timedelta(days=days)
        window = history[pd.to_datetime(history["game_date"]).dt.date >= start]
        values[f"{prefix}_bullpen_pitches_{days}d"] = int(len(window))

    unavailable: set[int] = set()
    for pitcher_id in ids:
        pitcher_history = history[history["pitcher_id"] == pitcher_id]
        recent_three = pitcher_history[
            pd.to_datetime(pitcher_history["game_date"]).dt.date
            >= cutoff - timedelta(days=3)
        ]
        appearance_days = sorted(set(pd.to_datetime(recent_three["game_date"]).dt.date))
        pitched_back_to_back = any(
            (current - previous).days == 1
            for previous, current in zip(appearance_days, appearance_days[1:], strict=False)
        )
        if len(recent_three) >= unavailable_pitch_threshold_3d or pitched_back_to_back:
            unavailable.add(pitcher_id)
    available = ids - unavailable
    available_pa = pa_history[pa_history["pitcher_id"].isin(available)]
    values[f"{prefix}_bullpen_arms_known"] = len(ids)
    values[f"{prefix}_bullpen_arms_unavailable"] = len(unavailable)
    values[f"{prefix}_bullpen_high_leverage_unavailable"] = len(unavailable & high_leverage)
    values[f"{prefix}_bullpen_available_xwoba_allowed_90d"] = _mean_or_default(
        available_pa["pa_xwoba"] if not available_pa.empty else pd.Series(dtype=float),
        0.320,
    )
    values[f"{prefix}_bullpen_missing"] = int(not ids or history.empty)
    return StatcastFeatureBundle(
        values=values,
        metadata={
            "as_of": cutoff.isoformat(),
            "strictly_before_cutoff": True,
            "bullpen_ids": sorted(ids),
            "unavailable_ids": sorted(unavailable),
            "missing_reason": "bullpen_unknown" if not ids else None,
        },
    )


def assert_feature_contract(
    historical: StatcastFeatureBundle,
    live: StatcastFeatureBundle,
) -> None:
    historical_keys = set(historical.values)
    live_keys = set(live.values)
    if historical_keys != live_keys:
        missing_live = sorted(historical_keys - live_keys)
        missing_historical = sorted(live_keys - historical_keys)
        raise ValueError(
            "Statcast feature parity mismatch; "
            f"missing_live={missing_live}, missing_historical={missing_historical}"
        )
    for name in sorted(historical_keys):
        for label, value in (("historical", historical.values[name]), ("live", live.values[name])):
            if not isinstance(value, (int, float, np.integer, np.floating)):
                raise TypeError(f"{label} feature {name} is not numeric")
    for label, bundle in (("historical", historical), ("live", live)):
        if bundle.metadata.get("strictly_before_cutoff") is not True:
            raise ValueError(f"{label} bundle does not declare a strict pregame cutoff")
    if not any(name.endswith("_missing") for name in historical_keys):
        raise ValueError("Statcast feature contract requires an explicit missingness feature")


def merge_feature_bundles(*bundles: StatcastFeatureBundle) -> StatcastFeatureBundle:
    values: dict[str, float | int] = {}
    metadata: dict[str, Any] = {"components": []}
    for bundle in bundles:
        overlap = set(values) & set(bundle.values)
        if overlap:
            raise ValueError("Duplicate feature names: " + ", ".join(sorted(overlap)))
        values.update(bundle.values)
        metadata["components"].append(bundle.metadata)
    return StatcastFeatureBundle(values=values, metadata=metadata)


def _pitcher_window_metrics(
    pitches: pd.DataFrame,
    plate_appearances: pd.DataFrame,
) -> dict[str, float]:
    events = plate_appearances["events"].fillna("").astype(str).str.lower()
    strikeouts = events.isin({"strikeout", "strikeout_double_play"}).sum()
    walks = events.isin({"walk", "intent_walk"}).sum()
    denominators = max(1, len(plate_appearances))
    fastballs = pitches[pitches["pitch_type"].isin({"FF", "SI", "FC"})]
    return {
        "xwoba_allowed": _mean_or_default(plate_appearances["pa_xwoba"], 0.320),
        "k_minus_bb_rate": float((strikeouts - walks) / denominators),
        "whiff_rate": float(pitches["is_whiff"].sum() / max(1, pitches["is_swing"].sum())),
        "csw_rate": float(pitches["is_csw"].sum() / max(1, len(pitches))),
        "barrel_rate": _mean_or_default(plate_appearances["is_barrel"], 0.0),
        "hard_hit_rate": _mean_or_default(plate_appearances["is_hard_hit"], 0.0),
        "avg_fastball_velocity": _mean_or_default(fastballs["release_speed"], 0.0),
    }


def _missing_pitcher_bundle(prefix: str, *, reason: str) -> StatcastFeatureBundle:
    values: dict[str, float | int] = {}
    for days in (30, 90, 365):
        for metric in PITCHER_METRICS:
            values[f"{prefix}_{metric}_{days}d"] = 0.0
    values[f"{prefix}_pitch_count_7d"] = 0
    values[f"{prefix}_days_since_appearance"] = 0
    values[f"{prefix}_statcast_missing"] = 1
    values[f"{prefix}_statcast_pa_90d"] = 0
    return StatcastFeatureBundle(
        values=values,
        metadata={
            "strictly_before_cutoff": True,
            "source_max_date": None,
            "sample_sizes": {},
            "missing_reason": reason,
        },
    )


def _history_before(frame: pd.DataFrame, cutoff: date) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    dates = pd.to_datetime(frame["game_date"]).dt.date
    return frame.loc[dates < cutoff].copy()


def _event_rate(frame: pd.DataFrame, events: set[str]) -> float:
    if frame.empty:
        return 0.0
    values = frame["events"].fillna("").astype(str).str.lower()
    return float(values.isin(events).mean())


def _mean_or_default(values: pd.Series, default: float) -> float:
    numeric = pd.to_numeric(values, errors="coerce").dropna()
    return float(numeric.mean()) if not numeric.empty else float(default)


def _as_date(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value


def _source_expression(column: str, cast: str, available: set[str]) -> str:
    if column not in available:
        return f"CAST(NULL AS {cast})"
    return f'try_cast("{column}" AS {cast})'


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
