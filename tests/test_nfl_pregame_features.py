from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from statistics import median

import pytest

from nfl_betting_bot.features import NFL_GAME_FEATURE_COLUMNS
from nfl_betting_bot.pregame_features import (
    NFL_PREGAME_FEATURE_VERSION,
    NFLPregameFeatureError,
    build_nfl_pregame_feature_snapshot,
)
from sports_betting_core.domain import SnapshotRole
from sports_betting_core.pricing import no_vig_probabilities


EVENT_ID = "11111111-1111-1111-1111-111111111111"
KICKOFF = datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc)
T24 = KICKOFF - timedelta(hours=24)
HOME = "nfl:team:LA"
AWAY = "nfl:team:SEA"


def _event() -> dict:
    return {
        "id": EVENT_ID,
        "scheduled_start": KICKOFF,
        "home_participant_key": HOME,
        "away_participant_key": AWAY,
        "venue_key": "LAX01",
        "neutral_site": False,
        "source_updated_at": KICKOFF - timedelta(days=30),
    }


def _baseline() -> dict[str, float]:
    return {column: float(index) / 100 for index, column in enumerate(NFL_GAME_FEATURE_COLUMNS)}


def _context(
    family: str,
    *,
    team_key: str = HOME,
    player: str | None = None,
    venue: str | None = None,
    facts: dict | None = None,
    known_at: datetime | None = None,
    source: str | None = None,
    record_id: str | None = None,
    row_id: int = 1,
) -> dict:
    observed = known_at or T24 - timedelta(hours=2)
    source_by_family = {
        "qb_status": "nfl_official_reports",
        "roster": "nflverse",
        "practice": "nfl_official_reports",
        "injury": "nfl_official_reports",
        "inactive": "nfl_official_reports",
        "depth_chart": "nfl_team_publications",
        "weather": "nws_noaa",
        "coaching": "nfl_context_manual",
        "venue": "nfl_context_manual",
    }
    return {
        "id": row_id,
        "source_key": source or source_by_family[family],
        "context_family": family,
        "provider_record_id": record_id or f"{family}-{team_key}-{player or venue or row_id}",
        "canonical_event_id": EVENT_ID,
        "team_key": team_key,
        "participant_key": player,
        "venue_key": venue,
        "published_at": observed - timedelta(minutes=2),
        "observed_at": observed - timedelta(minutes=1),
        "fetched_at": observed,
        "provider_updated_at": observed - timedelta(minutes=2),
        "valid_from": KICKOFF - timedelta(days=10),
        "valid_to": KICKOFF + timedelta(hours=5),
        "raw_record_sha256": f"{row_id:064x}"[-64:],
        "facts": facts or {},
    }


def _context_records() -> list[dict]:
    records = [
        _context(
            "qb_status",
            player="nfl:player:home-qb",
            facts={"status": "expected_starter", "starter_probability": 0.9},
            row_id=1,
        ),
        _context(
            "qb_status",
            team_key=AWAY,
            player="nfl:player:away-qb",
            facts={"status": "questionable", "starter_probability": 0.6},
            row_id=2,
        ),
        _context(
            "practice",
            player="nfl:player:home-wr",
            facts={"participation": "limited", "body_area": "hamstring"},
            row_id=3,
        ),
        _context(
            "injury",
            player="nfl:player:home-wr",
            facts={"game_status": "questionable", "body_area": "hamstring"},
            row_id=4,
        ),
        _context(
            "inactive",
            player="nfl:player:home-wr",
            facts={"is_active": False},
            known_at=KICKOFF - timedelta(minutes=89),
            row_id=5,
        ),
        _context(
            "roster",
            player="nfl:player:home-qb",
            facts={"roster_status": "active", "position": "QB"},
            row_id=6,
        ),
        _context(
            "roster",
            team_key=AWAY,
            player="nfl:player:away-qb",
            facts={"roster_status": "active", "position": "QB"},
            row_id=7,
        ),
        _context(
            "depth_chart",
            player="nfl:player:home-qb",
            facts={"position": "QB", "depth_rank": 1, "starter_probability": 0.9},
            row_id=8,
        ),
        _context(
            "depth_chart",
            player="nfl:player:home-ol-1",
            facts={
                "position": "OT",
                "depth_rank": 1,
                "starter_probability": 0.8,
                "returning_starter": True,
            },
            row_id=9,
        ),
        _context(
            "depth_chart",
            team_key=AWAY,
            player="nfl:player:away-ol-1",
            facts={
                "position": "C",
                "depth_rank": 1,
                "starter_probability": 0.7,
                "returning_starter": False,
            },
            row_id=10,
        ),
        _context(
            "coaching",
            facts={
                "role": "head_coach",
                "coach_name": "Fixture Coach",
                "prior_sample_end_at": "2026-01-01T00:00:00Z",
                "prior_neutral_pass_rate": 0.61,
                "prior_early_down_pass_rate": 0.57,
            },
            row_id=11,
        ),
        _context(
            "venue",
            venue="LAX01",
            facts={
                "timezone": "America/Los_Angeles",
                "latitude": 33.9535,
                "longitude": -118.3392,
                "roof": "indoor",
                "surface": "artificial",
            },
            row_id=12,
        ),
        _context(
            "weather",
            venue="LAX01",
            facts={
                "forecast_issued_at": "2026-09-08T20:00:00Z",
                "forecast_valid_at": KICKOFF.isoformat(),
                "temperature_f": 74.0,
                "wind_mph": 18.0,
                "precipitation_probability": 0.1,
                "observation_type": "forecast",
            },
            row_id=13,
        ),
    ]
    future_depth = copy.deepcopy(records[7])
    future_depth.update(
        {
            "id": 14,
            "provider_record_id": "future-depth-change",
            "published_at": KICKOFF - timedelta(minutes=30),
            "observed_at": KICKOFF - timedelta(minutes=29),
            "fetched_at": KICKOFF - timedelta(minutes=28),
            "provider_updated_at": KICKOFF - timedelta(minutes=30),
            "raw_record_sha256": "e" * 64,
            "facts": {"position": "QB", "depth_rank": 2, "starter_probability": 0.1},
        }
    )
    realized_weather = copy.deepcopy(records[-1])
    realized_weather.update(
        {
            "id": 15,
            "provider_record_id": "realized-weather",
            "raw_record_sha256": "f" * 64,
            "facts": {
                **realized_weather["facts"],
                "wind_mph": 2.0,
                "observation_type": "realized",
            },
        }
    )
    return [*records, future_depth, realized_weather]


def _quote(
    bookmaker: str,
    market: str,
    selection: str,
    odds: int,
    *,
    line: float | None = None,
    participant_key: str | None = None,
    role: SnapshotRole = SnapshotRole.T24,
    captured_at: datetime = T24,
    row_id: int = 1,
) -> dict:
    return {
        "id": row_id,
        "sport_key": "nfl",
        "canonical_event_id": EVENT_ID,
        "provider": "the_odds_api",
        "bookmaker": bookmaker,
        "market_key": market,
        "period_key": "full_game",
        "participant_key": participant_key,
        "selection_key": selection,
        "line": line,
        "american_odds": odds,
        "snapshot_role": role.value,
        "observed_at": captured_at - timedelta(minutes=1),
        "provider_snapshot_at": captured_at,
        "requested_snapshot_at": T24 if role == SnapshotRole.T24 else captured_at,
        "provider_bookmaker_updated_at": captured_at - timedelta(minutes=1),
        "provider_market_updated_at": captured_at - timedelta(minutes=1),
        "provider_event_start": KICKOFF,
        "raw_outcome_sha256": f"{1000 + row_id:064x}"[-64:],
    }


def _market_quotes() -> list[dict]:
    rows: list[dict] = []
    row_id = 1
    for book, prices, spread, total in (
        ("book-a", (-120, 105), -2.5, 46.5),
        ("book-b", (-115, 100), -3.0, 47.0),
    ):
        additions = [
            _quote(book, "moneyline", "home", prices[0], participant_key=HOME, row_id=row_id),
            _quote(book, "moneyline", "away", prices[1], participant_key=AWAY, row_id=row_id + 1),
            _quote(
                book, "spread", "home", -110, line=spread, participant_key=HOME, row_id=row_id + 2
            ),
            _quote(
                book, "spread", "away", -110, line=-spread, participant_key=AWAY, row_id=row_id + 3
            ),
            _quote(book, "total", "over", -105, line=total, row_id=row_id + 4),
            _quote(book, "total", "under", -115, line=total, row_id=row_id + 5),
        ]
        rows.extend(additions)
        row_id += len(additions)
    return rows


def _prior_schedule() -> list[dict]:
    return [
        {
            "source_event_id": "prior-home",
            "team_key": HOME,
            "scheduled_start": KICKOFF - timedelta(days=7),
            "known_at": KICKOFF - timedelta(days=60),
            "venue_latitude": 33.9535,
            "venue_longitude": -118.3392,
            "venue_timezone": "America/Los_Angeles",
            "source_sha256": "1" * 64,
        },
        {
            "source_event_id": "prior-away",
            "team_key": AWAY,
            "scheduled_start": KICKOFF - timedelta(days=4),
            "known_at": KICKOFF - timedelta(days=60),
            "venue_latitude": 40.8135,
            "venue_longitude": -74.0745,
            "venue_timezone": "America/New_York",
            "source_sha256": "2" * 64,
        },
    ]


def _build(**overrides):
    kwargs = {
        "event": _event(),
        "cutoff_role": SnapshotRole.T24,
        "baseline_features": _baseline(),
        "baseline_source_cutoff": T24 - timedelta(days=1),
        "context_records": _context_records(),
        "market_quotes": _market_quotes(),
        "prior_schedule_records": _prior_schedule(),
    }
    kwargs.update(overrides)
    return build_nfl_pregame_feature_snapshot(**kwargs)


def test_t24_snapshot_uses_only_exact_cutoff_context_markets_and_schedule() -> None:
    snapshot = _build()

    assert snapshot.cutoff_role == "t24"
    assert snapshot.as_of == T24
    assert snapshot.features["home_qb_starter_probability"] == 0.9
    assert snapshot.features["home_inactive_count"] == 0.0
    assert snapshot.missingness["home_inactive"] is True
    assert snapshot.features["home_expected_starter_count"] == pytest.approx(1.7)
    assert snapshot.features["home_ol_expected_starters"] == 0.8
    assert snapshot.features["home_ol_continuity"] == 1.0
    assert snapshot.features["weather_wind_mph"] == 18.0
    assert snapshot.features["weather_high_wind"] == 1.0
    assert snapshot.context_excluded_counts["realized_weather"] == 1
    assert (
        sum(
            count
            for reason, count in snapshot.context_excluded_counts.items()
            if reason.endswith("_after_cutoff")
        )
        >= 2
    )
    assert snapshot.features["market_home_spread"] == -2.75
    assert snapshot.features["market_total"] == 46.75
    expected_book_a, _ = no_vig_probabilities((-120, 105))
    expected_book_b, _ = no_vig_probabilities((-115, 100))
    assert snapshot.features["market_home_win_probability"] == pytest.approx(
        median((expected_book_a, expected_book_b))
    )
    assert snapshot.features["home_rest_days"] == 7.0
    assert snapshot.features["away_rest_days"] == 4.0
    assert snapshot.features["rest_diff"] == 3.0
    assert snapshot.features["away_short_week"] == 1.0
    assert snapshot.features["away_timezone_displacement_hours"] == 3.0
    assert snapshot.features["away_travel_miles"] > 2000
    assert snapshot.source_manifest["nflverse_schedule_lines_used_as_prices"] is False
    assert snapshot.as_record()["operating_mode"] == "zero_stake_shadow"
    assert len(snapshot.feature_sha256) == 64
    assert len(snapshot.source_manifest_sha256) == 64


def test_late_inactive_appears_at_t5_but_not_t90_or_t24() -> None:
    t90 = _build(
        cutoff_role=SnapshotRole.T90,
        market_quotes=[],
        baseline_source_cutoff=KICKOFF - timedelta(days=2),
    )
    t5 = _build(
        cutoff_role=SnapshotRole.T5,
        market_quotes=[],
        baseline_source_cutoff=KICKOFF - timedelta(days=2),
    )

    assert t90.features["home_inactive_count"] == 0.0
    assert t90.missingness["home_inactive"] is True
    assert t5.features["home_inactive_count"] == 1.0
    assert t5.missingness["home_inactive"] is False


def test_final_participation_published_after_cutoff_is_excluded() -> None:
    final_practice = copy.deepcopy(_context_records()[2])
    final_practice.update(
        {
            "id": 103,
            "provider_record_id": "final-practice-after-t24",
            "published_at": T24 + timedelta(minutes=1),
            "observed_at": T24 + timedelta(minutes=2),
            "fetched_at": T24 + timedelta(minutes=3),
            "provider_updated_at": T24 + timedelta(minutes=1),
            "raw_record_sha256": "7" * 64,
            "facts": {"participation": "full", "body_area": "hamstring"},
        }
    )

    snapshot = _build(context_records=[*_context_records(), final_practice])

    assert snapshot.features["home_practice_limited_count"] == 1.0
    assert snapshot.context_excluded_counts["published_at_after_cutoff"] >= 1


def test_future_and_wrong_role_market_quotes_cannot_change_t24_features() -> None:
    original = _build()
    future = _quote(
        "book-a",
        "moneyline",
        "home",
        -400,
        participant_key=HOME,
        captured_at=T24 + timedelta(minutes=1),
        row_id=90,
    )
    close = _quote(
        "book-c",
        "moneyline",
        "home",
        -900,
        participant_key=HOME,
        role=SnapshotRole.CLOSE,
        captured_at=KICKOFF - timedelta(minutes=1),
        row_id=91,
    )
    adversarial = _build(market_quotes=[*_market_quotes(), future, close])

    assert (
        adversarial.features["market_home_win_probability"]
        == original.features["market_home_win_probability"]
    )
    assert adversarial.market_excluded_counts["provider_snapshot_at_after_cutoff"] == 1
    assert adversarial.market_excluded_counts["wrong_role_or_sport"] == 1


def test_mismatched_away_identity_and_unapproved_provider_cannot_form_market_pair() -> None:
    quotes = _market_quotes()
    wrong_away = {
        **quotes[1],
        "participant_key": "nfl:team:SF",
        "raw_outcome_sha256": "9" * 64,
    }
    unapproved = {
        **quotes[6],
        "provider": "nflverse",
        "raw_outcome_sha256": "8" * 64,
    }
    snapshot = _build(market_quotes=[quotes[0], wrong_away, unapproved, *quotes[8:12]])

    assert snapshot.features["market_moneyline_book_count"] == 0.0
    assert snapshot.missingness["market_moneyline"] is True
    assert snapshot.market_excluded_counts["incomplete_market_pair"] == 2
    assert snapshot.market_excluded_counts["unapproved_market_provider"] == 1


def test_reordering_identical_inputs_reproduces_feature_and_manifest_hashes() -> None:
    first = _build()
    second = _build(
        context_records=list(reversed(_context_records())),
        market_quotes=list(reversed(_market_quotes())),
        prior_schedule_records=list(reversed(_prior_schedule())),
    )

    assert second.features == first.features
    assert second.missingness == first.missingness
    assert second.source_manifest_sha256 == first.source_manifest_sha256
    assert second.feature_sha256 == first.feature_sha256


def test_missing_sources_use_neutral_values_and_explicit_missingness() -> None:
    snapshot = _build(context_records=[], market_quotes=[], prior_schedule_records=[])

    assert snapshot.features["home_qb_starter_probability"] == 0.5
    assert snapshot.features["market_home_win_probability"] == 0.5
    assert snapshot.features["home_rest_days"] == 7.0
    assert snapshot.missingness["home_qb_status"] is True
    assert snapshot.missingness["market_moneyline"] is True
    assert snapshot.missingness["weather"] is True
    assert snapshot.missingness["home_prior_schedule"] is True
    assert snapshot.context_source_cutoff is None
    assert snapshot.market_source_cutoff is None


def test_future_schedule_record_does_not_replace_known_prior_schedule() -> None:
    future_update = {
        **_prior_schedule()[0],
        "source_event_id": "future-reschedule",
        "scheduled_start": KICKOFF - timedelta(days=2),
        "known_at": T24 + timedelta(minutes=1),
        "source_sha256": "a" * 64,
    }

    snapshot = _build(prior_schedule_records=[*_prior_schedule(), future_update])

    assert snapshot.features["home_rest_days"] == 7.0
    assert snapshot.context_excluded_counts["schedule_known_after_cutoff"] == 1


def test_realized_weather_and_postgame_corrected_baseline_are_prohibited() -> None:
    realized_only = [
        record
        for record in _context_records()
        if record["context_family"] != "weather"
        or record["facts"].get("observation_type") == "realized"
    ]
    weather_snapshot = _build(context_records=realized_only)
    corrected = {**_baseline(), "contains_postgame_corrections": True}

    assert weather_snapshot.features["weather_wind_mph"] == 0.0
    assert weather_snapshot.missingness["weather"] is True
    assert weather_snapshot.context_excluded_counts["realized_weather"] == 1
    with pytest.raises(NFLPregameFeatureError, match="postgame-corrected"):
        _build(baseline_features=corrected)


def test_fixed_roles_reject_shifted_cutoffs_and_open_requires_explicit_cutoff() -> None:
    with pytest.raises(NFLPregameFeatureError, match="exact kickoff cutoff"):
        _build(as_of=T24 + timedelta(seconds=1))
    with pytest.raises(NFLPregameFeatureError, match="require an explicit as_of"):
        _build(cutoff_role=SnapshotRole.OPEN)
    open_snapshot = _build(
        cutoff_role=SnapshotRole.OPEN,
        as_of=KICKOFF - timedelta(days=8),
        baseline_source_cutoff=KICKOFF - timedelta(days=9),
        context_records=[],
        market_quotes=[],
        prior_schedule_records=[],
    )
    assert open_snapshot.as_of == KICKOFF - timedelta(days=8)


def test_open_market_quote_must_match_the_explicit_feature_cutoff() -> None:
    cutoff = KICKOFF - timedelta(days=8)
    quotes = [
        _quote(
            "book-a",
            "moneyline",
            "home",
            -110,
            participant_key=HOME,
            role=SnapshotRole.OPEN,
            captured_at=cutoff - timedelta(minutes=1),
            row_id=101,
        ),
        _quote(
            "book-a",
            "moneyline",
            "away",
            -110,
            participant_key=AWAY,
            role=SnapshotRole.OPEN,
            captured_at=cutoff - timedelta(minutes=1),
            row_id=102,
        ),
    ]
    snapshot = _build(
        cutoff_role=SnapshotRole.OPEN,
        as_of=cutoff,
        baseline_source_cutoff=KICKOFF - timedelta(days=9),
        context_records=[],
        market_quotes=quotes,
        prior_schedule_records=[],
    )

    assert snapshot.missingness["market_moneyline"] is True
    assert snapshot.market_excluded_counts["wrong_requested_cutoff"] == 2


def test_future_baseline_or_event_schedule_is_rejected() -> None:
    with pytest.raises(NFLPregameFeatureError, match="baseline source cutoff"):
        _build(baseline_source_cutoff=T24 + timedelta(seconds=1))
    event = _event()
    event["source_updated_at"] = T24 + timedelta(seconds=1)
    with pytest.raises(NFLPregameFeatureError, match="schedule was not known"):
        _build(event=event)


def test_embedded_context_knowledge_timestamp_is_in_source_cutoff() -> None:
    coaching = _context(
        "coaching",
        known_at=T24 - timedelta(hours=2),
        facts={
            "role": "head_coach",
            "coach_name": "Fixture Coach",
            "prior_sample_end_at": (T24 - timedelta(minutes=10)).isoformat(),
        },
        row_id=104,
    )

    snapshot = _build(
        context_records=[coaching],
        market_quotes=[],
        prior_schedule_records=[],
        baseline_source_cutoff=T24 - timedelta(days=1),
    )

    assert snapshot.context_source_cutoff == T24 - timedelta(minutes=10)
    assert snapshot.source_cutoff == T24 - timedelta(minutes=10)


def test_feature_version_remains_separate_from_phase_one_training_contract() -> None:
    assert NFL_PREGAME_FEATURE_VERSION == "nfl-game-pregame-v0.2.0"
    assert NFL_PREGAME_FEATURE_VERSION != "nfl-game-pregame-v0.1.0"
    with pytest.raises(NFLPregameFeatureError, match="baseline feature version"):
        _build(baseline_feature_version="nfl-game-pregame-v999.0.0")
