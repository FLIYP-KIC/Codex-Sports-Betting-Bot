from __future__ import annotations

import gzip
import hashlib
import json
import re
import shutil
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from mlb_betting_bot.config import Settings


class HistoricalSourceError(RuntimeError):
    """Raised when a historical data source cannot be fetched or materialized."""


@dataclass(frozen=True)
class HistoricalSource:
    source_id: str
    provider: str
    title: str
    primary_use: str
    method: str
    url: str
    local_subdir: str
    coverage: str
    license_notes: str
    auth_env: tuple[str, ...] = ()
    default_filename: str | None = None
    notes: str = ""
    requires_season: bool = False
    requires_date_range: bool = False
    kaggle_dataset: str | None = None
    materialize_csv: bool = True
    materialize_extensions: tuple[str, ...] = (".csv", ".csv.gz")
    csv_has_header: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def resolved_url(self, season: int | None = None) -> str:
        if self.requires_season:
            if season is None:
                raise HistoricalSourceError(f"{self.source_id} requires --season")
            return self.url.format(season=season)
        return self.url

    def filename(self, season: int | None = None) -> str:
        if self.default_filename:
            return self.default_filename.format(season=season or "all")
        return _safe_slug(self.source_id)


def list_historical_sources() -> list[HistoricalSource]:
    return [
        HistoricalSource(
            source_id="retrosheet_season_csvs",
            provider="retrosheet",
            title="Retrosheet Season CSVs",
            primary_use=(
                "Game-level, team, player, pitching, fielding, and parsed play-by-play "
                "CSVs by season."
            ),
            method="http_zip",
            url="https://www.retrosheet.org/downloads/{season}/{season}csvs.zip",
            default_filename="{season}csvs.zip",
            local_subdir="retrosheet/season_csvs",
            coverage="Parameterized by season; Retrosheet currently lists seasons through 2025.",
            license_notes="Retrosheet requires attribution and disclaims accuracy guarantees.",
            notes=(
                "Best first source for leakage-safe historical backtests without "
                "downloading the full archive."
            ),
            requires_season=True,
        ),
        HistoricalSource(
            source_id="retrosheet_game_logs",
            provider="retrosheet",
            title="Retrosheet Game Logs",
            primary_use=(
                "Season-level game logs with date, score, team, park, attendance, "
                "linescore, umpire, starter, and box-score context."
            ),
            method="http_zip",
            url="https://www.retrosheet.org/gamelogs/gl{season}.zip",
            default_filename="gl{season}.zip",
            local_subdir="retrosheet/game_logs",
            coverage=(
                "Parameterized by season; Retrosheet currently lists individual game "
                "logs from 1871-2025."
            ),
            license_notes="Retrosheet requires attribution and disclaims accuracy guarantees.",
            notes=(
                "Best lightweight game-level label/source table for 2016-2025 "
                "walk-forward backtests."
            ),
            requires_season=True,
            materialize_extensions=(".txt",),
            csv_has_header=False,
        ),
        HistoricalSource(
            source_id="retrosheet_regular_games",
            provider="retrosheet",
            title="Retrosheet Regular Season Game Set",
            primary_use=(
                "Simplified regular-season game set across Retrosheet's full compiled "
                "history."
            ),
            method="http_zip",
            url="https://www.retrosheet.org/downloads/regular.zip",
            default_filename="regular.zip",
            local_subdir="retrosheet/regular_games",
            coverage="Regular season games from 1898-2025, including tiebreaker playoffs.",
            license_notes="Retrosheet requires attribution and disclaims accuracy guarantees.",
            notes="Large archive; use season CSVs first for V1 backtests.",
        ),
        HistoricalSource(
            source_id="chadwick_register",
            provider="github",
            title="Chadwick Register",
            primary_use=(
                "Player/person identity mapping across MLBAM, Retrosheet, Baseball "
                "Reference, FanGraphs, and more."
            ),
            method="github_zip",
            url="https://github.com/chadwickbureau/register/archive/refs/heads/master.zip",
            default_filename="chadwick_register_master.zip",
            local_subdir="github/chadwick_register",
            coverage=(
                "Public register history from 2016 onward; current public extract "
                "updates periodically."
            ),
            license_notes="Open Data Commons Attribution License.",
            notes="Use this as the ID glue between Statcast, Retrosheet, and box-score sources.",
        ),
        HistoricalSource(
            source_id="chadwick_retrosheet",
            provider="github",
            title="Chadwick Enhanced Retrosheet",
            primary_use="GitHub-hosted enhanced Retrosheet data mirror.",
            method="github_zip",
            url="https://github.com/chadwickbureau/retrosheet/archive/refs/heads/master.zip",
            default_filename="chadwick_retrosheet_master.zip",
            local_subdir="github/chadwick_retrosheet",
            coverage="Repository mirror of enhanced Retrosheet data.",
            license_notes=(
                "Check repository and Retrosheet attribution terms before production "
                "redistribution."
            ),
            notes="Secondary source for reproducible GitHub snapshots.",
        ),
        HistoricalSource(
            source_id="chadwick_retrosplits",
            provider="github",
            title="Chadwick Retrosplits",
            primary_use="Aggregated and disaggregated MLB playing data derived from Retrosheet.",
            method="github_zip",
            url="https://github.com/chadwickbureau/retrosplits/archive/refs/heads/master.zip",
            default_filename="chadwick_retrosplits_master.zip",
            local_subdir="github/chadwick_retrosplits",
            coverage="Major League Baseball split data derived from Retrosheet files.",
            license_notes=(
                "Check repository and Retrosheet attribution terms before production "
                "redistribution."
            ),
            notes="Useful for fast historical baselines before pitch-level feature expansion.",
        ),
        HistoricalSource(
            source_id="kaggle_mlb_statcast_snapshot",
            provider="kaggle",
            title="Kaggle MLB Statcast Data",
            primary_use="Supplemental historical pitch-level Statcast snapshot.",
            method="kaggle_dataset",
            url="https://www.kaggle.com/datasets/s903124/mlb-statcast-data",
            local_subdir="kaggle/mlb_statcast_data",
            coverage="Dataset snapshot; verify exact seasons after download.",
            license_notes="Kaggle listing license should be verified before production use.",
            auth_env=("KAGGLE_USERNAME", "KAGGLE_KEY"),
            kaggle_dataset="s903124/mlb-statcast-data",
            notes="Supplement only; pybaseball/Statcast remains the reproducible primary pull.",
        ),
        HistoricalSource(
            source_id="kaggle_mlb_vegas_odds",
            provider="kaggle",
            title="Kaggle MLB Vegas Odds Data",
            primary_use=(
                "Free-first historical MLB moneyline, run-line, totals, and result "
                "odds data for closing-line backtests."
            ),
            method="kaggle_dataset",
            url="https://www.kaggle.com/datasets/christophertreasure/major-league-baseball-vegas-data",
            local_subdir="kaggle/mlb_vegas_odds",
            coverage="CSV snapshot observed locally with MLB seasons 2012-2021.",
            license_notes=(
                "Kaggle listing reports an 'other' license; use for local research "
                "and verify terms before redistribution."
            ),
            auth_env=("KAGGLE_USERNAME", "KAGGLE_KEY"),
            kaggle_dataset="christophertreasure/major-league-baseball-vegas-data",
            notes=(
                "Primary free V1 odds-history source. It does not solve the 2022-2025 "
                "historical closing-line gap."
            ),
        ),
        HistoricalSource(
            source_id="sbro_mlb_odds_archive",
            provider="sportsbook_reviews_online",
            title="Sportsbook Reviews Online MLB Odds Archive",
            primary_use=(
                "Season XLSX files with historical scores plus opening and closing "
                "moneylines, run lines, and totals."
            ),
            method="http_file",
            url=(
                "https://www.sportsbookreviewsonline.com/wp-content/uploads/"
                "sportsbookreviewsonline_com_737/mlb-odds-{season}.xlsx"
            ),
            default_filename="mlb-odds-{season}.xlsx",
            local_subdir="sportsbook_reviews_online/mlb_odds_archive",
            coverage="Season XLSX files listed for 2010-2021; archive is no longer updated.",
            license_notes=(
                "Public archive; verify terms before redistribution. Use as a local "
                "research cross-check source."
            ),
            notes=(
                "Secondary free source. Includes run-line odds that are ingested but "
                "not simulated until a run-margin model exists."
            ),
            requires_season=True,
            materialize_csv=False,
            materialize_extensions=(".xlsx",),
        ),
        HistoricalSource(
            source_id="kaggle_umpire_scorecards",
            provider="kaggle",
            title="Kaggle MLB Umpire Scorecards 2015-2022",
            primary_use=(
                "Historical home-plate umpire accuracy, run impact, and strike-zone "
                "tendency context."
            ),
            method="kaggle_dataset",
            url="https://www.kaggle.com/datasets/mattop/mlb-baseball-umpire-scorecards-2015-2022",
            local_subdir="kaggle/umpire_scorecards",
            coverage="2015-2022 MLB seasons.",
            license_notes="CC0 Public Domain per Kaggle listing.",
            auth_env=("KAGGLE_USERNAME", "KAGGLE_KEY"),
            kaggle_dataset="mattop/mlb-baseball-umpire-scorecards-2015-2022",
            notes="Good supplemental feature source for totals/run-environment models.",
        ),
        HistoricalSource(
            source_id="pybaseball_statcast_range",
            provider="pybaseball",
            title="pybaseball Statcast Range",
            primary_use=(
                "Reproducible pitch-level Statcast pulls from Baseball Savant by date "
                "range."
            ),
            method="pybaseball_statcast",
            url="https://github.com/jldbc/pybaseball",
            local_subdir="pybaseball/statcast",
            coverage=(
                "Statcast-era data; strongest from 2015 onward for batted-ball quality "
                "features."
            ),
            license_notes=(
                "Follow Baseball Savant/MLB data usage expectations and respectful "
                "request cadence."
            ),
            notes=(
                "Use smaller chunks and cache aggressively; this is the primary "
                "pitch-level historical path."
            ),
            requires_date_range=True,
        ),
    ]


