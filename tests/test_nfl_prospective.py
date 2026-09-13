from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import nfl_betting_bot.cli as nfl_cli
from mlb_betting_bot.odds import OddsAPIResponse
from mlb_betting_bot.odds_quota import OddsQuotaPolicy
from nfl_betting_bot.cli import app
from nfl_betting_bot.prospective import (
    NFLProspectiveCaptureBlocked,
    NFLProspectiveContractError,
    build_nfl_prospective_capture_plan,
    build_nfl_prospective_cohort_manifest,
    build_nfl_prospective_credit_authorization,
    build_nfl_prospective_prediction_record,
    due_nfl_prospective_requests,
    execute_nfl_prospective_capture,
    load_nfl_prospective_cohort_manifest,
    nfl_prospective_credit_authorization_from_record,
    save_nfl_prospective_cohort_manifest,
    summarize_nfl_prospective_operations,
)
from nfl_betting_bot.prospective_props import (
    audit_nfl_prospective_prop_collection,
    save_nfl_prospective_prop_audit,
)


FIXTURES = Path(__file__).parent / "fixtures" / "the_odds_api"
KICKOFF = datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc)
EVENT_ID = "11111111-1111-1111-1111-111111111111"


def _dependencies(*, eligible: bool = False) -> dict[str, dict]:
    return {
        name: {
            "filename": f"{name}.json",
            "sha256": character * 64,
            "eligible": eligible,
            "operating_mode": "zero_stake_shadow",
        }
        for name, character in (
            ("phase4_model_card", "a"),
            ("phase5_opportunity_card", "b"),
            ("phase5_coupled_card", "c"),
        )
    }


def _manifest(
    *,
    cohort_key: str = "nfl-2026-prospective-v1",
    roles: tuple[str, ...] = ("t24",),
    eligible: bool = False,
    featured: bool = True,
    props: tuple[str, ...] = (),
    game_ids: tuple[str, ...] = ("2026_01_SEA_LA",),
) -> dict:
    return build_nfl_prospective_cohort_manifest(
        cohort_key=cohort_key,
        season=2026,
        starts_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        ends_at=datetime(2027, 2, 20, tzinfo=timezone.utc),
        dependencies=_dependencies(eligible=eligible),
        source_commit="d" * 40,
        nflverse_game_ids=game_ids,
        snapshot_roles=roles,
        featured_markets=("h2h", "spreads", "totals") if featured else (),
        player_prop_markets=props,
    )


def _events() -> list[dict]:
    return [
        {
            "id": EVENT_ID,
            "provider": "nflverse",
            "provider_event_id": "2026_01_SEA_LA",
            "canonical_key": "nfl:nflverse:2026_01_SEA_LA",
            "scheduled_start": KICKOFF,
            "home_participant_key": "nfl:team:LA",
            "away_participant_key": "nfl:team:SEA",
        },
        {
            "id": "22222222-2222-2222-2222-222222222222",
            "provider": "nflverse",
            "provider_event_id": "2026_01_NE_BUF",
            "canonical_key": "nfl:nflverse:2026_01_NE_BUF",
            "scheduled_start": KICKOFF,
            "home_participant_key": "nfl:team:BUF",
            "away_participant_key": "nfl:team:NE",
        },
    ]


def test_cohort_manifest_is_hash_bound_create_once_and_never_self_authorizes(
    tmp_path: Path,
) -> None:
    manifest = _manifest()
    output = tmp_path / "cohort.json"

    digest = save_nfl_prospective_cohort_manifest(manifest, output)
    loaded = load_nfl_prospective_cohort_manifest(output)

    assert len(digest) == 64
    assert loaded == manifest
    assert loaded["provider_activation"] == "requires_separate_hard_credit_authorization"
    assert loaded["hard_credit_budget"] is None
    assert loaded["nflverse_game_ids"] == ["2026_01_SEA_LA"]
    assert loaded["prediction_policy"] == "observation_only_unqualified"
    assert loaded["automated_wager_placement"] is False
    assert loaded["stakes_enabled"] is False
    assert loaded["stake_units"] == 0
    with pytest.raises(FileExistsError):
        save_nfl_prospective_cohort_manifest(manifest, output)

    tampered = {**manifest, "stakes_enabled": True}
    output.write_text(json.dumps(tampered))
    with pytest.raises(NFLProspectiveContractError, match="hash mismatch"):
        load_nfl_prospective_cohort_manifest(output)


def test_capture_plan_coalesces_featured_kickoff_cluster_and_is_credit_dry_run() -> None:
    plan = build_nfl_prospective_capture_plan(
        _events(),
        manifest=_manifest(
            game_ids=("2026_01_SEA_LA", "2026_01_NE_BUF"),
        ),
    )

    assert len(plan.requests) == 1
    request = plan.requests[0]
    assert request.snapshot_role == "t24"
    assert request.canonical_event_ids == (
        EVENT_ID,
        "22222222-2222-2222-2222-222222222222",
    )
    assert request.dispatch_at == KICKOFF - timedelta(hours=24, minutes=2)
    assert request.target_at == KICKOFF - timedelta(hours=24)
    assert request.expires_at == request.target_at
    assert request.expected_credits == 3
    assert plan.credit_ceiling == 3
    assert plan.provider_requests_made == 0
    assert plan.paid_credits_used == 0
    assert plan.dry_run is True


