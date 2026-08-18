from __future__ import annotations

import json
import re
from typing import Any

import pandas as pd


HISTORICAL_ODDS_IDENTITY_VERSION = 2

IDENTITY_ASSIGNMENT_COLUMNS = [
    "retrosheet_game_key",
    "mapping_status",
    "match_method",
    "candidate_count",
    "audit_details",
    "historical_odds_identity_version",
]

EVENT_MAPPING_COLUMNS = [
    "source_id",
    "source_file",
    "source_event_key",
    "source_game_number",
    "source_home_team_id",
    "source_away_team_id",
    "canonical_home_score",
    "canonical_away_score",
    *IDENTITY_ASSIGNMENT_COLUMNS,
]


def reconcile_historical_odds_events(
    odds: pd.DataFrame,
    mart: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Resolve source events to canonical Retrosheet games without guessing.

    Final scores are deliberately confined to this historical identity boundary. The
    returned mapping can be joined to market rows, but callers must not expose the
    score fields as model features.
    """
    _validate_mart(mart)
    working = odds.copy()
    working["game_date"] = pd.to_datetime(working["game_date"]).dt.date
    canonical = mart.copy()
    canonical["game_date"] = pd.to_datetime(canonical["game_date"]).dt.date
    candidate_groups: dict[tuple[Any, str, str], list[int]] = {}
    for index, row in canonical.iterrows():
        teams = sorted([str(row["away_team_id"]), str(row["home_team_id"])])
        candidate_groups.setdefault((row["game_date"], teams[0], teams[1]), []).append(index)

    mappings: list[dict[str, Any]] = []
    event_columns = ["source_id", "source_file", "source_event_key"]
    for event_identity, event_rows in working.groupby(event_columns, dropna=False, sort=False):
        mappings.append(
            _resolve_event(event_identity, event_rows, canonical, candidate_groups)
        )

    mapping = pd.DataFrame(mappings, columns=EVENT_MAPPING_COLUMNS)
    mapping = _mark_duplicate_conflicts(mapping)
    merge_columns = [*event_columns, *IDENTITY_ASSIGNMENT_COLUMNS]
    mapped = working.merge(
        mapping[merge_columns],
        on=event_columns,
        how="left",
        validate="many_to_one",
    )
    return mapped, mapping


def identity_audit_metrics(mapping: pd.DataFrame, staged_rows: int) -> dict[str, int]:
    counts = (
        mapping["mapping_status"].value_counts().to_dict()
        if not mapping.empty
        else {}
    )
    return {
        "identity_version": HISTORICAL_ODDS_IDENTITY_VERSION,
        "source_events": int(len(mapping)),
        "matched_events": int(counts.get("matched", 0)),
        "ambiguous_events": int(counts.get("ambiguous", 0)),
        "unmatched_events": int(counts.get("unmatched", 0)),
        "invalid_source_events": int(counts.get("invalid_source_event", 0)),
        "duplicate_conflicts": int(counts.get("duplicate_conflict", 0)),
        "eligible_staged_rows": int(staged_rows),
    }


def _resolve_event(
    event_identity: tuple[Any, Any, Any],
    event_rows: pd.DataFrame,
    mart: pd.DataFrame,
    candidate_groups: dict[tuple[Any, str, str], list[int]],
) -> dict[str, Any]:
    source_id, source_file, source_event_key = event_identity
    base = {
        "source_id": source_id,
        "source_file": source_file,
        "source_event_key": source_event_key,
        "source_game_number": _single_value(event_rows["source_game_number"]),
        "source_home_team_id": _single_value(event_rows["source_home_team_id"]),
        "source_away_team_id": _single_value(event_rows["source_away_team_id"]),
        "retrosheet_game_key": None,
        "mapping_status": "unmatched",
        "match_method": None,
        "candidate_count": 0,
        "audit_details": None,
        "canonical_home_score": None,
        "canonical_away_score": None,
        "historical_odds_identity_version": HISTORICAL_ODDS_IDENTITY_VERSION,
    }
    dates = _unique_non_null(event_rows["game_date"])
    teams = sorted(
        {
            str(value)
            for column in ("team_id", "opponent_team_id")
            for value in event_rows[column]
            if not _is_null(value)
        }
    )
    if len(dates) != 1 or len(teams) != 2 or teams[0] == teams[1]:
        return _failed_mapping(
            base,
            "invalid_source_event",
            "invalid_event_shape",
            {"dates": [str(value) for value in dates], "teams": teams},
        )

    game_date = dates[0]
    candidate_indexes = candidate_groups.get((game_date, teams[0], teams[1]), [])
    candidates = mart.loc[candidate_indexes].copy()
    base["candidate_count"] = int(len(candidates))
    if candidates.empty:
        return _failed_mapping(
            base,
            "unmatched",
            "no_team_date_candidate",
            {"game_date": str(game_date), "teams": teams},
        )

    source_home = base["source_home_team_id"]
    source_away = base["source_away_team_id"]
    if len(candidates) == 1:
        candidate = candidates.iloc[0]
        role_conflict = bool(
            source_home
            and source_away
            and (
                str(candidate["home_team_id"]) != str(source_home)
                or str(candidate["away_team_id"]) != str(source_away)
            )
        )
        return _matched_mapping(
            base,
            candidate,
            "unique_team_date_role_disagreement" if role_conflict else "unique_team_date",
        )

    source_game_number = _normalize_game_number(base["source_game_number"])
    if source_game_number is not None and "game_number" in candidates.columns:
        numbered = candidates[
            candidates["game_number"].map(_normalize_game_number) == source_game_number
        ]
        if len(numbered) == 1:
            return _matched_mapping(base, numbered.iloc[0], "provider_game_number")

    source_scores = _team_values(event_rows, "actual_runs_for")
    if len(source_scores) == 2:
        score_matches = candidates[
            candidates.apply(lambda row: _scores_match(row, source_scores), axis=1)
        ]
        if len(score_matches) == 1:
            return _matched_mapping(base, score_matches.iloc[0], "final_score_fingerprint")

    source_pitchers = _team_values(event_rows, "source_starting_pitcher")
    if len(source_pitchers) == 2 and {
        "away_starting_pitcher_name",
        "home_starting_pitcher_name",
    }.issubset(candidates.columns):
        pitcher_matches = candidates[
            candidates.apply(lambda row: _pitchers_match(row, source_pitchers), axis=1)
        ]
        if len(pitcher_matches) == 1:
            return _matched_mapping(base, pitcher_matches.iloc[0], "starting_pitcher_fingerprint")

    return _failed_mapping(
        base,
        "ambiguous",
        "multiple_candidates_unresolved",
        {"candidate_keys": _candidate_keys(candidates)},
    )


def _matched_mapping(base: dict[str, Any], candidate: pd.Series, method: str) -> dict[str, Any]:
    result = dict(base)
    source_home = base.get("source_home_team_id")
    source_away = base.get("source_away_team_id")
    role_disagreement = bool(
        source_home
        and source_away
        and (
            str(candidate["home_team_id"]) != str(source_home)
            or str(candidate["away_team_id"]) != str(source_away)
        )
    )
    result.update(
        {
            "retrosheet_game_key": str(candidate["retrosheet_game_key"]),
            "mapping_status": "matched",
            "match_method": method,
            "audit_details": json.dumps(
                {
                    "selected_candidate": str(candidate["retrosheet_game_key"]),
                    "source_role_disagreement": role_disagreement,
                },
                sort_keys=True,
            ),
            "canonical_home_score": _optional_number(candidate.get("home_score")),
            "canonical_away_score": _optional_number(candidate.get("away_score")),
        }
    )
    return result


def _failed_mapping(
    base: dict[str, Any],
    status: str,
    method: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    result = dict(base)
    result.update(
        {
            "mapping_status": status,
            "match_method": method,
            "audit_details": json.dumps(details, sort_keys=True),
        }
    )
    return result


def _mark_duplicate_conflicts(mapping: pd.DataFrame) -> pd.DataFrame:
    if mapping.empty:
        return mapping
    result = mapping.copy()
    matched = result[result["mapping_status"] == "matched"]
    duplicate_groups = matched.groupby(
        ["source_id", "source_file", "retrosheet_game_key"],
        dropna=False,
    )["source_event_key"].transform("nunique")
    conflict_indexes = duplicate_groups[duplicate_groups > 1].index
    for index in conflict_indexes:
        prior = result.at[index, "audit_details"]
        result.at[index, "mapping_status"] = "duplicate_conflict"
        result.at[index, "match_method"] = "duplicate_canonical_mapping"
        result.at[index, "retrosheet_game_key"] = None
        result.at[index, "canonical_home_score"] = None
        result.at[index, "canonical_away_score"] = None
        result.at[index, "audit_details"] = json.dumps(
            {"prior_mapping": prior, "reason": "multiple source events mapped to one game"},
            sort_keys=True,
        )
    return result


def _validate_mart(mart: pd.DataFrame) -> None:
    required = {
        "retrosheet_game_key",
        "game_date",
        "away_team_id",
        "home_team_id",
        "away_score",
        "home_score",
    }
    missing = sorted(required - set(mart.columns))
    if missing:
        raise ValueError("Historical odds identity mart is missing: " + ", ".join(missing))
    if mart["retrosheet_game_key"].duplicated().any():
        raise ValueError("Historical odds identity mart contains duplicate canonical game keys")


def _scores_match(candidate: pd.Series, source_scores: dict[str, Any]) -> bool:
    away_team = str(candidate["away_team_id"])
    home_team = str(candidate["home_team_id"])
    return _numbers_equal(source_scores.get(away_team), candidate.get("away_score")) and _numbers_equal(
        source_scores.get(home_team), candidate.get("home_score")
    )


def _pitchers_match(candidate: pd.Series, source_pitchers: dict[str, Any]) -> bool:
    away_team = str(candidate["away_team_id"])
    home_team = str(candidate["home_team_id"])
    return _pitcher_matches(
        source_pitchers.get(away_team), candidate.get("away_starting_pitcher_name")
    ) and _pitcher_matches(
        source_pitchers.get(home_team), candidate.get("home_starting_pitcher_name")
    )


def _pitcher_matches(source: Any, canonical: Any) -> bool:
    source_key = _source_pitcher_key(source)
    canonical_keys = _canonical_pitcher_keys(canonical)
    return bool(source_key and source_key in canonical_keys)


def _source_pitcher_key(value: Any) -> str | None:
    if _is_null(value):
        return None
    text = str(value).upper().strip()
    text = re.sub(r"[- ][RL]$", "", text)
    compact = re.sub(r"[^A-Z0-9]", "", text)
    return compact or None


def _canonical_pitcher_keys(value: Any) -> set[str]:
    if _is_null(value):
        return set()
    words = re.findall(r"[A-Z0-9]+", str(value).upper())
    if not words:
        return set()
    compact = "".join(words)
    keys = {compact}
    if len(words) >= 2:
        keys.add(words[-1])
        keys.add(words[0][0] + words[-1])
        keys.add(words[-1] + words[0][0])
    return keys


def _team_values(frame: pd.DataFrame, value_column: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if value_column not in frame.columns:
        return result
    for team_id, group in frame.groupby("team_id", dropna=False):
        values = _unique_non_null(group[value_column])
        if not _is_null(team_id) and len(values) == 1:
            result[str(team_id)] = values[0]
    return result


def _single_value(series: pd.Series) -> Any:
    values = _unique_non_null(series)
    return values[0] if len(values) == 1 else None


def _unique_non_null(series: pd.Series) -> list[Any]:
    values: list[Any] = []
    for value in series:
        if _is_null(value) or value in values:
            continue
        values.append(value)
    return values


def _normalize_game_number(value: Any) -> int | None:
    if _is_null(value):
        return None
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _numbers_equal(left: Any, right: Any) -> bool:
    if _is_null(left) or _is_null(right):
        return False
    try:
        return abs(float(left) - float(right)) < 1e-9
    except (TypeError, ValueError):
        return False


def _candidate_keys(frame: pd.DataFrame) -> list[str]:
    return [str(value) for value in frame["retrosheet_game_key"].tolist()]


def _optional_number(value: Any) -> int | float | None:
    if _is_null(value):
        return None
    number = float(value)
    return int(number) if number.is_integer() else number


def _is_null(value: Any) -> bool:
    if value is None:
        return True
    try:
        result = pd.isna(value)
    except (TypeError, ValueError):
        return False
    return bool(result) if isinstance(result, bool) else False
