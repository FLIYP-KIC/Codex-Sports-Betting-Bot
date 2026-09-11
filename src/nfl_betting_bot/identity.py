from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable, Protocol
from zoneinfo import ZoneInfo

from nfl_betting_bot.venues import resolve_nflverse_venue_key


NFLVERSE_PROVIDER = "nflverse"
NFLVERSE_NAME_PROVIDER = "nflverse_name"
ODDS_PROVIDER = "the_odds_api"


class NFLIdentitySchemaDriftError(ValueError):
    """Raised when a local nflverse identity asset no longer meets its contract."""


@dataclass(frozen=True)
class NFLIdentitySyncResult:
    teams: int
    events: int
    events_without_kickoff: int
    players: int
    player_aliases: int
    ambiguous_player_aliases: int


@dataclass(frozen=True)
class NFLverseEventIdentityBatch:
    records: tuple[dict[str, Any], ...]
    event_rows_seen: int
    events_without_kickoff: int


class NFLIdentityStore(Protocol):
    def upsert_canonical_sports_participants(self, records: Iterable[dict[str, Any]]) -> int: ...

    def upsert_canonical_sports_events(self, records: Iterable[dict[str, Any]]) -> int: ...

    def upsert_sports_provider_identity_mappings(
        self, records: Iterable[dict[str, Any]]
    ) -> int: ...


_TEAM_NAMES = {
    "ARI": ("Arizona Cardinals", "Arizona"),
    "ATL": ("Atlanta Falcons", "Atlanta"),
    "BAL": ("Baltimore Ravens", "Baltimore"),
    "BUF": ("Buffalo Bills", "Buffalo"),
    "CAR": ("Carolina Panthers", "Carolina"),
    "CHI": ("Chicago Bears", "Chicago"),
    "CIN": ("Cincinnati Bengals", "Cincinnati"),
    "CLE": ("Cleveland Browns", "Cleveland"),
    "DAL": ("Dallas Cowboys", "Dallas"),
    "DEN": ("Denver Broncos", "Denver"),
    "DET": ("Detroit Lions", "Detroit"),
    "GB": ("Green Bay Packers", "Green Bay"),
    "HOU": ("Houston Texans", "Houston"),
    "IND": ("Indianapolis Colts", "Indianapolis"),
    "JAX": ("Jacksonville Jaguars", "Jacksonville", "JAC"),
    "KC": ("Kansas City Chiefs", "Kansas City"),
    "LA": ("Los Angeles Rams", "LA Rams", "LAR", "St. Louis Rams", "STL"),
    "LAC": ("Los Angeles Chargers", "LA Chargers", "San Diego Chargers", "SD"),
    "LV": ("Las Vegas Raiders", "Oakland Raiders", "OAK"),
    "MIA": ("Miami Dolphins", "Miami"),
    "MIN": ("Minnesota Vikings", "Minnesota"),
    "NE": ("New England Patriots", "New England"),
    "NO": ("New Orleans Saints", "New Orleans"),
    "NYG": ("New York Giants", "NY Giants"),
    "NYJ": ("New York Jets", "NY Jets"),
    "PHI": ("Philadelphia Eagles", "Philadelphia"),
    "PIT": ("Pittsburgh Steelers", "Pittsburgh"),
    "SEA": ("Seattle Seahawks", "Seattle"),
    "SF": ("San Francisco 49ers", "San Francisco"),
    "TB": ("Tampa Bay Buccaneers", "Tampa Bay"),
    "TEN": ("Tennessee Titans", "Tennessee"),
    "WAS": ("Washington Commanders", "Washington Football Team", "Washington Redskins", "WSH"),
}


def normalize_identity(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())


def is_nflverse_game_id(value: object) -> bool:
    """Return whether a provider ID follows the canonical nflverse game shape."""

    return re.fullmatch(r"\d{4}_\d{2}_[A-Z]{2,3}_[A-Z]{2,3}", str(value or "")) is not None


_TEAM_ALIASES = {
    normalize_identity(alias): abbreviation
    for abbreviation, aliases in _TEAM_NAMES.items()
    for alias in (abbreviation, *aliases)
}


def canonical_team_key(value: object) -> str | None:
    abbreviation = _TEAM_ALIASES.get(normalize_identity(value))
    return f"nfl:team:{abbreviation}" if abbreviation else None


def team_display_name(value: object) -> str | None:
    """Return the canonical display name for a team alias or canonical key."""

    raw = str(value or "")
    alias = raw.rsplit(":", 1)[-1] if raw.startswith("nfl:team:") else raw
    abbreviation = _TEAM_ALIASES.get(normalize_identity(alias))
    return _TEAM_NAMES[abbreviation][0] if abbreviation else None


def team_participant_records() -> list[dict[str, Any]]:
    return [
        {
            "sport_key": "nfl",
            "participant_type": "team",
            "canonical_key": f"nfl:team:{abbreviation}",
            "display_name": aliases[0],
            "metadata": {
                "abbreviation": abbreviation,
                "source": NFLVERSE_PROVIDER,
            },
        }
        for abbreviation, aliases in sorted(_TEAM_NAMES.items())
    ]