def test_exact_game_scope_filters_other_events_and_fails_when_unresolved() -> None:
    plan = build_nfl_prospective_capture_plan(_events(), manifest=_manifest())

    assert plan.requests[0].nflverse_game_ids == ("2026_01_SEA_LA",)
    assert plan.requests[0].canonical_event_ids == (EVENT_ID,)
    with pytest.raises(NFLProspectiveContractError, match="did not resolve"):
        build_nfl_prospective_capture_plan(
            _events(),
            manifest=_manifest(game_ids=("2026_01_DAL_NYG",)),
        )


def test_legacy_v01_manifest_remains_readable(tmp_path: Path) -> None:
    legacy = _manifest()
    legacy.pop("nflverse_game_ids")
    legacy["protocol_version"] = "nfl-prospective-v0.1.0"
    unsigned = {key: value for key, value in legacy.items() if key != "manifest_sha256"}
    legacy["manifest_sha256"] = hashlib.sha256(
        json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(legacy))

    assert load_nfl_prospective_cohort_manifest(path) == legacy


def test_capture_plan_preserves_all_roles_and_blocks_unmapped_props() -> None:
    plan = build_nfl_prospective_capture_plan(
        _events()[:1],
        manifest=_manifest(
            roles=("open", "t72", "t24", "t90", "t30", "t5", "close"),
            props=("player_pass_yds",),
        ),
    )

    assert {request.snapshot_role for request in plan.requests} == {
        "open",
        "t72",
        "t24",
        "t90",
        "t30",
        "t5",
        "close",
    }
    assert all(request.request_kind == "featured" for request in plan.requests)
    assert {row["reason_code"] for row in plan.blockers} == {
        "missing_odds_provider_event_id_for_props"
    }
    close = next(request for request in plan.requests if request.snapshot_role == "close")
    assert close.target_at == KICKOFF - timedelta(minutes=1)
    assert close.expires_at == KICKOFF


def test_capture_plan_uses_unique_provider_event_mapping_for_props() -> None:
    event = {**_events()[0], "odds_provider_event_id": "odds-event-sea-lar"}
    plan = build_nfl_prospective_capture_plan(
        [event],
        manifest=_manifest(props=("player_pass_yds",)),
    )

    assert len(plan.requests) == 2
    prop = next(request for request in plan.requests if request.request_kind == "player_props")
    assert prop.provider_event_id == "odds-event-sea-lar"
    assert prop.endpoint.endswith("/events/odds-event-sea-lar/odds")
    assert prop.expected_credits == 1
    assert plan.credit_ceiling == 4
    assert plan.blockers == ()


def test_prop_only_cohort_avoids_duplicate_featured_market_credits() -> None:
    event = {**_events()[0], "odds_provider_event_id": "odds-event-sea-lar"}
    props = (
        "player_pass_attempts",
        "player_pass_completions",
        "player_pass_yds",
        "player_pass_tds",
        "player_pass_interceptions",
    )
    manifest = _manifest(roles=("close",), featured=False, props=props)

    plan = build_nfl_prospective_capture_plan([event], manifest=manifest)

    assert manifest["featured_markets"] == []
    assert len(plan.requests) == 1
    assert plan.requests[0].request_kind == "player_props"
    assert plan.requests[0].markets == props
    assert plan.credit_ceiling == 5
    assert plan.provider_requests_made == 0
    assert plan.paid_credits_used == 0


def test_empty_prospective_market_scope_fails_closed() -> None:
    with pytest.raises(NFLProspectiveContractError, match="must include"):
        _manifest(featured=False)


def test_due_requests_never_dispatch_after_fixed_cutoff() -> None:
    plan = build_nfl_prospective_capture_plan(_events()[:1], manifest=_manifest())
    request = plan.requests[0]

    assert due_nfl_prospective_requests(plan, as_of=request.dispatch_at) == (request,)
    assert due_nfl_prospective_requests(plan, as_of=request.expires_at) == (request,)
    assert due_nfl_prospective_requests(
        plan,
        as_of=request.expires_at + timedelta(microseconds=1),
    ) == ()
    assert due_nfl_prospective_requests(
        plan,
        as_of=request.dispatch_at,
        completed_request_keys=(request.request_key,),
    ) == ()


def test_credit_authorization_is_separate_hash_bound_and_expires() -> None:
    manifest = _manifest()
    authorization = build_nfl_prospective_credit_authorization(
        manifest,
        hard_credit_budget=3,
        approved_at=datetime(2026, 9, 9, tzinfo=timezone.utc),
        approved_by="repository-owner",
        approval_reference="task-approval",
        valid_until=datetime(2026, 9, 10, tzinfo=timezone.utc),
    )

    assert authorization.cohort_key == manifest["cohort_key"]
    assert authorization.hard_credit_budget == 3
    assert len(authorization.authorization_sha256) == 64
    assert authorization.as_record()["approval_reference"] == "task-approval"
    assert nfl_prospective_credit_authorization_from_record(
        authorization.as_record()
    ) == authorization

    with pytest.raises(NFLProspectiveContractError, match="must expire after"):
        build_nfl_prospective_credit_authorization(
            manifest,
            hard_credit_budget=3,
            approved_at=datetime(2026, 9, 10, tzinfo=timezone.utc),
            approved_by="repository-owner",
            approval_reference="task-approval",
            valid_until=datetime(2026, 9, 9, tzinfo=timezone.utc),
        )


