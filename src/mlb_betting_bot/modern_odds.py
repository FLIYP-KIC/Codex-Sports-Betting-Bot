from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time as time_module
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from mlb_betting_bot.clients.provider_http import read_limited_response
from mlb_betting_bot.odds import (
    _open_without_redirects,
    _raise_safe_request_error,
    _validate_odds_base_url,
)


HISTORICAL_ODDS_CREDITS_PER_REGION_MARKET = 10
DEFAULT_SNAPSHOT_ROLES = ("morning", "t_minus_60", "t_minus_30", "closing")
CANONICAL_ODDS_COLUMNS = (
    "provider",
    "provider_event_id",
    "mlb_game_pk",
    "mapping_status",
    "mapping_reason",
    "requested_snapshot_at",
    "provider_snapshot_at",
    "snapshot_role",
    "commence_time",
    "game_date",
    "home_team",
    "away_team",
    "book",
    "book_key",
    "market",
    "selection",
    "line",
    "odds",
    "last_update",
    "record_fingerprint",
    "raw",
)


@dataclass(frozen=True)
class HistoricalOddsSnapshot:
    requested_at: datetime
    snapshot_at: datetime
    previous_snapshot_at: datetime | None
    next_snapshot_at: datetime | None
    events: list[dict[str, Any]]


@dataclass(frozen=True)
class SnapshotRequest:
    requested_at: datetime
    roles: tuple[str, ...]


@dataclass(frozen=True)
class BackfillPlan:
    start_date: date
    end_date: date
    markets: tuple[str, ...]
    regions: tuple[str, ...]
    requests: tuple[SnapshotRequest, ...]
    projected_credits: int


@dataclass(frozen=True)
class BackfillResult:
    execute: bool
    projected_credits: int
    credits_spent: int
    requests_planned: int
    requests_completed: int
    provider_attempts: int
    records: int
    unmatched_events: int
    ambiguous_events: int
    checkpoint_path: Path | None
    manifest_path: Path | None


