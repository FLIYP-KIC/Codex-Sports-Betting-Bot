from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from nfl_betting_bot.context import NFL_CONTEXT_FAMILIES, audit_nfl_context_cutoff
from nfl_betting_bot.features import NFL_FEATURE_VERSION, NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.odds_snapshots import ODDS_PROVIDER, requested_nfl_snapshot_at
from sports_betting_core.domain import SnapshotRole
from sports_betting_core.pricing import no_vig_probabilities


NFL_PREGAME_FEATURE_VERSION = "nfl-game-pregame-v0.2.0"
NFL_PREGAME_OPERATING_MODE = "zero_stake_shadow"
_OL_POSITIONS = frozenset({"C", "G", "OG", "OL", "OT", "T"})
_FIXED_ROLES = frozenset(
    {SnapshotRole.T72, SnapshotRole.T24, SnapshotRole.T90, SnapshotRole.T30, SnapshotRole.T5}
)


class NFLPregameFeatureError(ValueError):
    """Raised when a feature input cannot satisfy the point-in-time contract."""


@dataclass(frozen=True)
class NFLPregameFeatureSnapshot:
    canonical_event_id: str
    cutoff_role: str
    as_of: datetime
    source_cutoff: datetime
    context_source_cutoff: datetime | None
    market_source_cutoff: datetime | None
    baseline_source_cutoff: datetime
    features: dict[str, float]
    missingness: dict[str, bool]
    source_manifest: dict[str, Any]
    source_manifest_sha256: str
    feature_sha256: str
    canonical_event_start: datetime
    context_excluded_counts: dict[str, int]
    market_excluded_counts: dict[str, int]

    def as_record(self) -> dict[str, Any]:
        return {
            "sport_key": "nfl",
            "canonical_event_id": self.canonical_event_id,
            "feature_version": NFL_PREGAME_FEATURE_VERSION,
            "cutoff_role": self.cutoff_role,
            "as_of": self.as_of,
            "source_cutoff": self.source_cutoff,
            "features": self.features,
            "missingness": self.missingness,
            "leakage_safe": True,
            "canonical_event_start": self.canonical_event_start,
            "context_source_cutoff": self.context_source_cutoff,
            "market_source_cutoff": self.market_source_cutoff,
            "baseline_source_cutoff": self.baseline_source_cutoff,
            "source_manifest": self.source_manifest,
            "source_manifest_sha256": self.source_manifest_sha256,
            "feature_sha256": self.feature_sha256,
            "operating_mode": NFL_PREGAME_OPERATING_MODE,
        }