def test_unqualified_cohort_can_only_record_explicit_unavailability() -> None:
    unavailable = build_nfl_prospective_prediction_record(
        _manifest(),
        canonical_event_id=EVENT_ID,
        snapshot_role="t24",
        market_key="moneyline",
        selection_key="home",
        as_of=KICKOFF - timedelta(hours=24),
        availability_status="unavailable",
        missing_reason="phase4_game_environment_unqualified",
    )

    assert unavailable["american_odds"] is None
    assert unavailable["market_quote_id"] is None
    assert unavailable["prediction"]["stake_units"] == 0
    assert unavailable["prediction"]["wager_placement_enabled"] is False
    assert len(unavailable["prediction_sha256"]) == 64

    with pytest.raises(NFLProspectiveContractError, match="dependencies"):
        build_nfl_prospective_prediction_record(
            _manifest(),
            canonical_event_id=EVENT_ID,
            snapshot_role="t24",
            market_key="moneyline",
            selection_key="home",
            bookmaker="fixture-book",
            american_odds=-110,
            model_probability=0.55,
            market_no_vig_probability=0.52,
            feature_snapshot_id=1,
            market_quote_id=2,
            as_of=KICKOFF - timedelta(hours=24),
            feature_as_of=KICKOFF - timedelta(hours=24),
            quote_observed_at=KICKOFF - timedelta(hours=24, minutes=1),
            availability_status="available",
        )


def test_qualified_prediction_preserves_price_and_cutoff_provenance() -> None:
    record = build_nfl_prospective_prediction_record(
        _manifest(eligible=True),
        canonical_event_id=EVENT_ID,
        snapshot_role="t24",
        market_key="spread",
        selection_key="home",
        bookmaker="fixture-book",
        line=-2.5,
        american_odds=-110,
        model_probability=0.55,
        market_no_vig_probability=0.52,
        push_probability=0.01,
        feature_snapshot_id=1,
        market_quote_id=2,
        as_of=KICKOFF - timedelta(hours=24),
        feature_as_of=KICKOFF - timedelta(hours=24),
        quote_observed_at=KICKOFF - timedelta(hours=24, minutes=1),
        availability_status="available",
    )

    assert record["line"] == -2.5
    assert record["american_odds"] == -110
    assert record["model_probability"] == 0.55
    assert record["market_no_vig_probability"] == 0.52
    assert record["prediction"]["stakes_enabled"] is False


class _CaptureStore:
    def __init__(self, *, prospective_allowed: bool = True, quota_allowed: bool = True):
        self.prospective_allowed = prospective_allowed
        self.quota_allowed = quota_allowed
        self.prospective_claims: list[dict] = []
        self.provider_claims: list[dict] = []
        self.capture_results: list[dict] = []
        self.raw_payloads: list[dict] = []
        self.quotes: list[dict] = []
        self.quarantine: list[dict] = []
        self.finished: list[dict] = []
        self.events = _events()[:1]

    def claim_nfl_prospective_credit_reservation(self, **kwargs):
        self.prospective_claims.append(kwargs)
        if not self.prospective_allowed or len(self.prospective_claims) > 1:
            return {"allowed": False, "reason": "request_already_reserved"}
        return {"allowed": True, "reservation_id": "reservation", "expected_credits": 3}

    def insert_nfl_prospective_capture_result(self, record):
        self.capture_results.append(record)
        return 1

    def claim_provider_credit_request(self, **kwargs):
        self.provider_claims.append(kwargs)
        if not self.quota_allowed:
            return {"allowed": False, "reason": "protected_reserve"}
        return {
            "allowed": True,
            "request_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            "expected_credits": 3,
        }

    def finish_provider_credit_request(self, request_id, **kwargs):
        self.finished.append({"request_id": request_id, **kwargs})

    def save_raw_payload(self, provider, endpoint, params, payload):
        self.raw_payloads.append(
            {"provider": provider, "endpoint": endpoint, "params": params, "payload": payload}
        )
        return 1

    def fetch_canonical_sports_events(self, **kwargs):
        return self.events

    def fetch_sports_provider_identity_mappings(self, **kwargs):
        return []

    def upsert_sports_provider_identity_mappings(self, records):
        return len(list(records))

    def insert_sports_market_quotes(self, records):
        incoming = list(records)
        self.quotes.extend(incoming)
        return len(incoming)

    def insert_sports_market_ingest_quarantine(self, records):
        incoming = list(records)
        self.quarantine.extend(incoming)
        return len(incoming)


class _FixtureClient:
    def __init__(self, response: OddsAPIResponse):
        self.response = response
        self.calls = 0

    def fetch_sport_odds_with_usage(self, **_kwargs):
        self.calls += 1
        return self.response


class _ErrorClient:
    def __init__(self):
        self.calls = 0

    def fetch_sport_odds_with_usage(self, **_kwargs):
        self.calls += 1
        raise ValueError("injected parser failure")


def _authorization() -> object:
    return build_nfl_prospective_credit_authorization(
        _manifest(),
        hard_credit_budget=3,
        approved_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        approved_by="fixture-owner",
        approval_reference="fixture-only",
        valid_until=datetime(2026, 9, 30, tzinfo=timezone.utc),
    )


def _response() -> OddsAPIResponse:
    events = json.loads((FIXTURES / "nfl_featured.json").read_text())
    captured = KICKOFF - timedelta(hours=24, minutes=1)
    for event in events:
        for bookmaker in event["bookmakers"]:
            bookmaker["last_update"] = (captured - timedelta(minutes=1)).isoformat()
            for market in bookmaker["markets"]:
                market["last_update"] = (captured - timedelta(minutes=1)).isoformat()
    return OddsAPIResponse(
        events=events,
        usage={"requests_last": 3, "requests_used": 12, "requests_remaining": 488},
        received_at=captured,
    )


def test_capture_executes_injected_fixture_through_both_credit_gates() -> None:
    request = build_nfl_prospective_capture_plan(
        _events()[:1], manifest=_manifest()
    ).requests[0]
    store = _CaptureStore()
    client = _FixtureClient(_response())

    result = execute_nfl_prospective_capture(
        request,
        store=store,
        client=client,
        quota_policy=OddsQuotaPolicy(
            monthly_limit=500,
            daily_limit=12,
            protected_reserve=0,
            consumer_id="nfl-prospective-fixture",
        ),
        authorization=_authorization(),
        as_of=request.dispatch_at,
    )

    assert result.status == "success"
    assert result.actual_credits == 3
    assert result.quotes_inserted == 6
    assert client.calls == 1
    assert len(store.prospective_claims) == 1
    assert len(store.provider_claims) == 1
    assert store.provider_claims[0]["expected_credits"] == 3
    assert store.capture_results[0]["result_sha256"] == result.result_sha256
    assert all(quote["provider_credit_cost"] == 3 for quote in store.quotes)
    assert all(quote["snapshot_role"] == "t24" for quote in store.quotes)

    with pytest.raises(NFLProspectiveCaptureBlocked, match="already_reserved"):
        execute_nfl_prospective_capture(
            request,
            store=store,
            client=client,
            quota_policy=OddsQuotaPolicy(protected_reserve=0),
            authorization=_authorization(),
            as_of=request.dispatch_at,
        )
    assert client.calls == 1


def test_capture_blocks_before_transport_without_authorization_or_shared_quota() -> None:
    request = build_nfl_prospective_capture_plan(
        _events()[:1], manifest=_manifest()
    ).requests[0]
    client = _FixtureClient(_response())
    store = _CaptureStore()
    wrong_authorization = build_nfl_prospective_credit_authorization(
        _manifest(cohort_key="another-cohort"),
        hard_credit_budget=3,
        approved_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        approved_by="fixture-owner",
        approval_reference="fixture-only",
        valid_until=datetime(2026, 9, 30, tzinfo=timezone.utc),
    )

    with pytest.raises(NFLProspectiveCaptureBlocked, match="another cohort"):
        execute_nfl_prospective_capture(
            request,
            store=store,
            client=client,
            quota_policy=OddsQuotaPolicy(protected_reserve=0),
            authorization=wrong_authorization,
            as_of=request.dispatch_at,
        )
    assert client.calls == 0
    assert store.prospective_claims == []

    quota_store = _CaptureStore(quota_allowed=False)
    with pytest.raises(NFLProspectiveCaptureBlocked, match="shared provider quota"):
        execute_nfl_prospective_capture(
            request,
            store=quota_store,
            client=client,
            quota_policy=OddsQuotaPolicy(protected_reserve=0),
            authorization=_authorization(),
            as_of=request.dispatch_at,
        )
    assert client.calls == 0
    assert quota_store.capture_results[0]["status"] == "blocked_shared_quota"
    assert quota_store.capture_results[0]["actual_credits"] == 0


def test_capture_failure_drills_record_conservative_terminal_results() -> None:
    request = build_nfl_prospective_capture_plan(
        _events()[:1], manifest=_manifest()
    ).requests[0]
    client_error_store = _CaptureStore()
    error_client = _ErrorClient()

    with pytest.raises(ValueError, match="injected parser failure"):
        execute_nfl_prospective_capture(
            request,
            store=client_error_store,
            client=error_client,
            quota_policy=OddsQuotaPolicy(protected_reserve=0),
            authorization=_authorization(),
            as_of=request.dispatch_at,
        )
    assert error_client.calls == 1
    assert client_error_store.capture_results[0]["status"] == "client_response_error"
    assert client_error_store.capture_results[0]["actual_credits"] == 3

    invalid_response = OddsAPIResponse(
        events=[{"id": "schema-drift"}],
        usage={"requests_last": 3, "requests_used": 12, "requests_remaining": 488},
        received_at=request.dispatch_at,
    )
    ingest_error_store = _CaptureStore()
    with pytest.raises(ValueError, match="missing required fields"):
        execute_nfl_prospective_capture(
            request,
            store=ingest_error_store,
            client=_FixtureClient(invalid_response),
            quota_policy=OddsQuotaPolicy(protected_reserve=0),
            authorization=_authorization(),
            as_of=request.dispatch_at,
        )
    assert ingest_error_store.capture_results[0]["status"] == "ingest_error"
    assert ingest_error_store.capture_results[0]["actual_credits"] == 3
    assert ingest_error_store.capture_results[0]["provider_credit_event_id"] is not None


def test_operational_summary_reports_missed_and_incomplete_evidence() -> None:
    plan = build_nfl_prospective_capture_plan(_events()[:1], manifest=_manifest())
    request = plan.requests[0]

    summary = summarize_nfl_prospective_operations(
        plan,
        [],
        as_of=request.expires_at + timedelta(seconds=1),
    )

    assert summary["schedule_status"]["missed"] == 1
    assert summary["actual_credits"] == 0
    assert summary["quota_overrun"] is False
    assert summary["calibration_evaluated"] is False
    assert summary["clv_evaluated"] is False
    assert summary["ready_for_phase6_evidence"] is False
    assert summary["stake_units"] == 0


def test_prop_collection_audit_requires_every_market_pair_and_player_identity(
    tmp_path: Path,
) -> None:
    markets = (
        "player_pass_attempts",
        "player_pass_completions",
        "player_pass_yds",
        "player_pass_tds",
        "player_pass_interceptions",
    )
    manifest = _manifest(
        roles=("t24",),
        featured=False,
        props=markets,
    )
    event = {**_events()[0], "odds_provider_event_id": "odds-event-sea-lar"}
    plan = build_nfl_prospective_capture_plan([event], manifest=manifest)
    request = plan.requests[0]
    quotes = []
    for market_index, market in enumerate(markets):
        for player_index, (player_id, player_name) in enumerate(
            (
                ("00-0037834", "Brock Purdy"),
                ("00-0026498", "Matthew Stafford"),
            )
        ):
            for side in ("over", "under"):
                quotes.append(
                    {
                        "request_key": request.request_key,
                        "market_key": market,
                        "bookmaker": "fixturebook",
                        "participant_key": f"nfl:player:{player_id}",
                        "selection_key": side,
                        "line": float(1 + market_index + player_index),
                        "american_odds": -110,
                        "snapshot_role": "t24",
                        "provider_event_id": "odds-event-sea-lar",
                        "provider_participant_id": player_name.replace(" ", "").lower(),
                        "provider_participant_name": player_name,
                        "provider_snapshot_at": request.target_at - timedelta(seconds=5),
                        "requested_snapshot_at": request.target_at,
                        "provider_credit_cost": 5,
                        "raw_outcome_sha256": "a" * 64,
                    }
                )
    results = [
        {
            "request_key": request.request_key,
            "status": "success",
            "actual_credits": 5,
            "quotes_inserted": len(quotes),
        }
    ]

    audit = audit_nfl_prospective_prop_collection(
        manifest,
        plan,
        results,
        quotes,
        as_of=request.target_at,
    )

    assert audit["summary"]["all_scheduled_requests_complete"] is True
    assert audit["summary"]["all_markets_observed"] is True
    assert audit["summary"]["identity_complete"] is True
    assert audit["summary"]["pairing_complete"] is True
    assert audit["summary"]["provider_requests_made"] == 1
    assert audit["summary"]["actual_credits"] == 5
    assert audit["phase6_2_evidence_ready"] is False
    assert audit["stakes_enabled"] is False
    output = tmp_path / "audit.json"
    assert len(save_nfl_prospective_prop_audit(audit, output)) == 64
    with pytest.raises(FileExistsError):
        save_nfl_prospective_prop_audit(audit, output)

    incomplete_quotes = [
        quote for quote in quotes if quote["market_key"] != "player_pass_tds"
    ]
    incomplete = audit_nfl_prospective_prop_collection(
        manifest,
        plan,
        [
            {
                **results[0],
                "quotes_inserted": len(incomplete_quotes),
            }
        ],
        incomplete_quotes,
        as_of=request.target_at,
    )
    assert incomplete["summary"]["incomplete"] == 1
    assert incomplete["summary"]["all_markets_observed"] is False
    assert incomplete["requests"][0]["missing_markets"] == ["player_pass_tds"]

    insufficient_players = audit_nfl_prospective_prop_collection(
        manifest,
        plan,
        results,
        quotes,
        as_of=request.target_at,
        minimum_identified_players_per_market=3,
    )
    assert insufficient_players["summary"]["incomplete"] == 1
    assert insufficient_players["summary"]["player_coverage_complete"] is False
    assert (
        insufficient_players["summary"]["minimum_identified_players_per_market"]
        == 3
    )
    assert all(
        len(players) == 2
        for players in insufficient_players["requests"][0][
            "identified_players_by_market"
        ].values()
    )