def get_historical_source(source_id: str) -> HistoricalSource:
    for source in list_historical_sources():
        if source.source_id == source_id:
            return source
    available = ", ".join(source.source_id for source in list_historical_sources())
    raise HistoricalSourceError(f"Unknown historical source '{source_id}'. Available: {available}")


def ingest_historical_source(
    source_id: str,
    settings: Settings,
    *,
    season: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    extract: bool = True,
    materialize: bool = True,
) -> dict[str, Any]:
    source = get_historical_source(source_id)
    run_started = datetime.now(timezone.utc)
    run_dir = _run_dir(settings.data_dir, source, run_started, season, start_date, end_date)
    downloads_dir = run_dir / "downloads"
    extracted_dir = run_dir / "extracted"
    downloads_dir.mkdir(parents=True, exist_ok=True)

    if source.requires_date_range and (start_date is None or end_date is None):
        raise HistoricalSourceError(f"{source.source_id} requires --start-date and --end-date")

    result: dict[str, Any] = {
        "source": asdict(source),
        "run_dir": str(run_dir),
        "started_at": run_started.isoformat(),
        "params": {
            "season": season,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "extract": extract,
            "materialize": materialize,
        },
        "downloaded_artifacts": [],
        "extracted_artifacts": [],
        "duckdb_tables": [],
    }

    if source.method in {"http_zip", "github_zip", "http_file"}:
        artifact = _download_http_source(source, downloads_dir, season=season)
        result["downloaded_artifacts"].append(_artifact_record(artifact))
        if extract and source.method != "http_file":
            result["extracted_artifacts"].extend(
                _artifact_record(path) for path in _safe_extract_zip(artifact, extracted_dir)
            )
    elif source.method == "kaggle_dataset":
        result["downloaded_artifacts"].extend(
            _artifact_record(path)
            for path in _download_kaggle_source(source, downloads_dir, extract=extract)
        )
        if extract:
            result["extracted_artifacts"].extend(
                _artifact_record(path) for path in _discover_files(downloads_dir)
            )
    elif source.method == "pybaseball_statcast":
        artifact = _fetch_pybaseball_statcast(source, downloads_dir, start_date, end_date)
        result["downloaded_artifacts"].append(_artifact_record(artifact))
    else:
        raise HistoricalSourceError(f"Unsupported source method: {source.method}")

    if materialize and source.materialize_csv:
        csv_root = extracted_dir if extracted_dir.exists() else downloads_dir
        csv_paths = _discover_materializable_files(csv_root, source.materialize_extensions)
        result["duckdb_tables"] = materialize_csv_files_to_duckdb(
            csv_paths,
            settings.duckdb_path,
            table_prefix=f"raw_{source.source_id}",
            header=source.csv_has_header,
        )

    result["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_manifest(run_dir, result)
    return result


def check_historical_source_connection(
    source_id: str,
    settings: Settings,
    *,
    season: int | None = None,
) -> dict[str, Any]:
    source = get_historical_source(source_id)
    if source.method in {"http_zip", "github_zip", "http_file"}:
        url = source.resolved_url(season)
        request = Request(url, method="HEAD", headers={"User-Agent": _HTTP_USER_AGENT})
        try:
            with urlopen(request, timeout=30) as response:
                return {
                    "source_id": source.source_id,
                    "provider": source.provider,
                    "ok": 200 <= response.status < 400,
                    "status": response.status,
                    "url": response.url,
                    "content_type": response.headers.get("content-type"),
                    "content_length": response.headers.get("content-length"),
                }
        except Exception:
            request = Request(url, headers={"User-Agent": _HTTP_USER_AGENT})
            with urlopen(request, timeout=30) as response:
                return {
                    "source_id": source.source_id,
                    "provider": source.provider,
                    "ok": 200 <= response.status < 400,
                    "status": response.status,
                    "url": response.url,
                    "content_type": response.headers.get("content-type"),
                    "content_length": response.headers.get("content-length"),
                }
    if source.method == "kaggle_dataset":
        if not settings.kaggle_username or not settings.kaggle_key:
            raise HistoricalSourceError("KAGGLE_USERNAME and KAGGLE_KEY are required")
        if not source.kaggle_dataset:
            raise HistoricalSourceError(f"{source.source_id} is missing kaggle_dataset metadata")
        try:
            from kaggle.api.kaggle_api_extended import KaggleApi
        except ImportError as exc:
            raise HistoricalSourceError(
                "kaggle is required for Kaggle source checks. "
                "Run `pip install -e \".[dev]\"` first."
            ) from exc

        api = KaggleApi()
        api.authenticate()
        listing = api.dataset_list_files(source.kaggle_dataset)
        files = []
        for item in getattr(listing, "files", []) or []:
            files.append(
                {
                    "name": getattr(item, "name", str(item)),
                    "size": getattr(item, "totalBytes", None),
                    "creation_date": getattr(item, "creationDate", None),
                }
            )
        return {
            "source_id": source.source_id,
            "provider": source.provider,
            "ok": True,
            "dataset": source.kaggle_dataset,
            "files": files,
        }
    if source.method == "pybaseball_statcast":
        try:
            import pybaseball
        except ImportError as exc:
            raise HistoricalSourceError(
                "pybaseball is required for Statcast source checks. "
                "Run `pip install -e \".[dev]\"` first."
            ) from exc
        return {
            "source_id": source.source_id,
            "provider": source.provider,
            "ok": True,
            "package_version": getattr(pybaseball, "__version__", "unknown"),
        }
    raise HistoricalSourceError(f"Unsupported source method: {source.method}")


def materialize_csv_files_to_duckdb(
    csv_paths: list[Path],
    duckdb_path: Path,
    *,
    table_prefix: str,
    header: bool = True,
) -> list[dict[str, Any]]:
    if not csv_paths:
        return []
    try:
        import duckdb
    except ImportError as exc:
        raise HistoricalSourceError(
            "duckdb is required to materialize historical CSV files"
        ) from exc

    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    tables: list[dict[str, Any]] = []
    with duckdb.connect(str(duckdb_path)) as conn:
        for csv_path in csv_paths:
            table_name = _safe_table_name(f"{table_prefix}_{csv_path.stem}")
            header_sql = "true" if header else "false"
            conn.execute(
                f"""
                CREATE OR REPLACE TABLE "{table_name}" AS
                SELECT *
                FROM read_csv_auto(
                    ?,
                    header = {header_sql},
                    all_varchar = true,
                    filename = true,
                    ignore_errors = true
                )
                """,
                [str(csv_path)],
            )
            row_count = conn.execute(f'SELECT count(*) FROM "{table_name}"').fetchone()[0]
            tables.append(
                {
                    "table": table_name,
                    "rows": int(row_count),
                    "source_path": str(csv_path),
                }
            )
    return tables


def _download_http_source(
    source: HistoricalSource,
    target_dir: Path,
    *,
    season: int | None,
) -> Path:
    url = source.resolved_url(season)
    target = target_dir / source.filename(season)
    request = Request(url, headers={"User-Agent": _HTTP_USER_AGENT})
    with urlopen(request, timeout=120) as response, target.open("wb") as output:
        shutil.copyfileobj(response, output)
    return target


def _download_kaggle_source(
    source: HistoricalSource,
    target_dir: Path,
    *,
    extract: bool,
) -> list[Path]:
    if not source.kaggle_dataset:
        raise HistoricalSourceError(f"{source.source_id} is missing kaggle_dataset metadata")
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi
    except ImportError as exc:
        raise HistoricalSourceError(
            "kaggle is required for Kaggle datasets. Run `pip install -e \".[dev]\"` first."
        ) from exc

    api = KaggleApi()
    api.authenticate()
    before = {path.resolve() for path in _discover_files(target_dir)}
    api.dataset_download_files(
        source.kaggle_dataset,
        path=str(target_dir),
        unzip=extract,
        quiet=False,
    )
    after = _discover_files(target_dir)
    new_files = [path for path in after if path.resolve() not in before]
    return new_files or after


def _fetch_pybaseball_statcast(
    source: HistoricalSource,
    target_dir: Path,
    start_date: date | None,
    end_date: date | None,
) -> Path:
    if start_date is None or end_date is None:
        raise HistoricalSourceError(f"{source.source_id} requires start_date and end_date")
    try:
        from pybaseball import cache, statcast
    except ImportError as exc:
        raise HistoricalSourceError(
            "pybaseball is required for Statcast range pulls. "
            "Run `pip install -e \".[dev]\"` first."
        ) from exc

    cache.enable()
    frame = statcast(start_dt=start_date.isoformat(), end_dt=end_date.isoformat(), verbose=False)
    target = target_dir / f"statcast_{start_date.isoformat()}_{end_date.isoformat()}.csv.gz"
    with gzip.open(target, "wt", newline="") as output:
        frame.to_csv(output, index=False)
    return target


def _safe_extract_zip(zip_path: Path, target_dir: Path) -> list[Path]:
    target_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    root = target_dir.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            destination = (target_dir / member.filename).resolve()
            try:
                destination.relative_to(root)
            except ValueError:
                raise HistoricalSourceError(f"Unsafe path in zip archive: {member.filename}")
            archive.extract(member, target_dir)
            if destination.is_file():
                extracted.append(destination)
    return extracted


def _run_dir(
    data_dir: Path,
    source: HistoricalSource,
    run_started: datetime,
    season: int | None,
    start_date: date | None,
    end_date: date | None,
) -> Path:
    suffix_parts = [run_started.strftime("%Y%m%dT%H%M%SZ")]
    if season:
        suffix_parts.append(str(season))
    if start_date and end_date:
        suffix_parts.append(f"{start_date.isoformat()}_{end_date.isoformat()}")
    return data_dir / "historical" / source.local_subdir / "_".join(suffix_parts)


def _write_manifest(run_dir: Path, result: dict[str, Any]) -> None:
    (run_dir / "manifest.json").write_text(json.dumps(result, indent=2, sort_keys=True))


def _discover_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(path for path in root.rglob("*") if path.is_file())


def _discover_materializable_files(root: Path, extensions: tuple[str, ...]) -> list[Path]:
    lowered_extensions = tuple(extension.lower() for extension in extensions)
    return [
        path
        for path in _discover_files(root)
        if path.name.lower().endswith(lowered_extensions)
    ]


def _artifact_record(path: Path) -> dict[str, Any]:
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": _sha256(path),
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", value).strip("_").lower()


def _safe_table_name(value: str) -> str:
    table_name = re.sub(r"[^a-zA-Z0-9_]+", "_", value).strip("_").lower()
    table_name = re.sub(r"_+", "_", table_name)
    if not table_name:
        raise HistoricalSourceError("Cannot create empty DuckDB table name")
    if table_name[0].isdigit():
        table_name = f"t_{table_name}"
    return table_name[:63]


_HTTP_USER_AGENT = "Mozilla/5.0 (compatible; codex-mlb-betting-bot/0.1)"