def build_nfl_pregame_feature_snapshot(
    *,
    event: dict[str, Any],
    cutoff_role: SnapshotRole,
    baseline_features: dict[str, Any],
    baseline_source_cutoff: datetime,
    context_records: Iterable[dict[str, Any]],
    market_quotes: Iterable[dict[str, Any]],
    prior_schedule_records: Iterable[dict[str, Any]],
    as_of: datetime | None = None,
    baseline_feature_version: str = NFL_FEATURE_VERSION,
) -> NFLPregameFeatureSnapshot:
    """Build one deterministic feature record using only cutoff-safe inputs."""

    event_id, kickoff, home_key, away_key = _validate_event(event)
    cutoff = _feature_cutoff(cutoff_role, kickoff=kickoff, as_of=as_of)
    if baseline_feature_version != NFL_FEATURE_VERSION:
        raise NFLPregameFeatureError(f"baseline feature version must be {NFL_FEATURE_VERSION}")
    baseline_cutoff = _aware(baseline_source_cutoff, "baseline_source_cutoff")
    if baseline_cutoff > cutoff:
        raise NFLPregameFeatureError("baseline source cutoff is after the feature cutoff")
    if event.get("source_updated_at") is not None:
        event_known_at = _aware(event["source_updated_at"], "event.source_updated_at")
        if event_known_at > cutoff:
            raise NFLPregameFeatureError("canonical event schedule was not known by the cutoff")
    else:
        event_known_at = baseline_cutoff

    features = _baseline_features(baseline_features)
    missingness: dict[str, bool] = {"baseline_features": False}
    context_input = [
        record for record in context_records if str(record.get("canonical_event_id")) == event_id
    ]
    realized_weather = [
        record
        for record in context_input
        if record.get("context_family") == "weather"
        and str((record.get("facts") or {}).get("observation_type", "forecast")).lower()
        in {"realized", "observation", "final"}
    ]
    realized_ids = {id(record) for record in realized_weather}
    context_audit = audit_nfl_context_cutoff(
        (record for record in context_input if id(record) not in realized_ids),
        as_of=cutoff,
        valid_at=kickoff,
        required_families=NFL_CONTEXT_FAMILIES,
    )
    context_excluded = dict(context_audit.excluded_counts)
    if realized_weather:
        context_excluded["realized_weather"] = len(realized_weather)
    selected_context = list(context_audit.selected_records)
    _add_context_features(
        features,
        missingness,
        selected_context,
        home_key=home_key,
        away_key=away_key,
    )
    for family in NFL_CONTEXT_FAMILIES:
        missingness[f"context_{family}"] = family in context_audit.missing_families

    market_features, market_missing, selected_quotes, market_excluded = _market_features(
        market_quotes,
        event_id=event_id,
        kickoff=kickoff,
        home_key=home_key,
        away_key=away_key,
        cutoff_role=cutoff_role,
        cutoff=cutoff,
    )
    features.update(market_features)
    missingness.update(market_missing)

    schedule_features, schedule_missing, selected_schedules, schedule_excluded = _travel_features(
        prior_schedule_records,
        selected_context=selected_context,
        home_key=home_key,
        away_key=away_key,
        kickoff=kickoff,
        cutoff=cutoff,
    )
    features.update(schedule_features)
    missingness.update(schedule_missing)
    context_excluded.update({f"schedule_{key}": value for key, value in schedule_excluded.items()})

    context_cutoff = _max_optional(_knowledge_time(record) for record in selected_context)
    market_cutoff = _max_optional(_quote_knowledge_time(record) for record in selected_quotes)
    schedule_cutoff = _max_optional(
        _optional_aware(record.get("known_at"), "schedule.known_at")
        for record in selected_schedules
    )
    all_cutoffs = [baseline_cutoff, event_known_at]
    all_cutoffs.extend(
        value for value in (context_cutoff, market_cutoff, schedule_cutoff) if value is not None
    )
    source_cutoff = max(all_cutoffs)
    if source_cutoff > cutoff:
        raise NFLPregameFeatureError("selected source cutoff is after the feature cutoff")

    source_manifest = {
        "schema_version": 1,
        "operating_mode": NFL_PREGAME_OPERATING_MODE,
        "canonical_event_id": event_id,
        "canonical_event_start": kickoff.isoformat(),
        "cutoff_role": cutoff_role.value,
        "as_of": cutoff.isoformat(),
        "baseline": {
            "feature_version": baseline_feature_version,
            "source_cutoff": baseline_cutoff.isoformat(),
            "sha256": _sha256(baseline_features),
        },
        "context_records": sorted(_context_manifest_item(record) for record in selected_context),
        "market_quotes": sorted(_market_manifest_item(record) for record in selected_quotes),
        "prior_schedule_records": sorted(
            _schedule_manifest_item(record) for record in selected_schedules
        ),
        "context_excluded_counts": dict(sorted(context_excluded.items())),
        "market_excluded_counts": dict(sorted(market_excluded.items())),
        "missing_keys": sorted(key for key, value in missingness.items() if value),
        "nflverse_schedule_lines_used_as_prices": False,
    }
    source_manifest_sha256 = nfl_pregame_source_manifest_sha256(source_manifest)
    feature_sha256 = nfl_pregame_feature_sha256(
        event_id=event_id,
        cutoff_role=cutoff_role.value,
        as_of=cutoff,
        features=features,
        missingness=missingness,
        source_manifest_sha256=source_manifest_sha256,
    )
    return NFLPregameFeatureSnapshot(
        canonical_event_id=event_id,
        cutoff_role=cutoff_role.value,
        as_of=cutoff,
        source_cutoff=source_cutoff,
        context_source_cutoff=context_cutoff,
        market_source_cutoff=market_cutoff,
        baseline_source_cutoff=baseline_cutoff,
        features=dict(sorted(features.items())),
        missingness=dict(sorted(missingness.items())),
        source_manifest=source_manifest,
        source_manifest_sha256=source_manifest_sha256,
        feature_sha256=feature_sha256,
        canonical_event_start=kickoff,
        context_excluded_counts=dict(sorted(context_excluded.items())),
        market_excluded_counts=dict(sorted(market_excluded.items())),
    )