def test_prepare_cohort_cli_is_provider_free_and_uses_committed_cards(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)
    monkeypatch.setattr(nfl_cli, "_git_commit", lambda: "e" * 40)
    output = tmp_path / "cohort.json"

    result = CliRunner().invoke(
        app,
        [
            "prepare-prospective-cohort",
            "--cohort-key",
            "nfl-2026-prospective-v1",
            "--season",
            "2026",
            "--starts-at",
            "2026-09-09T00:00:00Z",
            "--ends-at",
            "2027-02-20T00:00:00Z",
            "--output-file",
            str(output),
            "--snapshot-role",
            "t24",
            "--nflverse-game-id",
            "2026_01_SEA_LA",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["manifest"]["dependency_ready"] is False
    assert payload["manifest"]["dependencies"]["phase5_opportunity_card"]["eligible"] is True
    assert payload["manifest"]["hard_credit_budget"] is None
    assert output.exists()


def test_plan_and_registration_clis_use_local_injected_store_only(
    tmp_path: Path, monkeypatch
) -> None:
    manifest = _manifest(props=("player_pass_yds",))
    manifest_file = tmp_path / "cohort.json"
    save_nfl_prospective_cohort_manifest(manifest, manifest_file)

    class Store:
        inserted = 0

        def __init__(self, _database_url: str):
            pass

        def insert_nfl_prospective_cohort(self, incoming):
            assert incoming == manifest
            Store.inserted += 1
            return 1

        def fetch_canonical_sports_events(self, **_kwargs):
            return _events()[:1]

        def fetch_sports_provider_event_mappings(self, **_kwargs):
            return [
                {
                    "canonical_key": "nfl:nflverse:2026_01_SEA_LA",
                    "provider_id": "odds-event-sea-lar",
                    "mapping_status": "matched",
                    "evidence": {"fixture": True},
                }
            ]

        def fetch_nfl_prospective_capture_results(self, **_kwargs):
            return []

    monkeypatch.setattr(
        nfl_cli,
        "load_settings",
        lambda: SimpleNamespace(database_url="postgresql://fixture.invalid/test"),
    )
    monkeypatch.setattr(nfl_cli, "PostgresStore", Store)

    registration = CliRunner().invoke(
        app,
        ["register-prospective-cohort", "--manifest-file", str(manifest_file)],
    )
    assert registration.exit_code == 0, registration.output
    assert json.loads(registration.stdout)["provider_authorized"] is False
    assert Store.inserted == 1

    plan = CliRunner().invoke(
        app,
        [
            "prospective-capture-plan",
            "--manifest-file",
            str(manifest_file),
            "--as-of",
            "2026-09-09T00:18:00Z",
        ],
    )
    assert plan.exit_code == 0, plan.output
    payload = json.loads(plan.stdout)
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0
    assert payload["plan"]["credit_ceiling"] == 4
    assert {row["request_kind"] for row in payload["plan"]["requests"]} == {
        "featured",
        "player_props",
    }

    cycle = CliRunner().invoke(
        app,
        [
            "run-prospective-capture-cycle",
            "--manifest-file",
            str(manifest_file),
            "--as-of",
            "2026-09-09T00:18:00Z",
        ],
    )
    assert cycle.exit_code == 0, cycle.output
    cycle_payload = json.loads(cycle.stdout)
    assert cycle_payload["mode"] == "dry_run"
    assert cycle_payload["due_credit_ceiling"] == 4
    assert cycle_payload["provider_requests_made"] == 0
    assert cycle_payload["paid_credits_used"] == 0


def test_authorization_registration_and_execute_cycle_are_separately_gated(
    tmp_path: Path, monkeypatch
) -> None:
    manifest = _manifest(roles=("t24",))
    manifest_file = tmp_path / "cohort.json"
    save_nfl_prospective_cohort_manifest(manifest, manifest_file)
    authorization_records = []
    capture_results = []

    class Store:
        def __init__(self, _database_url: str):
            pass

        def insert_nfl_prospective_credit_authorization(self, record):
            authorization_records.append(record)
            return 1

        def fetch_nfl_prospective_credit_authorization(self, **_kwargs):
            return authorization_records[0] if authorization_records else None

        def fetch_canonical_sports_events(self, **_kwargs):
            return _events()[:1]

        def fetch_sports_provider_event_mappings(self, **_kwargs):
            return []

        def fetch_nfl_prospective_capture_results(self, **_kwargs):
            return list(capture_results)

    settings = SimpleNamespace(
        database_url="postgresql://fixture.invalid/test",
        the_odds_api_key="fixture-key",
        the_odds_api_monthly_budget=500,
        the_odds_api_daily_budget=12,
        the_odds_api_protected_reserve=12,
        the_odds_api_consumer_id="test-nfl",
    )
    monkeypatch.setattr(nfl_cli, "load_settings", lambda: settings)
    monkeypatch.setattr(nfl_cli, "PostgresStore", Store)

    blocked = CliRunner().invoke(
        app,
        [
            "run-prospective-capture-cycle",
            "--manifest-file",
            str(manifest_file),
            "--as-of",
            "2026-09-09T00:18:00Z",
            "--execute",
        ],
    )
    assert blocked.exit_code == 2
    assert "registered prospective credit authorization" in blocked.output

    registration = CliRunner().invoke(
        app,
        [
            "register-prospective-authorization",
            "--manifest-file",
            str(manifest_file),
            "--hard-credit-budget",
            "3",
            "--approved-at",
            "2026-09-08T00:00:00Z",
            "--approved-by",
            "repository-owner",
            "--approval-reference",
            "task-approval",
            "--valid-until",
            "2026-09-10T00:20:00Z",
        ],
    )
    assert registration.exit_code == 0, registration.output
    registration_payload = json.loads(registration.stdout)
    assert registration_payload["hard_credit_budget"] == 3
    assert registration_payload["provider_requests_made"] == 0

    def fake_execute(request, **_kwargs):
        row = {
            "request_key": request.request_key,
            "status": "success",
            "actual_credits": request.expected_credits,
            "quotes_inserted": 6,
        }
        capture_results.append(row)
        return SimpleNamespace(as_dict=lambda: row)

    monkeypatch.setattr(nfl_cli, "execute_nfl_prospective_capture", fake_execute)
    executed = CliRunner().invoke(
        app,
        [
            "run-prospective-capture-cycle",
            "--manifest-file",
            str(manifest_file),
            "--as-of",
            "2026-09-09T00:18:00Z",
            "--execute",
        ],
    )
    assert executed.exit_code == 0, executed.output
    executed_payload = json.loads(executed.stdout)
    assert executed_payload["status"] == "ok"
    assert executed_payload["provider_requests_made"] == 1
    assert executed_payload["paid_credits_used"] == 3


def test_prospective_scheduler_is_disabled_without_explicit_switch(tmp_path: Path) -> None:
    manifest_file = tmp_path / "cohort.json"
    save_nfl_prospective_cohort_manifest(_manifest(), manifest_file)

    result = CliRunner().invoke(
        app,
        [
            "prospective-capture-scheduler",
            "--manifest-file",
            str(manifest_file),
            "--once",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "disabled"
    assert payload["provider_requests_made"] == 0
    assert payload["paid_credits_used"] == 0


def test_prospective_scheduler_polls_multiple_nonoverlapping_cohorts(
    tmp_path: Path, monkeypatch
) -> None:
    passing_file = tmp_path / "passing.json"
    rushing_file = tmp_path / "rushing.json"
    save_nfl_prospective_cohort_manifest(
        _manifest(
            cohort_key="passing-cohort",
            featured=False,
            props=("player_pass_yds",),
        ),
        passing_file,
    )
    save_nfl_prospective_cohort_manifest(
        _manifest(
            cohort_key="rushing-cohort",
            featured=False,
            props=("player_rush_yds",),
        ),
        rushing_file,
    )
    calls = []

    def fake_cycle(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(nfl_cli, "run_prospective_capture_cycle", fake_cycle)
    result = CliRunner().invoke(
        app,
        [
            "prospective-capture-scheduler",
            "--manifest-file",
            str(passing_file),
            "--additional-manifest-files",
            str(rushing_file),
            "--enabled",
            "--once",
        ],
    )

    assert result.exit_code == 0, result.output
    assert [call["manifest_file"] for call in calls] == [
        passing_file.resolve(),
        rushing_file.resolve(),
    ]
    assert all(call["as_of"] is None and call["execute"] is True for call in calls)


def test_prospective_scheduler_rejects_overlapping_capture_scope(
    tmp_path: Path, monkeypatch
) -> None:
    primary_file = tmp_path / "primary.json"
    overlapping_file = tmp_path / "overlapping.json"
    save_nfl_prospective_cohort_manifest(
        _manifest(
            cohort_key="primary-cohort",
            featured=False,
            props=("player_rush_yds",),
        ),
        primary_file,
    )
    save_nfl_prospective_cohort_manifest(
        _manifest(
            cohort_key="overlapping-cohort",
            featured=False,
            props=("player_rush_yds", "player_rush_attempts"),
        ),
        overlapping_file,
    )
    calls = []
    monkeypatch.setattr(
        nfl_cli,
        "run_prospective_capture_cycle",
        lambda **kwargs: calls.append(kwargs),
    )

    result = CliRunner().invoke(
        app,
        [
            "prospective-capture-scheduler",
            "--manifest-file",
            str(primary_file),
            "--additional-manifest-files",
            str(overlapping_file),
            "--enabled",
            "--once",
        ],
        terminal_width=240,
    )

    assert result.exit_code == 2
    assert "scopes overlap on game, role, and market" in result.output
    assert calls == []


def test_blocked_scheduler_cohort_does_not_suppress_next_cohort(
    tmp_path: Path, monkeypatch
) -> None:
    passing_file = tmp_path / "passing.json"
    rushing_file = tmp_path / "rushing.json"
    save_nfl_prospective_cohort_manifest(
        _manifest(
            cohort_key="passing-blocked",
            featured=False,
            props=("player_pass_yds",),
        ),
        passing_file,
    )
    save_nfl_prospective_cohort_manifest(
        _manifest(
            cohort_key="rushing-continues",
            featured=False,
            props=("player_rush_yds",),
        ),
        rushing_file,
    )
    calls = []

    def fake_cycle(**kwargs):
        calls.append(kwargs["manifest_file"])
        if kwargs["manifest_file"] == passing_file.resolve():
            raise nfl_cli.typer.BadParameter("fixture authorization missing")

    monkeypatch.setattr(nfl_cli, "run_prospective_capture_cycle", fake_cycle)
    result = CliRunner().invoke(
        app,
        [
            "prospective-capture-scheduler",
            "--manifest-file",
            str(passing_file),
            "--additional-manifest-files",
            str(rushing_file),
            "--enabled",
            "--once",
        ],
    )

    assert result.exit_code == 0, result.output
    assert calls == [passing_file.resolve(), rushing_file.resolve()]
    assert '"scheduler_status": "cohort_cycle_blocked"' in result.output
    assert '"provider_requests_made": 0' in result.output


def test_prospective_migration_is_append_only_credit_capped_and_zero_stake() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "infra"
        / "postgres"
        / "migrations"
        / "020_nfl_prospective_protocol.sql"
    )
    sql = path.read_text().lower()

    assert "create table if not exists nfl_prospective_cohorts" in sql
    assert "create table if not exists nfl_prospective_credit_authorizations" in sql
    assert "create table if not exists nfl_prospective_capture_reservations" in sql
    assert "create table if not exists nfl_prospective_capture_results" in sql
    assert "create table if not exists nfl_prospective_predictions" in sql
    assert "hard_credit_budget > 0" in sql
    assert "stake_units = 0" in sql
    assert "wager_placement_enabled = false" in sql
    assert "reject_nfl_prospective_mutation" in sql
    assert "outside_capture_scope" in sql
    assert "drop table" not in sql


def test_committed_prospective_readiness_stays_fail_closed() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "model-cards"
        / "nfl-prospective-v0.1.0-readiness.json"
    )
    card = json.loads(path.read_text())

    assert card["implementation_evidence"]["status"] == "accepted"
    assert card["implementation_evidence"]["provider_requests_made"] == 0
    assert card["local_cohort"]["provider_authorized"] is False
    assert card["local_cohort"]["capture_activated"] is False
    assert card["frozen_dependency_decision"]["all_dependencies_eligible"] is False
    assert card["readiness_decision"]["implementation_ready"] is True
    assert card["readiness_decision"]["provider_activation_ready"] is False
    assert card["readiness_decision"]["phase6_2_ready"] is False
    assert card["promotion"]["eligible"] is False
    assert card["stakes_enabled"] is False
    assert card["stake_units"] == 0
    assert card["automated_wager_placement"] is False


def test_committed_passing_expansion_readiness_is_bounded_and_zero_stake() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-prospective-passing-expansion-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["protocol_version"] == "nfl-prospective-v0.2.0"
    assert card["implementation_evidence"]["exact_nflverse_game_allowlist_required"]
    assert card["historical_live_baseline"]["all_requested_markets_observed"]
    assert card["historical_live_baseline"]["canonical_player_identity_complete"]
    assert card["historical_live_baseline"]["paid_credits_used"] == 5
    assert card["planned_expansion"]["nflverse_game_ids"] == ["2026_01_DAL_NYG"]
    assert card["planned_expansion"]["snapshot_roles"] == ["t90", "close"]
    assert card["planned_expansion"]["planned_requests"] == 2
    assert card["planned_expansion"]["planning_blockers"] == 0
    assert card["planned_expansion"]["planned_credit_ceiling"] == 10
    assert card["planned_expansion"]["provider_requests_made_at_readiness_audit"] == 0
    assert card["planned_expansion"]["paid_credits_used_at_readiness_audit"] == 0
    assert card["readiness_decision"]["phase6_2_ready"] is False
    assert card["promotion"]["eligible"] is False
    assert card["stakes_enabled"] is False
    assert card["stake_units"] == 0
    assert card["automated_wager_placement"] is False


def test_committed_rushing_expansion_readiness_is_bounded_and_zero_stake() -> None:
    root = Path(__file__).resolve().parents[1]
    card = json.loads(
        (
            root
            / "docs/model-cards/nfl-prospective-rushing-expansion-v0.1.0-readiness.json"
        ).read_text()
    )

    assert card["protocol_version"] == "nfl-prospective-v0.2.0"
    assert card["prop_audit_version"] == "nfl-prospective-prop-audit-v0.2.0"
    assert card["implementation_evidence"]["multiple_exact_manifests_supported"]
    assert card["implementation_evidence"][
        "overlapping_game_role_market_scope_rejected"
    ]
    assert card["planned_expansion"]["nflverse_game_ids"] == ["2026_01_DAL_NYG"]
    assert card["planned_expansion"]["snapshot_roles"] == ["t90", "close"]
    assert card["planned_expansion"]["markets"] == [
        "player_rush_attempts",
        "player_rush_yds",
    ]
    assert card["planned_expansion"]["minimum_identified_players_per_market"] == 4
    assert card["planned_expansion"]["planned_requests"] == 2
    assert card["planned_expansion"]["planning_blockers"] == 0
    assert card["planned_expansion"]["planned_credit_ceiling"] == 4
    assert card["planned_expansion"]["provider_requests_made_at_readiness_audit"] == 0
    assert card["planned_expansion"]["paid_credits_used_at_readiness_audit"] == 0
    assert card["combined_capture_safety"][
        "maximum_nfl_credits_per_utc_capture_date"
    ] == 7
    assert card["combined_capture_safety"]["configured_shared_daily_limit"] == 12
    assert card["readiness_decision"]["phase6_2_ready"] is False
    assert card["promotion"]["eligible"] is False
    assert card["stakes_enabled"] is False
    assert card["stake_units"] == 0
    assert card["automated_wager_placement"] is False