def load_nflverse_event_records(duckdb_path: Path) -> list[dict[str, Any]]:
    """Load only schedulable events while retaining a strict schema contract."""

    return list(load_nflverse_event_identity_batch(duckdb_path).records)


def load_nflverse_event_identity_batch(duckdb_path: Path) -> NFLverseEventIdentityBatch:
    import duckdb

    with duckdb.connect(str(duckdb_path), read_only=True) as conn:
        columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info('stg_nfl_games')").fetchall()
        }
        required = {
            "nflverse_game_id",
            "season",
            "season_phase",
            "week",
            "game_date",
            "kickoff_time_eastern",
            "home_team",
            "away_team",
            "home_score",
            "away_score",
            "neutral_site",
            "stadium_id",
            "stadium",
            "source_file",
        }
        missing = sorted(required - columns)
        if missing:
            raise NFLIdentitySchemaDriftError(
                "stg_nfl_games is missing identity columns: " + ", ".join(missing)
            )
        rows = conn.execute(
            """
            SELECT nflverse_game_id, season, season_phase, week, game_date,
                   kickoff_time_eastern, home_team, away_team, home_score,
                   away_score, neutral_site, stadium_id, stadium, source_file
            FROM stg_nfl_games
            ORDER BY game_date, nflverse_game_id
            """
        ).fetchall()

    records: list[dict[str, Any]] = []
    events_without_kickoff = 0
    for row in rows:
        if row[5] in (None, "") or not str(row[5]).strip():
            events_without_kickoff += 1
            continue
        home_key = canonical_team_key(row[6])
        away_key = canonical_team_key(row[7])
        if home_key is None or away_key is None:
            raise NFLIdentitySchemaDriftError(
                f"unknown nflverse team abbreviation for event {row[0]}"
            )
        scheduled_start = _kickoff(row[4], row[5])
        records.append(
            {
                "sport_key": "nfl",
                "provider": NFLVERSE_PROVIDER,
                "provider_event_id": str(row[0]),
                "season": int(row[1]),
                "season_phase": str(row[2]),
                "week": int(row[3]),
                "event_date": row[4],
                "scheduled_start": scheduled_start,
                "home_participant_key": home_key,
                "away_participant_key": away_key,
                "venue_key": resolve_nflverse_venue_key(row[11], row[12]),
                "neutral_site": bool(row[10]),
                "status": "final" if row[8] is not None and row[9] is not None else "scheduled",
                "metadata": {
                    "source_file": str(row[13]),
                    "nflverse_stadium_id": (
                        str(row[11]) if row[11] not in (None, "") else None
                    ),
                    "nflverse_stadium_name": (
                        str(row[12]) if row[12] not in (None, "") else None
                    ),
                    "source_role": "historical_and_schedule_identity",
                    "schedule_lines_are_diagnostic_only": True,
                },
            }
        )
    return NFLverseEventIdentityBatch(
        records=tuple(records),
        event_rows_seen=len(rows),
        events_without_kickoff=events_without_kickoff,
    )


def load_nflverse_player_identity_records(
    players_file: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    import duckdb

    with duckdb.connect() as conn:
        description = conn.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [str(players_file.resolve())]
        ).fetchall()
        columns = {str(row[0]) for row in description}
        missing = sorted({"gsis_id", "display_name"} - columns)
        if missing:
            raise NFLIdentitySchemaDriftError(
                "nflverse players asset is missing required columns: " + ", ".join(missing)
            )
        optional = [name for name in ("first_name", "last_name", "football_name", "position")]
        projections = [name if name in columns else f"NULL AS {name}" for name in optional]
        rows = conn.execute(
            f"""
            SELECT CAST(gsis_id AS VARCHAR), CAST(display_name AS VARCHAR),
                   {", ".join(projections)}
            FROM read_parquet(?)
            WHERE gsis_id IS NOT NULL AND display_name IS NOT NULL
            """,  # noqa: S608 - projection names come from a fixed allowlist
            [str(players_file.resolve())],
        ).fetchall()

    participants: dict[str, dict[str, Any]] = {}
    direct_mappings: dict[str, dict[str, Any]] = {}
    aliases: dict[str, set[str]] = defaultdict(set)
    evidence: dict[tuple[str, str], dict[str, Any]] = {}
    for gsis_id, display_name, first_name, last_name, football_name, position in rows:
        canonical_key = f"nfl:player:{gsis_id}"
        participants[canonical_key] = {
            "sport_key": "nfl",
            "participant_type": "player",
            "canonical_key": canonical_key,
            "display_name": display_name,
            "metadata": {
                "gsis_id": gsis_id,
                "position": position,
                "source": NFLVERSE_PROVIDER,
            },
        }
        direct_mappings[gsis_id] = {
            "sport_key": "nfl",
            "entity_type": "player",
            "provider": NFLVERSE_PROVIDER,
            "provider_id": gsis_id,
            "canonical_key": canonical_key,
            "mapping_status": "matched",
            "valid_from": None,
            "valid_to": None,
            "evidence": {
                "source": NFLVERSE_PROVIDER,
                "source_field": "gsis_id",
                "display_name": display_name,
            },
        }
        player_aliases = {display_name}
        if first_name and last_name:
            player_aliases.add(f"{first_name} {last_name}")
        if football_name and last_name:
            player_aliases.add(f"{football_name} {last_name}")
        for alias in player_aliases:
            normalized = normalize_identity(alias)
            if normalized:
                aliases[normalized].add(canonical_key)
                evidence[(normalized, canonical_key)] = {
                    "source": NFLVERSE_PROVIDER,
                    "source_field": "player_name_alias",
                    "display_name": display_name,
                }

    mappings: list[dict[str, Any]] = list(direct_mappings.values())
    for alias, canonical_keys in sorted(aliases.items()):
        status = "matched" if len(canonical_keys) == 1 else "ambiguous"
        for canonical_key in sorted(canonical_keys):
            for provider in (NFLVERSE_NAME_PROVIDER, ODDS_PROVIDER):
                mappings.append(
                    {
                        "sport_key": "nfl",
                        "entity_type": "player",
                        "provider": provider,
                        "provider_id": alias,
                        "canonical_key": canonical_key,
                        "mapping_status": status,
                        "valid_from": None,
                        "valid_to": None,
                        "evidence": evidence[(alias, canonical_key)],
                    }
                )
    return list(participants.values()), mappings