def _validate_event(event: dict[str, Any]) -> tuple[str, datetime, str, str]:
    required = {
        "id",
        "scheduled_start",
        "home_participant_key",
        "away_participant_key",
    }
    missing = sorted(required - event.keys())
    if missing:
        raise NFLPregameFeatureError("event missing fields: " + ", ".join(missing))
    event_id = str(event["id"])
    home_key = str(event["home_participant_key"])
    away_key = str(event["away_participant_key"])
    if not event_id or not home_key.startswith("nfl:team:") or not away_key.startswith("nfl:team:"):
        raise NFLPregameFeatureError("event identity is invalid")
    if home_key == away_key:
        raise NFLPregameFeatureError("event teams must be distinct")
    return event_id, _aware(event["scheduled_start"], "event.scheduled_start"), home_key, away_key


def nfl_pregame_source_manifest_sha256(source_manifest: dict[str, Any]) -> str:
    """Return the canonical digest used by immutable v0.2 source manifests."""

    return _sha256(source_manifest)


def nfl_pregame_feature_sha256(
    *,
    event_id: str,
    cutoff_role: str,
    as_of: datetime,
    features: dict[str, Any],
    missingness: dict[str, Any],
    source_manifest_sha256: str,
) -> str:
    """Recompute the canonical digest for an immutable v0.2 feature snapshot."""

    return _sha256(
        {
            "feature_version": NFL_PREGAME_FEATURE_VERSION,
            "event_id": event_id,
            "cutoff_role": cutoff_role,
            "as_of": as_of,
            "features": features,
            "missingness": missingness,
            "source_manifest_sha256": source_manifest_sha256,
        }
    )


def _feature_cutoff(
    cutoff_role: SnapshotRole, *, kickoff: datetime, as_of: datetime | None
) -> datetime:
    if cutoff_role in _FIXED_ROLES:
        expected = requested_nfl_snapshot_at(
            cutoff_role,
            event_start=kickoff,
            captured_at=kickoff - timedelta(days=30),
        )
        if as_of is not None and _aware(as_of, "as_of") != expected:
            raise NFLPregameFeatureError("fixed-role as_of must equal its exact kickoff cutoff")
        return expected
    if as_of is None:
        raise NFLPregameFeatureError("open and close feature snapshots require an explicit as_of")
    cutoff = _aware(as_of, "as_of")
    if cutoff >= kickoff:
        raise NFLPregameFeatureError("feature cutoff must precede kickoff")
    return cutoff


def _baseline_features(values: dict[str, Any]) -> dict[str, float]:
    missing = sorted(set(NFL_GAME_FEATURE_COLUMNS) - values.keys())
    if missing:
        raise NFLPregameFeatureError("baseline features missing columns: " + ", ".join(missing))
    if values.get("contains_postgame_corrections") is True:
        raise NFLPregameFeatureError("postgame-corrected baseline inputs are prohibited")
    result: dict[str, float] = {}
    for column in NFL_GAME_FEATURE_COLUMNS:
        value = values[column]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise NFLPregameFeatureError(f"baseline feature {column} must be numeric")
        number = float(value)
        if not math.isfinite(number):
            raise NFLPregameFeatureError(f"baseline feature {column} must be finite")
        result[column] = number
    return result


