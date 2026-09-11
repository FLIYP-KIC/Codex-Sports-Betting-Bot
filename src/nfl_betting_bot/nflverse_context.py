from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from nfl_betting_bot.identity import is_nflverse_game_id, normalize_identity, team_display_name


NFLVERSE_CONTEXT_SOURCE_KEY = "nflverse"
NFLVERSE_INJURY_REQUIRED_COLUMNS = frozenset(
    {
        "season",
        "game_type",
        "team",
        "week",
        "gsis_id",
        "position",
        "full_name",
        "report_primary_injury",
        "report_status",
        "practice_primary_injury",
        "practice_status",
    }
)
NFLVERSE_DEPTH_REQUIRED_COLUMNS = frozenset(
    {
        "dt",
        "team",
        "player_name",
        "gsis_id",
        "pos_grp",
        "pos_name",
        "pos_abb",
        "pos_slot",
        "pos_rank",
    }
)
_QB_REPORT_PROBABILITIES = {
    "out": 0.0,
    "doubtful": 0.15,
    "questionable": 0.65,
}


class NFLverseContextContractError(ValueError):
    """Raised when an nflverse context asset cannot be used without guessing."""


@dataclass(frozen=True)
class NFLverseContextBuild:
    source_url: str
    payload: dict[str, Any] | None
    source_rows_seen: int
    records_built: int
    events_covered: int
    rows_skipped: int
    timestamp_semantics: str


def build_nflverse_injury_context(
    events: Iterable[dict[str, Any]],
    *,
    injuries_file: Path,
    fetched_at: datetime,
) -> NFLverseContextBuild:
    """Build conservative first-known injury/practice records for upcoming games."""

    captured = _aware(fetched_at, "fetched_at")
    frame = _load_parquet(injuries_file, NFLVERSE_INJURY_REQUIRED_COLUMNS)
    source_url = _source_url("injuries", injuries_file)
    records: list[dict[str, Any]] = []
    events_covered: set[str] = set()
    matched_rows = 0
    for event in _eligible_events(events, captured):
        season, week = _event_season_week(event)
        teams = _event_team_abbreviations(event)
        event_rows = frame[
            (frame["season"] == season)
            & (frame["week"] == week)
            & frame["game_type"].astype(str).str.upper().eq("REG")
            & frame["team"].astype(str).str.upper().isin(teams)
        ]
        if event_rows.empty:
            continue
        events_covered.add(str(event["provider_event_id"]))
        matched_rows += len(event_rows)
        for row in event_rows.to_dict("records"):
            base = _player_record_base(
                event,
                team_abbreviation=str(row["team"]),
                gsis_id=row.get("gsis_id"),
                player_name=row.get("full_name"),
                published_at=captured,
                observed_at=captured,
                provider_updated_at=None,
                record_suffix=f"w{week}:{_player_key(row)}",
            )
            report_status = _text(row.get("report_status"))
            report_injury = _text(row.get("report_primary_injury"))
            practice_status = _text(row.get("practice_status"))
            practice_injury = _text(row.get("practice_primary_injury"))
            if report_status or report_injury:
                records.append(
                    {
                        **base,
                        "record_id": f"injury:{base['record_id']}",
                        "family": "injury",
                        "facts": {
                            "game_status": report_status,
                            "body_area": report_injury,
                            "position": _text(row.get("position")),
                            "timestamp_semantics": "local_capture_is_first_known_time",
                        },
                    }
                )
                if _text(row.get("position")).upper() == "QB":
                    records.append(
                        {
                            **base,
                            "record_id": f"qb-status:{base['record_id']}",
                            "family": "qb_status",
                            "facts": {
                                "status": report_status,
                                "starter_probability": _QB_REPORT_PROBABILITIES.get(
                                    report_status.lower(), 0.5
                                ),
                                "derivation": "injury_report_status_policy_v1",
                            },
                        }
                    )
            if practice_status or practice_injury:
                records.append(
                    {
                        **base,
                        "record_id": f"practice:{base['record_id']}",
                        "family": "practice",
                        "facts": {
                            "participation": practice_status,
                            "body_area": practice_injury,
                            "position": _text(row.get("position")),
                            "timestamp_semantics": "local_capture_is_first_known_time",
                        },
                    }
                )
    return _build_result(
        source_url=source_url,
        records=records,
        source_rows_seen=len(frame),
        events_covered=len(events_covered),
        rows_skipped=len(frame) - matched_rows,
        timestamp_semantics="local_capture_is_first_known_time",
    )


def build_nflverse_depth_chart_context(
    events: Iterable[dict[str, Any]],
    *,
    depth_charts_file: Path,
    fetched_at: datetime,
) -> NFLverseContextBuild:
    """Build latest-observed depth and QB1 records for each upcoming team/game."""

    captured = _aware(fetched_at, "fetched_at")
    frame = _load_parquet(depth_charts_file, NFLVERSE_DEPTH_REQUIRED_COLUMNS)
    source_url = _source_url("depth_charts", depth_charts_file)
    frame = frame.copy()
    frame["_provider_updated_at"] = pd.to_datetime(frame["dt"], utc=True, errors="coerce")
    if frame["_provider_updated_at"].isna().any():
        raise NFLverseContextContractError("depth-chart dt contains an invalid timestamp")
    records: list[dict[str, Any]] = []
    events_covered: set[str] = set()
    selected_source_rows: set[int] = set()
    for event in _eligible_events(events, captured):
        teams = _event_team_abbreviations(event)
        kickoff = _aware(event["scheduled_start"], "scheduled_start")
        for team in teams:
            candidates = frame[
                frame["team"].astype(str).str.upper().eq(team)
                & (frame["_provider_updated_at"] <= captured)
                & (frame["_provider_updated_at"] < kickoff)
            ]
            if candidates.empty:
                continue
            latest_at = candidates["_provider_updated_at"].max()
            snapshot = candidates[candidates["_provider_updated_at"] == latest_at]
            events_covered.add(str(event["provider_event_id"]))
            for source_index, source_row in snapshot.iterrows():
                row = source_row.to_dict()
                if not _text(row.get("player_name")):
                    continue
                selected_source_rows.add(int(source_index))
                rank = _positive_int(row.get("pos_rank"), "pos_rank")
                provider_updated_at = _aware(
                    row["_provider_updated_at"].to_pydatetime(), "provider_updated_at"
                )
                base = _player_record_base(
                    event,
                    team_abbreviation=team,
                    gsis_id=row.get("gsis_id"),
                    player_name=row.get("player_name"),
                    published_at=provider_updated_at,
                    observed_at=captured,
                    provider_updated_at=provider_updated_at,
                    record_suffix=(
                        f"{provider_updated_at.strftime('%Y%m%dT%H%M%SZ')}:"
                        f"{_player_key(row)}:{_text(row.get('pos_abb'))}:"
                        f"{_positive_int(row.get('pos_slot'), 'pos_slot')}:{rank}"
                    ),
                )
                records.append(
                    {
                        **base,
                        "record_id": f"depth:{base['record_id']}",
                        "family": "depth_chart",
                        "facts": {
                            "position": _text(row.get("pos_abb"))
                            or _text(row.get("pos_name")),
                            "depth_rank": rank,
                            "starter_probability": 1.0 if rank == 1 else 0.0,
                            "source_confidence": 0.75,
                            "formation": _text(row.get("pos_grp")),
                            "position_slot": _positive_int(row.get("pos_slot"), "pos_slot"),
                            "starter_semantics": "listed_first_at_position_slot",
                            "timestamp_semantics": "provider_dt_and_local_capture",
                        },
                    }
                )
                if _text(row.get("pos_abb")).upper() == "QB" and rank == 1:
                    records.append(
                        {
                            **base,
                            "record_id": f"qb-depth:{base['record_id']}",
                            "family": "qb_status",
                            "facts": {
                                "status": "listed_qb1",
                                "starter_probability": 1.0,
                                "derivation": "dated_depth_chart_qb1_v1",
                            },
                        }
                    )
    return _build_result(
        source_url=source_url,
        records=records,
        source_rows_seen=len(frame),
        events_covered=len(events_covered),
        rows_skipped=len(frame) - len(selected_source_rows),
        timestamp_semantics="provider_dt_and_local_capture",
    )


def _build_result(
    *,
    source_url: str,
    records: list[dict[str, Any]],
    source_rows_seen: int,
    events_covered: int,
    rows_skipped: int,
    timestamp_semantics: str,
) -> NFLverseContextBuild:
    payload = None
    if records:
        payload = {
            "schema_version": 1,
            "sport_key": "nfl",
            "source_key": NFLVERSE_CONTEXT_SOURCE_KEY,
            "source_url": source_url,
            "records": records,
        }
    return NFLverseContextBuild(
        source_url=source_url,
        payload=payload,
        source_rows_seen=source_rows_seen,
        records_built=len(records),
        events_covered=events_covered,
        rows_skipped=rows_skipped,
        timestamp_semantics=timestamp_semantics,
    )


def _player_record_base(
    event: dict[str, Any],
    *,
    team_abbreviation: str,
    gsis_id: object,
    player_name: object,
    published_at: datetime,
    observed_at: datetime,
    provider_updated_at: datetime | None,
    record_suffix: str,
) -> dict[str, Any]:
    kickoff = _aware(event["scheduled_start"], "scheduled_start")
    team = team_abbreviation.strip().upper()
    team_name = team_display_name(f"nfl:team:{team}")
    home_name = team_display_name(str(event.get("home_participant_key") or ""))
    away_name = team_display_name(str(event.get("away_participant_key") or ""))
    player = _text(player_name)
    if team_name is None or home_name is None or away_name is None or not player:
        raise NFLverseContextContractError("event/team/player identity is incomplete")
    player_id = _text(gsis_id) or f"name:{normalize_identity(player)}"
    event_id = str(event.get("provider_event_id") or "").strip()
    if not event_id:
        raise NFLverseContextContractError("event provider identity is incomplete")
    return {
        "record_id": f"{event_id}:{team}:{record_suffix}",
        "family": "",
        "published_at": published_at.isoformat(),
        "observed_at": observed_at.isoformat(),
        "provider_updated_at": (
            provider_updated_at.isoformat() if provider_updated_at is not None else None
        ),
        "valid_from": observed_at.isoformat(),
        "valid_to": kickoff.isoformat(),
        "event": {
            "provider_event_id": event_id,
            "commence_time": kickoff.isoformat(),
            "home_team": home_name,
            "away_team": away_name,
        },
        "team": {"provider_id": team, "name": team_name},
        "player": {"provider_id": player_id, "name": player},
        "venue": None,
        "facts": {},
    }


def _eligible_events(
    events: Iterable[dict[str, Any]], captured: datetime
) -> list[dict[str, Any]]:
    eligible = []
    for event in events:
        if str(event.get("provider") or "") != "nflverse" or not is_nflverse_game_id(
            event.get("provider_event_id")
        ):
            continue
        kickoff = _aware(event.get("scheduled_start"), "scheduled_start")
        if kickoff > captured:
            try:
                _event_season_week(event)
                _event_team_abbreviations(event)
            except NFLverseContextContractError:
                # Some fixture-only canonical rows intentionally use synthetic
                # provider IDs. They are not nflverse schedule identities.
                continue
            eligible.append(event)
    return eligible


def _event_season_week(event: dict[str, Any]) -> tuple[int, int]:
    event_id = str(event.get("provider_event_id") or "")
    parts = event_id.split("_")
    if len(parts) < 4 or not parts[0].isdigit() or not parts[1].isdigit():
        raise NFLverseContextContractError(
            "canonical event must retain an nflverse season/week provider ID"
        )
    return int(parts[0]), int(parts[1])


def _event_team_abbreviations(event: dict[str, Any]) -> tuple[str, str]:
    values = []
    for field in ("home_participant_key", "away_participant_key"):
        value = str(event.get(field) or "")
        if not value.startswith("nfl:team:"):
            raise NFLverseContextContractError("canonical event team identity is invalid")
        values.append(value.rsplit(":", 1)[-1].upper())
    return values[0], values[1]


def _load_parquet(path: Path, required: frozenset[str]) -> pd.DataFrame:
    if not path.is_file() or path.suffix.lower() != ".parquet":
        raise NFLverseContextContractError(f"expected nflverse parquet asset: {path}")
    import duckdb

    with duckdb.connect() as conn:
        description = conn.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [str(path.resolve())]
        ).fetchall()
        columns = {str(row[0]) for row in description}
        missing = sorted(required - columns)
        if missing:
            raise NFLverseContextContractError(
                "nflverse context asset is missing columns: " + ", ".join(missing)
            )
        return conn.execute(
            "SELECT * FROM read_parquet(?)", [str(path.resolve())]
        ).fetchdf()


def _source_url(dataset: str, path: Path) -> str:
    stem = path.stem
    prefix = f"{dataset}_"
    if not stem.startswith(prefix) or not stem.removeprefix(prefix).isdigit():
        raise NFLverseContextContractError(
            f"{dataset} file must retain its nflverse season filename"
        )
    return (
        "https://github.com/nflverse/nflverse-data/releases/download/"
        f"{dataset}/{path.name}"
    )


def _player_key(row: dict[str, Any]) -> str:
    return _text(row.get("gsis_id")) or f"name-{normalize_identity(_text(row.get('full_name')) or _text(row.get('player_name')))}"


def _positive_int(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise NFLverseContextContractError(f"{label} must be a positive integer")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise NFLverseContextContractError(f"{label} must be a positive integer") from exc
    if result <= 0:
        raise NFLverseContextContractError(f"{label} must be a positive integer")
    return result


def _text(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _aware(value: object, label: str) -> datetime:
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise NFLverseContextContractError(f"{label} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)