@dataclass(frozen=True)
class ModernOddsRecord:
    provider: str
    provider_event_id: str
    mlb_game_pk: int | None
    mapping_status: str
    mapping_reason: str | None
    requested_snapshot_at: datetime
    provider_snapshot_at: datetime
    snapshot_role: str
    commence_time: datetime | None
    game_date: date | None
    home_team: str | None
    away_team: str | None
    book: str | None
    book_key: str | None
    market: str
    selection: str
    line: float | None
    odds: int
    last_update: datetime | None
    record_fingerprint: str
    raw: dict[str, Any]

    def as_row(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TheOddsAPIHistoricalClient:
    api_key: str = field(repr=False)
    base_url: str = field(default="https://api.the-odds-api.com/v4", repr=False)
    opener: Callable[..., Any] = field(default=_open_without_redirects, repr=False)

    def fetch_mlb_snapshot(
        self,
        requested_at: datetime,
        *,
        regions: tuple[str, ...] = ("us",),
        markets: tuple[str, ...] = ("h2h", "spreads", "totals"),
        bookmakers: tuple[str, ...] | None = None,
    ) -> HistoricalOddsSnapshot:
        requested_at = _ensure_aware(requested_at)
        _validate_odds_base_url(self.base_url)
        params = {
            "apiKey": self.api_key,
            "regions": ",".join(regions),
            "markets": ",".join(markets),
            "oddsFormat": "american",
            "date": requested_at.isoformat().replace("+00:00", "Z"),
        }
        if bookmakers:
            params["bookmakers"] = ",".join(bookmakers)
        url = f"{self.base_url}/historical/sports/baseball_mlb/odds?{urlencode(params)}"
        try:
            with self.opener(url, timeout=30) as response:
                payload = json.loads(read_limited_response(response).decode("utf-8"))
        except (HTTPError, URLError, HTTPException, TimeoutError, OSError) as error:
            _raise_safe_request_error(error)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Expected The Odds API historical response wrapper")
        snapshot_at = _parse_datetime(payload.get("timestamp"))
        if snapshot_at is None:
            raise ValueError("Historical odds response is missing timestamp")
        return HistoricalOddsSnapshot(
            requested_at=requested_at,
            snapshot_at=snapshot_at,
            previous_snapshot_at=_parse_datetime(payload.get("previous_timestamp")),
            next_snapshot_at=_parse_datetime(payload.get("next_timestamp")),
            events=payload["data"],
        )


def build_backfill_plan(
    games: Iterable[dict[str, Any]],
    *,
    start_date: date,
    end_date: date,
    roles: tuple[str, ...] = DEFAULT_SNAPSHOT_ROLES,
    markets: tuple[str, ...] = ("h2h", "spreads", "totals"),
    regions: tuple[str, ...] = ("us",),
    local_timezone: str = "America/Phoenix",
) -> BackfillPlan:
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    unknown_roles = sorted(set(roles) - set(DEFAULT_SNAPSHOT_ROLES))
    if unknown_roles:
        raise ValueError("Unknown snapshot roles: " + ", ".join(unknown_roles))

    requests: dict[datetime, set[str]] = {}
    zone = ZoneInfo(local_timezone)
    for game in games:
        commence_time = _parse_datetime(game.get("commence_time") or game.get("start_time"))
        game_day = _parse_date(game.get("game_date"))
        if game_day is None and commence_time is not None:
            game_day = commence_time.astimezone(zone).date()
        if commence_time is None or game_day is None or not start_date <= game_day <= end_date:
            continue
        for role in roles:
            if role == "morning":
                local_day = commence_time.astimezone(zone).date()
                requested = datetime.combine(local_day, time(8), tzinfo=zone).astimezone(timezone.utc)
            elif role == "t_minus_60":
                requested = commence_time - timedelta(minutes=60)
            elif role == "t_minus_30":
                requested = commence_time - timedelta(minutes=30)
            else:
                requested = commence_time - timedelta(minutes=5)
            # The provider snapshots at five- or ten-minute cadence. Rounding
            # down deduplicates clustered MLB start times without ever moving a
            # request past its intended decision point.
            requested = requested.replace(
                minute=(requested.minute // 5) * 5,
                second=0,
                microsecond=0,
            )
            requests.setdefault(requested, set()).add(role)

    planned = tuple(
        SnapshotRequest(requested_at=timestamp, roles=tuple(sorted(request_roles)))
        for timestamp, request_roles in sorted(requests.items())
    )
    projected = estimate_historical_credits(
        len(planned), markets=markets, regions=regions
    )
    return BackfillPlan(
        start_date=start_date,
        end_date=end_date,
        markets=markets,
        regions=regions,
        requests=planned,
        projected_credits=projected,
    )


def estimate_historical_credits(
    request_count: int,
    *,
    markets: tuple[str, ...],
    regions: tuple[str, ...],
) -> int:
    return (
        int(request_count)
        * len(set(markets))
        * len(set(regions))
        * HISTORICAL_ODDS_CREDITS_PER_REGION_MARKET
    )


def flatten_historical_snapshot(
    snapshot: HistoricalOddsSnapshot,
    *,
    roles: tuple[str, ...],
    games: Iterable[dict[str, Any]] = (),
    provider: str = "the_odds_api",
    local_timezone: str = "America/Phoenix",
) -> list[ModernOddsRecord]:
    game_list = list(games)
    records: list[ModernOddsRecord] = []
    for event in snapshot.events:
        mapping = match_event_to_mlb_game(event, game_list)
        commence_time = _parse_datetime(event.get("commence_time"))
        event_roles = _roles_for_event(
            snapshot.requested_at,
            commence_time,
            allowed_roles=roles,
            local_timezone=local_timezone,
        )
        for role in event_roles:
            for bookmaker in event.get("bookmakers") or []:
                for market in bookmaker.get("markets") or []:
                    market_update = _parse_datetime(
                        market.get("last_update") or bookmaker.get("last_update")
                    )
                    for outcome in market.get("outcomes") or []:
                        if outcome.get("price") is None or outcome.get("name") in (None, ""):
                            continue
                        identity = (
                            provider,
                            str(event.get("id") or ""),
                            str(bookmaker.get("key") or ""),
                            str(market.get("key") or ""),
                            str(outcome.get("name")),
                            _optional_float(outcome.get("point")),
                            int(outcome["price"]),
                            snapshot.snapshot_at.isoformat(),
                            role,
                        )
                        fingerprint = hashlib.sha256(
                            json.dumps(identity, separators=(",", ":")).encode("utf-8")
                        ).hexdigest()
                        raw = {
                            "event": {
                                "id": event.get("id"),
                                "commence_time": event.get("commence_time"),
                                "home_team": event.get("home_team"),
                                "away_team": event.get("away_team"),
                            },
                            "bookmaker": bookmaker,
                            "market": market.get("key"),
                            "outcome": outcome,
                        }
                        records.append(
                            ModernOddsRecord(
                                provider=provider,
                                provider_event_id=str(event.get("id") or ""),
                                mlb_game_pk=mapping["mlb_game_pk"],
                                mapping_status=mapping["status"],
                                mapping_reason=mapping["reason"],
                                requested_snapshot_at=snapshot.requested_at,
                                provider_snapshot_at=snapshot.snapshot_at,
                                snapshot_role=role,
                                commence_time=commence_time,
                                game_date=(
                                    commence_time.astimezone(ZoneInfo(local_timezone)).date()
                                    if commence_time
                                    else None
                                ),
                                home_team=event.get("home_team"),
                                away_team=event.get("away_team"),
                                book=bookmaker.get("title") or bookmaker.get("key"),
                                book_key=bookmaker.get("key"),
                                market=str(market.get("key") or ""),
                                selection=str(outcome.get("name")),
                                line=_optional_float(outcome.get("point")),
                                odds=int(outcome["price"]),
                                last_update=market_update,
                                record_fingerprint=fingerprint,
                                raw=raw,
                            )
                        )
    return records


def match_event_to_mlb_game(
    event: dict[str, Any],
    games: Iterable[dict[str, Any]],
    *,
    tolerance_minutes: int = 90,
) -> dict[str, Any]:
    event_time = _parse_datetime(event.get("commence_time"))
    event_home = _normalize_team(event.get("home_team"))
    event_away = _normalize_team(event.get("away_team"))
    if event_time is None or not event_home or not event_away:
        return {"mlb_game_pk": None, "status": "unmatched", "reason": "missing_event_identity"}

    candidates: list[tuple[float, int]] = []
    for game in games:
        game_time = _parse_datetime(game.get("commence_time") or game.get("start_time"))
        if game_time is None:
            continue
        home = _normalize_team(game.get("home_team") or game.get("home_team_name"))
        away = _normalize_team(game.get("away_team") or game.get("away_team_name"))
        if home != event_home or away != event_away:
            continue
        difference = abs((game_time - event_time).total_seconds()) / 60
        if difference <= tolerance_minutes and game.get("mlb_game_pk") is not None:
            candidates.append((difference, int(game["mlb_game_pk"])))
    candidates.sort()
    if not candidates:
        return {"mlb_game_pk": None, "status": "unmatched", "reason": "no_team_time_match"}
    if len(candidates) > 1:
        return {
            "mlb_game_pk": None,
            "status": "ambiguous",
            "reason": "multiple_team_time_candidates",
        }
    return {"mlb_game_pk": candidates[0][1], "status": "matched", "reason": None}


def run_historical_backfill(
    plan: BackfillPlan,
    *,
    client: TheOddsAPIHistoricalClient,
    games: Iterable[dict[str, Any]],
    output_dir: Path,
    execute: bool = False,
    max_credits: int = 0,
    max_attempts: int = 3,
    sleeper: Callable[[float], None] = time_module.sleep,
) -> BackfillResult:
    """Run a resumable backfill. The safe default performs no HTTP or file writes."""
    if not execute:
        return BackfillResult(
            execute=False,
            projected_credits=plan.projected_credits,
            credits_spent=0,
            requests_planned=len(plan.requests),
            requests_completed=0,
            provider_attempts=0,
            records=0,
            unmatched_events=0,
            ambiguous_events=0,
            checkpoint_path=None,
            manifest_path=None,
        )
    if max_credits <= 0:
        raise ValueError("max_credits must be positive when --execute is enabled")
    if plan.projected_credits > max_credits:
        raise ValueError(
            f"Projected cost {plan.projected_credits} exceeds max_credits {max_credits}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = output_dir / "checkpoint.json"
    manifest_path = output_dir / "manifest.json"
    plan_fingerprint = _plan_fingerprint(plan)
    checkpoint = _read_json(
        checkpoint_path,
        default={"plan_fingerprint": plan_fingerprint, "completed": []},
    )
    if checkpoint.get("plan_fingerprint") not in (None, plan_fingerprint):
        raise ValueError("Existing checkpoint belongs to a different backfill plan")
    completed = set(checkpoint.get("completed") or [])
    provider_attempts_total = int(checkpoint.get("provider_attempts_total") or 0)
    game_list = list(games)
    records_count = 0
    completed_this_run = 0
    provider_attempts_this_run = 0
    unmatched_events: set[str] = set()
    ambiguous_events: set[str] = set()
    cost_per_request = estimate_historical_credits(
        1, markets=plan.markets, regions=plan.regions
    )

    for index, request in enumerate(plan.requests):
        key = request.requested_at.isoformat()
        if key in completed:
            continue
        snapshot = None
        for attempt in range(max(1, max_attempts)):
            next_conservative_spend = (provider_attempts_total + 1) * cost_per_request
            if next_conservative_spend > max_credits:
                raise ValueError(
                    "Provider retry would exceed max_credits: "
                    f"next={next_conservative_spend}, max={max_credits}"
                )
            provider_attempts_total += 1
            provider_attempts_this_run += 1
            _atomic_write_json(
                checkpoint_path,
                {
                    "plan_fingerprint": plan_fingerprint,
                    "completed": sorted(completed),
                    "provider_attempts_total": provider_attempts_total,
                },
            )
            try:
                snapshot = client.fetch_mlb_snapshot(
                    request.requested_at,
                    regions=plan.regions,
                    markets=plan.markets,
                )
                break
            except Exception:
                if attempt + 1 >= max(1, max_attempts):
                    raise
                sleeper(float(2**attempt))
        if snapshot is None:  # Defensive guard for custom clients.
            raise RuntimeError("Historical odds provider returned no snapshot")
        records = flatten_historical_snapshot(
            snapshot,
            roles=request.roles,
            games=game_list,
        )
        artifact = output_dir / f"snapshot_{index:06d}.json"
        _atomic_write_json(
            artifact,
            {
                "requested_at": request.requested_at.isoformat(),
                "roles": request.roles,
                "provider_snapshot_at": snapshot.snapshot_at.isoformat(),
                "records": [_json_safe(record.as_row()) for record in records],
            },
        )
        records_count += len(records)
        unmatched_events.update(
            record.provider_event_id for record in records if record.mapping_status == "unmatched"
        )
        ambiguous_events.update(
            record.provider_event_id for record in records if record.mapping_status == "ambiguous"
        )
        completed_this_run += 1
        completed.add(key)
        _atomic_write_json(
            checkpoint_path,
            {
                "plan_fingerprint": plan_fingerprint,
                "completed": sorted(completed),
                "provider_attempts_total": provider_attempts_total,
            },
        )

    manifest = {
        "provider": "the_odds_api",
        "start_date": plan.start_date.isoformat(),
        "end_date": plan.end_date.isoformat(),
        "markets": plan.markets,
        "regions": plan.regions,
        "projected_credits": plan.projected_credits,
        "provider_attempts_this_run": provider_attempts_this_run,
        "provider_attempts_total": provider_attempts_total,
        "credits_spent_this_run_conservative": provider_attempts_this_run * cost_per_request,
        "credits_spent_total_conservative": provider_attempts_total * cost_per_request,
        "requests_planned": len(plan.requests),
        "requests_completed_total": len(completed),
        "records_this_run": records_count,
        "unmatched_events_this_run": len(unmatched_events),
        "ambiguous_events_this_run": len(ambiguous_events),
    }
    _atomic_write_json(manifest_path, manifest)
    return BackfillResult(
        execute=True,
        projected_credits=plan.projected_credits,
        credits_spent=provider_attempts_this_run * cost_per_request,
        requests_planned=len(plan.requests),
        requests_completed=completed_this_run,
        provider_attempts=provider_attempts_this_run,
        records=records_count,
        unmatched_events=len(unmatched_events),
        ambiguous_events=len(ambiguous_events),
        checkpoint_path=checkpoint_path,
        manifest_path=manifest_path,
    )


def materialize_modern_odds_records(
    records: Iterable[ModernOddsRecord | dict[str, Any]],
    duckdb_path: Path,
    *,
    table_name: str = "stg_mlb_modern_odds",
) -> int:
    import duckdb
    import pandas as pd

    rows = [record.as_row() if isinstance(record, ModernOddsRecord) else record for record in records]
    frame = pd.DataFrame(rows, columns=CANONICAL_ODDS_COLUMNS)
    if not frame.empty:
        frame["raw"] = frame["raw"].map(lambda value: json.dumps(value or {}, sort_keys=True))
        for column in (
            "requested_snapshot_at",
            "provider_snapshot_at",
            "commence_time",
            "last_update",
        ):
            frame[column] = pd.to_datetime(frame[column], utc=True, errors="coerce")
        frame["game_date"] = pd.to_datetime(frame["game_date"], errors="coerce").dt.date
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.register("modern_odds_frame", frame)
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS "{table_name}" AS
            SELECT * FROM modern_odds_frame WHERE false
            """
        )
        if not frame.empty:
            conn.execute(
                f"""
                INSERT INTO "{table_name}"
                SELECT incoming.*
                FROM modern_odds_frame incoming
                WHERE NOT EXISTS (
                    SELECT 1 FROM "{table_name}" existing
                    WHERE existing.record_fingerprint = incoming.record_fingerprint
                )
                """
            )
        return int(conn.execute(f'SELECT count(*) FROM "{table_name}"').fetchone()[0])


def load_backfill_artifact_records(output_dir: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(output_dir.glob("snapshot_*.json")):
        payload = json.loads(path.read_text())
        rows = payload.get("records") if isinstance(payload, dict) else None
        if isinstance(rows, list):
            records.extend(row for row in rows if isinstance(row, dict))
    return records


def build_modern_decision_price_mart(
    duckdb_path: Path,
    *,
    source_table: str = "stg_mlb_modern_odds",
    output_table: str = "mart_mlb_modern_decision_prices",
    minimum_books: int = 2,
) -> int:
    """Derive leakage-safe best prices and no-vig consensus at each decision role."""
    import duckdb

    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{output_table}" AS
            WITH eligible AS (
                SELECT *,
                    CASE
                        WHEN odds > 0 THEN 100.0 / (odds + 100.0)
                        WHEN odds < 0 THEN (-odds) / ((-odds) + 100.0)
                        ELSE NULL
                    END AS implied_probability,
                    CASE
                        WHEN market = 'spreads' THEN abs(line)
                        ELSE coalesce(line, -9999.0)
                    END AS market_line_key
                FROM "{source_table}"
                WHERE mapping_status = 'matched'
                  AND mlb_game_pk IS NOT NULL
                  AND provider_snapshot_at < commence_time
                  AND coalesce(last_update, provider_snapshot_at) <= commence_time
                  AND abs(odds) BETWEEN 100 AND 1000
                  AND market IN ('h2h', 'spreads', 'totals')
                  AND (market <> 'spreads' OR abs(line) = 1.5)
            ),
            latest AS (
                SELECT * EXCLUDE (row_number_latest)
                FROM (
                    SELECT *, row_number() OVER (
                        PARTITION BY mlb_game_pk, snapshot_role, book_key, market,
                                     selection, market_line_key
                        ORDER BY provider_snapshot_at DESC,
                                 coalesce(last_update, provider_snapshot_at) DESC
                    ) AS row_number_latest
                    FROM eligible
                )
                WHERE row_number_latest = 1
            ),
            book_markets AS (
                SELECT *,
                    count(DISTINCT selection) OVER (
                        PARTITION BY mlb_game_pk, snapshot_role, book_key, market,
                                     market_line_key
                    ) AS outcome_count,
                    count(DISTINCT line) OVER (
                        PARTITION BY mlb_game_pk, snapshot_role, book_key, market,
                                     market_line_key
                    ) AS line_count,
                    min(line) OVER (
                        PARTITION BY mlb_game_pk, snapshot_role, book_key, market,
                                     market_line_key
                    ) AS minimum_line,
                    max(line) OVER (
                        PARTITION BY mlb_game_pk, snapshot_role, book_key, market,
                                     market_line_key
                    ) AS maximum_line,
                    sum(implied_probability) OVER (
                        PARTITION BY mlb_game_pk, snapshot_role, book_key, market,
                                     market_line_key
                    ) AS market_probability_sum
                FROM latest
            ),
            valid_books AS (
                SELECT *, implied_probability / market_probability_sum AS no_vig_probability
                FROM book_markets
                WHERE outcome_count = 2
                  AND market_probability_sum > 0
                  AND (
                    market <> 'spreads'
                    OR (
                        line_count = 2
                        AND minimum_line = -1.5
                        AND maximum_line = 1.5
                    )
                  )
            ),
            best_prices AS (
                SELECT
                    mlb_game_pk,
                    snapshot_role,
                    market,
                    selection,
                    line,
                    max(odds) AS best_odds,
                    arg_max(book_key, odds) AS best_book_key,
                    count(DISTINCT book_key) AS book_count,
                    max(provider_snapshot_at) AS provider_snapshot_at
                FROM valid_books
                GROUP BY mlb_game_pk, snapshot_role, market, selection, line
            ),
            leave_one_out AS (
                SELECT
                    prices.mlb_game_pk,
                    prices.snapshot_role,
                    prices.market,
                    prices.selection,
                    prices.line,
                    prices.best_odds,
                    prices.best_book_key,
                    median(book.no_vig_probability) FILTER (
                        WHERE book.book_key <> prices.best_book_key
                    ) AS consensus_no_vig_probability,
                    stddev_pop(book.no_vig_probability) FILTER (
                        WHERE book.book_key <> prices.best_book_key
                    ) AS consensus_dispersion,
                    prices.book_count,
                    prices.provider_snapshot_at
                FROM best_prices prices
                JOIN valid_books book
                  ON book.mlb_game_pk = prices.mlb_game_pk
                 AND book.snapshot_role = prices.snapshot_role
                 AND book.market = prices.market
                 AND book.selection = prices.selection
                 AND coalesce(book.line, -9999.0) = coalesce(prices.line, -9999.0)
                GROUP BY
                    prices.mlb_game_pk,
                    prices.snapshot_role,
                    prices.market,
                    prices.selection,
                    prices.line,
                    prices.best_odds,
                    prices.best_book_key,
                    prices.book_count,
                    prices.provider_snapshot_at
            )
            SELECT
                mlb_game_pk,
                snapshot_role,
                market,
                selection,
                line,
                best_odds,
                best_book_key,
                consensus_no_vig_probability,
                consensus_dispersion,
                book_count,
                provider_snapshot_at,
                'leave_one_best_book_out' AS consensus_method,
                CASE WHEN book_count >= {int(minimum_books)}
                          AND consensus_no_vig_probability IS NOT NULL
                    THEN 'valid' ELSE 'insufficient_books' END AS quality_status
            FROM leave_one_out
            """
        )
        return int(conn.execute(f'SELECT count(*) FROM "{output_table}"').fetchone()[0])


def _normalize_team(value: Any) -> str:
    text = re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    aliases = {
        "laangels": "losangelesangels",
        "losangelesangelsofanaheim": "losangelesangels",
        "chisox": "chicagowhitesox",
    }
    return aliases.get(text, text)


def _plan_fingerprint(plan: BackfillPlan) -> str:
    payload = {
        "start_date": plan.start_date.isoformat(),
        "end_date": plan.end_date.isoformat(),
        "markets": plan.markets,
        "regions": plan.regions,
        "requests": [
            {"requested_at": request.requested_at.isoformat(), "roles": request.roles}
            for request in plan.requests
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _roles_for_event(
    requested_at: datetime,
    commence_time: datetime | None,
    *,
    allowed_roles: tuple[str, ...],
    local_timezone: str,
) -> tuple[str, ...]:
    if commence_time is None:
        return ()
    requested = _ensure_aware(requested_at).replace(second=0, microsecond=0)
    commence = _ensure_aware(commence_time)
    zone = ZoneInfo(local_timezone)
    targets = {
        "morning": datetime.combine(
            commence.astimezone(zone).date(), time(8), tzinfo=zone
        ).astimezone(timezone.utc),
        "t_minus_60": commence - timedelta(minutes=60),
        "t_minus_30": commence - timedelta(minutes=30),
        "closing": commence - timedelta(minutes=5),
    }
    matches = []
    for role in allowed_roles:
        target = targets[role].replace(
            minute=(targets[role].minute // 5) * 5,
            second=0,
            microsecond=0,
        )
        if requested == target:
            matches.append(role)
    return tuple(sorted(matches))


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return _ensure_aware(value)
    try:
        return _ensure_aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except (TypeError, ValueError):
        return None


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def _read_json(path: Path, *, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    return json.loads(path.read_text())


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _json_safe(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