def _add_context_features(
    features: dict[str, float],
    missingness: dict[str, bool],
    records: list[dict[str, Any]],
    *,
    home_key: str,
    away_key: str,
) -> None:
    for side, team_key in (("home", home_key), ("away", away_key)):
        team_records = [record for record in records if record.get("team_key") == team_key]
        qb_records = [record for record in team_records if record["context_family"] == "qb_status"]
        qb = max(
            qb_records,
            key=lambda record: _probability((record.get("facts") or {}).get("starter_probability")),
            default=None,
        )
        features[f"{side}_qb_starter_probability"] = (
            _probability(qb["facts"].get("starter_probability")) if qb else 0.5
        )
        missingness[f"{side}_qb_status"] = qb is None

        practice = [
            record.get("facts") or {}
            for record in team_records
            if record["context_family"] == "practice"
        ]
        injuries = [
            record.get("facts") or {}
            for record in team_records
            if record["context_family"] == "injury"
        ]
        inactives = [
            record.get("facts") or {}
            for record in team_records
            if record["context_family"] == "inactive"
        ]
        roster = [
            record.get("facts") or {}
            for record in team_records
            if record["context_family"] == "roster"
        ]
        depth = [record for record in team_records if record["context_family"] == "depth_chart"]

        features[f"{side}_practice_dnp_count"] = float(
            sum(
                str(facts.get("participation", "")).lower() in {"dnp", "did_not_participate"}
                for facts in practice
            )
        )
        features[f"{side}_practice_limited_count"] = float(
            sum(str(facts.get("participation", "")).lower() == "limited" for facts in practice)
        )
        features[f"{side}_injury_out_count"] = float(
            sum(str(facts.get("game_status", "")).lower() == "out" for facts in injuries)
        )
        features[f"{side}_injury_questionable_count"] = float(
            sum(str(facts.get("game_status", "")).lower() == "questionable" for facts in injuries)
        )
        features[f"{side}_inactive_count"] = float(
            sum(facts.get("is_active") is False for facts in inactives)
        )
        features[f"{side}_active_roster_count"] = float(
            sum(str(facts.get("roster_status", "")).lower() == "active" for facts in roster)
        )
        missingness[f"{side}_practice"] = not practice
        missingness[f"{side}_injury"] = not injuries
        missingness[f"{side}_inactive"] = not inactives
        missingness[f"{side}_roster"] = not roster
        missingness[f"{side}_depth_chart"] = not depth

        starter_probabilities = [
            _probability((record.get("facts") or {}).get("starter_probability")) for record in depth
        ]
        features[f"{side}_expected_starter_count"] = float(sum(starter_probabilities))
        ol_records = [
            record
            for record in depth
            if str((record.get("facts") or {}).get("position", "")).upper() in _OL_POSITIONS
        ]
        features[f"{side}_ol_expected_starters"] = float(
            sum(
                _probability((record.get("facts") or {}).get("starter_probability"))
                for record in ol_records
            )
        )
        returning = [
            bool((record.get("facts") or {}).get("returning_starter"))
            for record in ol_records
            if "returning_starter" in (record.get("facts") or {})
        ]
        features[f"{side}_ol_continuity"] = (
            float(sum(returning) / len(returning)) if returning else 0.0
        )
        missingness[f"{side}_offensive_line"] = not ol_records
        missingness[f"{side}_ol_continuity"] = not returning

        coaching = [record for record in team_records if record["context_family"] == "coaching"]
        coach = max(coaching, key=_knowledge_time, default=None)
        coach_facts = coach.get("facts") or {} if coach else {}
        features[f"{side}_coach_prior_neutral_pass_rate"] = _optional_float(
            coach_facts.get("prior_neutral_pass_rate"), default=0.58
        )
        features[f"{side}_coach_prior_early_down_pass_rate"] = _optional_float(
            coach_facts.get("prior_early_down_pass_rate"), default=0.55
        )
        missingness[f"{side}_coaching"] = coach is None
        missingness[f"{side}_coaching_tendencies"] = not coach or not {
            "prior_neutral_pass_rate",
            "prior_early_down_pass_rate",
        }.issubset(coach_facts)

    venue_records = [record for record in records if record["context_family"] == "venue"]
    venue = max(venue_records, key=_knowledge_time, default=None)
    venue_facts = venue.get("facts") or {} if venue else {}
    roof = str(venue_facts.get("roof", "")).lower()
    surface = str(venue_facts.get("surface", "")).lower()
    features["roof_outdoors"] = float(roof in {"outdoors", "open"})
    features["surface_grass"] = float("grass" in surface)
    missingness["venue"] = venue is None

    weather_records = [record for record in records if record["context_family"] == "weather"]
    weather = max(weather_records, key=_knowledge_time, default=None)
    weather_facts = weather.get("facts") or {} if weather else {}
    features["weather_temperature_f"] = _optional_float(
        weather_facts.get("temperature_f"), default=65.0
    )
    features["weather_wind_mph"] = _optional_float(weather_facts.get("wind_mph"), default=0.0)
    features["weather_precipitation_probability"] = _optional_float(
        weather_facts.get("precipitation_probability"), default=0.0
    )
    features["weather_high_wind"] = float(features["weather_wind_mph"] >= 15.0)
    missingness["weather"] = weather is None


def _market_features(
    quotes: Iterable[dict[str, Any]],
    *,
    event_id: str,
    kickoff: datetime,
    home_key: str,
    away_key: str,
    cutoff_role: SnapshotRole,
    cutoff: datetime,
) -> tuple[dict[str, float], dict[str, bool], list[dict[str, Any]], dict[str, int]]:
    eligible: list[dict[str, Any]] = []
    excluded: dict[str, int] = {}
    for quote in quotes:
        if str(quote.get("canonical_event_id")) != event_id:
            continue
        reason = _quote_exclusion(
            quote,
            kickoff=kickoff,
            cutoff_role=cutoff_role,
            cutoff=cutoff,
        )
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        else:
            eligible.append(quote)

    pairs: dict[str, list[dict[str, Any]]] = {"moneyline": [], "spread": [], "total": []}
    selected: list[dict[str, Any]] = []
    for bookmaker in sorted({str(quote["bookmaker"]) for quote in eligible}):
        for market in pairs:
            candidates = [
                quote
                for quote in eligible
                if quote.get("bookmaker") == bookmaker
                and quote.get("market_key") == market
                and quote.get("period_key", "full_game") == "full_game"
            ]
            if not candidates:
                continue
            capture = max(
                _aware(quote["provider_snapshot_at"], "provider_snapshot_at")
                for quote in candidates
            )
            captured = [
                quote
                for quote in candidates
                if _aware(quote["provider_snapshot_at"], "provider_snapshot_at") == capture
            ]
            pair = _complete_market_pair(
                captured,
                market=market,
                home_key=home_key,
                away_key=away_key,
            )
            if pair is None:
                excluded["incomplete_market_pair"] = excluded.get(
                    "incomplete_market_pair", 0
                ) + len(captured)
                continue
            pairs[market].append(pair[0])
            selected.extend(pair[1])

    features: dict[str, float] = {}
    missing: dict[str, bool] = {}
    definitions = {
        "moneyline": ("market_home_win_probability", None),
        "spread": ("market_home_cover_probability", "market_home_spread"),
        "total": ("market_over_probability", "market_total"),
    }
    for market, (probability_key, line_key) in definitions.items():
        observations = pairs[market]
        missing[f"market_{market}"] = not observations
        features[probability_key] = (
            float(median(item["probability"] for item in observations)) if observations else 0.5
        )
        features[f"market_{market}_book_count"] = float(len(observations))
        if line_key is not None:
            features[line_key] = (
                float(median(item["line"] for item in observations)) if observations else 0.0
            )
    return features, missing, _deduplicate_records(selected), dict(sorted(excluded.items()))


def _quote_exclusion(
    quote: dict[str, Any],
    *,
    kickoff: datetime,
    cutoff_role: SnapshotRole,
    cutoff: datetime,
) -> str | None:
    if quote.get("provider") != ODDS_PROVIDER:
        return "unapproved_market_provider"
    if quote.get("sport_key") != "nfl" or quote.get("snapshot_role") != cutoff_role.value:
        return "wrong_role_or_sport"
    if quote.get("market_key") not in {"moneyline", "spread", "total"}:
        return "non_game_market"
    for field in (
        "observed_at",
        "provider_snapshot_at",
        "provider_bookmaker_updated_at",
        "provider_market_updated_at",
    ):
        value = _optional_aware(quote.get(field), f"quote.{field}")
        if value and value > cutoff:
            return f"{field}_after_cutoff"
    requested = _aware(quote["requested_snapshot_at"], "quote.requested_snapshot_at")
    if requested != cutoff:
        return "wrong_requested_cutoff"
    provider_start = _aware(quote["provider_event_start"], "quote.provider_event_start")
    if abs((provider_start - kickoff).total_seconds()) > 5400:
        return "event_start_mismatch"
    return None


def _complete_market_pair(
    quotes: list[dict[str, Any]], *, market: str, home_key: str, away_key: str
) -> tuple[dict[str, float], list[dict[str, Any]]] | None:
    if market in {"moneyline", "spread"}:
        home = _latest_selection(quotes, "home", participant_key=home_key)
        away = _latest_selection(quotes, "away", participant_key=away_key)
        if home is None or away is None:
            return None
        if market == "spread":
            if home.get("line") is None or away.get("line") is None:
                return None
            if not math.isclose(float(home["line"]), -float(away["line"]), abs_tol=1e-9):
                return None
            line = float(home["line"])
        else:
            line = 0.0
        probability, _ = no_vig_probabilities(
            (int(home["american_odds"]), int(away["american_odds"]))
        )
        return {"probability": probability, "line": line}, [home, away]
    over = _latest_selection(quotes, "over")
    under = _latest_selection(quotes, "under")
    if over is None or under is None or over.get("line") is None or under.get("line") is None:
        return None
    if not math.isclose(float(over["line"]), float(under["line"]), abs_tol=1e-9):
        return None
    probability, _ = no_vig_probabilities((int(over["american_odds"]), int(under["american_odds"])))
    return {"probability": probability, "line": float(over["line"])}, [over, under]


def _latest_selection(
    records: list[dict[str, Any]], selection: str, *, participant_key: str | None = None
) -> dict[str, Any] | None:
    candidates = [record for record in records if record.get("selection_key") == selection]
    if participant_key is not None:
        candidates = [
            record for record in candidates if record.get("participant_key") == participant_key
        ]
    return max(
        candidates,
        key=lambda record: (
            _quote_knowledge_time(record),
            str(record.get("raw_outcome_sha256") or ""),
        ),
        default=None,
    )


def _travel_features(
    schedule_records: Iterable[dict[str, Any]],
    *,
    selected_context: list[dict[str, Any]],
    home_key: str,
    away_key: str,
    kickoff: datetime,
    cutoff: datetime,
) -> tuple[dict[str, float], dict[str, bool], list[dict[str, Any]], dict[str, int]]:
    venue_records = [
        record for record in selected_context if record.get("context_family") == "venue"
    ]
    venue = max(venue_records, key=_knowledge_time, default=None)
    venue_facts = venue.get("facts") or {} if venue else {}
    current_location = _location(venue_facts)
    features: dict[str, float] = {}
    missing: dict[str, bool] = {}
    selected: list[dict[str, Any]] = []
    excluded: dict[str, int] = {}
    schedule_rows = list(schedule_records)
    for side, team_key in (("home", home_key), ("away", away_key)):
        candidates: list[dict[str, Any]] = []
        for record in schedule_rows:
            if record.get("team_key") != team_key:
                continue
            scheduled_start = _aware(record["scheduled_start"], "schedule.scheduled_start")
            known_at = _aware(record["known_at"], "schedule.known_at")
            if known_at > cutoff:
                excluded["known_after_cutoff"] = excluded.get("known_after_cutoff", 0) + 1
                continue
            if scheduled_start >= kickoff:
                excluded["not_prior_event"] = excluded.get("not_prior_event", 0) + 1
                continue
            candidates.append(record)
        prior = max(
            candidates,
            key=lambda record: _aware(record["scheduled_start"], "schedule.scheduled_start"),
            default=None,
        )
        if prior is None:
            features[f"{side}_rest_days"] = 7.0
            features[f"{side}_travel_miles"] = 0.0
            features[f"{side}_timezone_displacement_hours"] = 0.0
            features[f"{side}_short_week"] = 0.0
            missing[f"{side}_prior_schedule"] = True
            missing[f"{side}_travel"] = True
            continue
        selected.append(prior)
        prior_start = _aware(prior["scheduled_start"], "schedule.scheduled_start")
        rest_days = (kickoff - prior_start).total_seconds() / 86400
        features[f"{side}_rest_days"] = float(rest_days)
        features[f"{side}_short_week"] = float(rest_days < 6.0)
        missing[f"{side}_prior_schedule"] = False
        prior_location = _location(prior)
        if current_location is None or prior_location is None:
            features[f"{side}_travel_miles"] = 0.0
            features[f"{side}_timezone_displacement_hours"] = 0.0
            missing[f"{side}_travel"] = True
        else:
            features[f"{side}_travel_miles"] = _haversine_miles(
                prior_location[0], prior_location[1], current_location[0], current_location[1]
            )
            features[f"{side}_timezone_displacement_hours"] = _timezone_displacement(
                str(prior.get("venue_timezone")),
                str(venue_facts.get("timezone")),
                kickoff,
            )
            missing[f"{side}_travel"] = False
    features["rest_diff"] = features["home_rest_days"] - features["away_rest_days"]
    return features, missing, selected, excluded


def _knowledge_time(record: dict[str, Any]) -> datetime:
    values = [
        _aware(record[field], f"context.{field}")
        for field in ("published_at", "observed_at", "fetched_at")
    ]
    provider_updated = _optional_aware(record.get("provider_updated_at"), "provider_updated_at")
    if provider_updated:
        values.append(provider_updated)
    facts = record.get("facts") or {}
    for field in ("forecast_issued_at", "prior_sample_end_at"):
        value = _optional_aware(facts.get(field), f"facts.{field}")
        if value:
            values.append(value)
    return max(values)


def _quote_knowledge_time(record: dict[str, Any]) -> datetime:
    values = [
        _aware(record[field], f"quote.{field}")
        for field in ("observed_at", "provider_snapshot_at", "requested_snapshot_at")
    ]
    for field in ("provider_bookmaker_updated_at", "provider_market_updated_at"):
        value = _optional_aware(record.get(field), f"quote.{field}")
        if value:
            values.append(value)
    return max(values)


def _context_manifest_item(record: dict[str, Any]) -> str:
    return ":".join(
        (
            str(record.get("source_key")),
            str(record.get("context_family")),
            str(record.get("provider_record_id")),
            str(record.get("raw_record_sha256")),
        )
    )


def _market_manifest_item(record: dict[str, Any]) -> str:
    return ":".join(
        (
            str(record.get("provider")),
            str(record.get("bookmaker")),
            str(record.get("market_key")),
            str(record.get("selection_key")),
            str(record.get("raw_outcome_sha256")),
        )
    )


def _schedule_manifest_item(record: dict[str, Any]) -> str:
    return ":".join(
        (
            str(record.get("source_event_id")),
            str(record.get("team_key")),
            str(record.get("known_at")),
            str(record.get("source_sha256")),
        )
    )


def _deduplicate_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for record in records:
        unique[_market_manifest_item(record)] = record
    return list(unique.values())


def _location(values: dict[str, Any]) -> tuple[float, float] | None:
    latitude = values.get("latitude", values.get("venue_latitude"))
    longitude = values.get("longitude", values.get("venue_longitude"))
    if latitude is None or longitude is None:
        return None
    lat = _optional_float(latitude, default=math.nan)
    lon = _optional_float(longitude, default=math.nan)
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not -90 <= lat <= 90
        or not -180 <= lon <= 180
    ):
        return None
    return lat, lon


def _haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_miles = 3958.7613
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    value = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return float(radius_miles * 2 * math.atan2(math.sqrt(value), math.sqrt(1 - value)))


def _timezone_displacement(previous: str, current: str, at: datetime) -> float:
    try:
        previous_offset = at.astimezone(ZoneInfo(previous)).utcoffset()
        current_offset = at.astimezone(ZoneInfo(current)).utcoffset()
    except ZoneInfoNotFoundError as exc:
        raise NFLPregameFeatureError("schedule venue timezone is invalid") from exc
    if previous_offset is None or current_offset is None:
        raise NFLPregameFeatureError("schedule venue timezone has no UTC offset")
    return abs((current_offset - previous_offset).total_seconds() / 3600)


def _probability(value: object) -> float:
    number = _optional_float(value, default=0.0)
    return min(1.0, max(0.0, number))


def _optional_float(value: object, *, default: float) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _max_optional(values: Iterable[datetime | None]) -> datetime | None:
    present = [value for value in values if value is not None]
    return max(present) if present else None


def _sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=_json_default).encode()
    ).hexdigest()


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"cannot serialize {type(value).__name__}")


def _optional_aware(value: object, label: str) -> datetime | None:
    return None if value in (None, "") else _aware(value, label)


def _aware(value: object, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise NFLPregameFeatureError(f"{label} must be an RFC 3339 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise NFLPregameFeatureError(f"{label} must include a timezone")
    return parsed