def sync_nfl_identity_spine(
    store: NFLIdentityStore,
    *,
    duckdb_path: Path,
    players_file: Path | None = None,
) -> NFLIdentitySyncResult:
    teams = team_participant_records()
    event_batch = load_nflverse_event_identity_batch(duckdb_path)
    events = list(event_batch.records)
    player_records: list[dict[str, Any]] = []
    player_mappings: list[dict[str, Any]] = []
    if players_file is not None:
        player_records, player_mappings = load_nflverse_player_identity_records(players_file)

    store.upsert_canonical_sports_participants([*teams, *player_records])
    store.upsert_canonical_sports_events(events)
    if player_mappings:
        store.upsert_sports_provider_identity_mappings(player_mappings)
    ambiguous = len(
        {
            record["provider_id"]
            for record in player_mappings
            if record["provider"] == ODDS_PROVIDER and record["mapping_status"] == "ambiguous"
        }
    )
    return NFLIdentitySyncResult(
        teams=len(teams),
        events=len(events),
        events_without_kickoff=event_batch.events_without_kickoff,
        players=len(player_records),
        player_aliases=len(
            {
                record["provider_id"]
                for record in player_mappings
                if record["provider"] == ODDS_PROVIDER
            }
        ),
        ambiguous_player_aliases=ambiguous,
    )


def match_provider_event(
    event: dict[str, Any],
    candidates: Iterable[dict[str, Any]],
    *,
    tolerance: timedelta = timedelta(minutes=90),
) -> dict[str, Any]:
    provider_start = _aware_datetime(event.get("commence_time"))
    home_key = canonical_team_key(event.get("home_team"))
    away_key = canonical_team_key(event.get("away_team"))
    if provider_start is None or home_key is None or away_key is None:
        return {"status": "unmatched", "reason": "missing_event_identity", "candidates": []}

    matched: list[tuple[float, dict[str, Any]]] = []
    for candidate in candidates:
        start = _aware_datetime(candidate.get("scheduled_start"))
        if (
            start is None
            or candidate.get("home_participant_key") != home_key
            or candidate.get("away_participant_key") != away_key
        ):
            continue
        difference = abs((start - provider_start).total_seconds())
        if difference <= tolerance.total_seconds():
            matched.append((difference, candidate))
    matched.sort(key=lambda item: (item[0], str(item[1].get("canonical_key"))))
    if not matched:
        return {"status": "unmatched", "reason": "no_team_time_match", "candidates": []}
    if len(matched) > 1:
        return {
            "status": "ambiguous",
            "reason": "multiple_team_time_candidates",
            "candidates": [item[1] for item in matched],
        }
    return {"status": "matched", "reason": None, "candidate": matched[0][1]}


def _kickoff(game_date: object, kickoff_time: object) -> datetime:
    if isinstance(game_date, datetime):
        day = game_date.date()
    elif isinstance(game_date, date):
        day = game_date
    else:
        try:
            day = date.fromisoformat(str(game_date))
        except ValueError as exc:
            raise NFLIdentitySchemaDriftError("invalid nflverse game_date") from exc
    raw = str(kickoff_time or "").strip()
    parsed_time: time | None = None
    for pattern in ("%H:%M", "%H:%M:%S", "%I:%M %p"):
        try:
            parsed_time = datetime.strptime(raw, pattern).time()
            break
        except ValueError:
            continue
    if parsed_time is None:
        raise NFLIdentitySchemaDriftError(f"invalid nflverse kickoff time: {raw!r}")
    return datetime.combine(day, parsed_time, tzinfo=ZoneInfo("America/New_York"))


def _aware_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif value in (None, ""):
        return None
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed
