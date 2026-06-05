from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Any


MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "infra" / "postgres" / "migrations"


class PostgresStore:
    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("DATABASE_URL is required")
        self.database_url = database_url

    def run_migrations(self, migrations_dir: Path = MIGRATIONS_DIR) -> None:
        with self._connect() as conn:
            for path in sorted(migrations_dir.glob("*.sql")):
                conn.execute(path.read_text())

    def save_raw_payload(
        self,
        provider: str,
        endpoint: str,
        params: dict[str, Any],
        payload: dict[str, Any],
    ) -> int:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO raw_provider_payloads (provider, endpoint, params, payload)
                VALUES (%s, %s, %s::jsonb, %s::jsonb)
                RETURNING id
                """,
                (provider, endpoint, _json(params), _json(payload)),
            ).fetchone()
            return int(row[0])

    def upsert_games(self, games: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._connect() as conn:
            for game in games:
                conn.execute(
                    """
                    INSERT INTO games (
                        mlb_game_pk, game_date, start_time, venue_name, status,
                        home_team_id, away_team_id, home_team_name, away_team_name,
                        home_score, away_score, probable_home_pitcher_id,
                        probable_away_pitcher_id, metadata, updated_at
                    )
                    VALUES (
                        %(mlb_game_pk)s, %(game_date)s, %(start_time)s, %(venue_name)s,
                        %(status)s, %(home_team_id)s, %(away_team_id)s,
                        %(home_team_name)s, %(away_team_name)s, %(home_score)s,
                        %(away_score)s, %(probable_home_pitcher_id)s,
                        %(probable_away_pitcher_id)s, %(metadata)s::jsonb, now()
                    )
                    ON CONFLICT (mlb_game_pk) DO UPDATE SET
                        game_date = EXCLUDED.game_date,
                        start_time = EXCLUDED.start_time,
                        venue_name = EXCLUDED.venue_name,
                        status = EXCLUDED.status,
                        home_team_id = EXCLUDED.home_team_id,
                        away_team_id = EXCLUDED.away_team_id,
                        home_team_name = EXCLUDED.home_team_name,
                        away_team_name = EXCLUDED.away_team_name,
                        home_score = EXCLUDED.home_score,
                        away_score = EXCLUDED.away_score,
                        probable_home_pitcher_id = EXCLUDED.probable_home_pitcher_id,
                        probable_away_pitcher_id = EXCLUDED.probable_away_pitcher_id,
                        metadata = EXCLUDED.metadata,
                        updated_at = now()
                    """,
                    {**game, "metadata": _json(game.get("metadata") or {})},
                )
                count += 1
        return count

    def fetch_games(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_date:
            clauses.append("game_date >= %s")
            params.append(start_date)
        if end_date:
            clauses.append("game_date <= %s")
            params.append(end_date)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT mlb_game_pk, game_date, start_time, venue_name, status,
                       home_team_id, away_team_id, home_team_name, away_team_name,
                       home_score, away_score, probable_home_pitcher_id,
                       probable_away_pitcher_id, metadata
                FROM games
                {where}
                ORDER BY game_date, start_time NULLS LAST, mlb_game_pk
                """,
                params,
            ).fetchall()
        return [
            {
                "mlb_game_pk": row[0],
                "game_date": row[1].isoformat() if hasattr(row[1], "isoformat") else row[1],
                "start_time": row[2].isoformat() if hasattr(row[2], "isoformat") else row[2],
                "venue_name": row[3],
                "status": row[4],
                "home_team_id": row[5],
                "away_team_id": row[6],
                "home_team_name": row[7],
                "away_team_name": row[8],
                "home_score": row[9],
                "away_score": row[10],
                "probable_home_pitcher_id": row[11],
                "probable_away_pitcher_id": row[12],
                "metadata": row[13],
            }
            for row in rows
        ]

    def insert_model_run(self, payload: dict[str, Any]) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO model_runs (
                    model_name, model_version, target, train_start, train_end,
                    validation_start, validation_end, holdout_start, holdout_end,
                    metrics, artifact_uri
                )
                VALUES (
                    %(model_name)s, %(model_version)s, %(target)s, %(train_start)s,
                    %(train_end)s, %(validation_start)s, %(validation_end)s,
                    %(holdout_start)s, %(holdout_end)s, %(metrics)s::jsonb,
                    %(artifact_uri)s
                )
                RETURNING id
                """,
                {**payload, "metrics": _json(payload.get("metrics") or {})},
            ).fetchone()
            return str(row[0])

    def insert_backtest_run(
        self,
        name: str,
        config: dict[str, Any],
        metrics: dict[str, Any],
        *,
        model_run_id: str | None = None,
        status: str = "success",
    ) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO backtest_runs (
                    model_run_id, name, config, metrics, finished_at, status
                )
                VALUES (%s, %s, %s::jsonb, %s::jsonb, now(), %s)
                RETURNING id
                """,
                (model_run_id, name, _json(config), _json(metrics), status),
            ).fetchone()
            return str(row[0])

    def latest_backtest_run(self, name: str | None = None) -> dict[str, Any] | None:
        clauses: list[str] = []
        params: list[Any] = []
        if name:
            clauses.append("name = %s")
            params.append(name)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT id, model_run_id, name, config, metrics, started_at, finished_at, status
                FROM backtest_runs
                {where}
                ORDER BY started_at DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]),
            "model_run_id": str(row[1]) if row[1] else None,
            "name": row[2],
            "config": row[3],
            "metrics": row[4],
            "started_at": row[5].isoformat() if hasattr(row[5], "isoformat") else row[5],
            "finished_at": row[6].isoformat() if hasattr(row[6], "isoformat") else row[6],
            "status": row[7],
        }

    def latest_model_run(self, target: str | None = None) -> dict[str, Any] | None:
        clauses: list[str] = []
        params: list[Any] = []
        if target:
            clauses.append("target = %s")
            params.append(target)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT id, model_name, model_version, target, metrics, artifact_uri, created_at
                FROM model_runs
                {where}
                ORDER BY created_at DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]),
            "model_name": row[1],
            "model_version": row[2],
            "target": row[3],
            "metrics": row[4],
            "artifact_uri": row[5],
            "created_at": row[6].isoformat() if hasattr(row[6], "isoformat") else row[6],
        }

    def insert_predictions(
        self,
        model_run_id: str | None,
        predictions: Iterable[dict[str, Any]],
        as_of: datetime,
    ) -> int:
        count = 0
        with self._connect() as conn:
            for prediction in predictions:
                conn.execute(
                    """
                    INSERT INTO predictions (
                        model_run_id, mlb_game_pk, market, selection, probability,
                        expected_total, prediction, as_of
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                    """,
                    (
                        model_run_id,
                        prediction["mlb_game_pk"],
                        "moneyline",
                        prediction["moneyline_lean"],
                        prediction["home_win_probability"],
                        prediction["expected_total_runs"],
                        _json(prediction),
                        as_of,
                    ),
                )
                count += 1
        return count

    def insert_recommendation_card(self, card: dict[str, Any]) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO recommendation_cards (card_date, as_of, status, summary, card)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                RETURNING id
                """,
                (
                    card["card_date"],
                    card["as_of"],
                    card["status"],
                    card["summary"],
                    _json(card),
                ),
            ).fetchone()
            return str(row[0])

    def latest_recommendation_card(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT card
                FROM recommendation_cards
                ORDER BY card_date DESC, as_of DESC
                LIMIT 1
                """
            ).fetchone()
        return row[0] if row else None

    def insert_automation_run(
        self,
        source: str,
        task_id: str,
        status: str,
        request: dict[str, Any],
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO automation_runs (
                    source, task_id, status, request, result, error, finished_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, now())
                RETURNING id
                """,
                (source, task_id, status, _json(request), _json(result or {}), error),
            ).fetchone()
            return str(row[0])

    def insert_telegram_message(
        self,
        chat_id: str,
        message_type: str,
        text: str,
        status: str,
        telegram_message_id: str | None = None,
        error: str | None = None,
    ) -> int:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO telegram_messages (
                    chat_id, message_type, text, status, telegram_message_id, error
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (chat_id, message_type, text, status, telegram_message_id, error),
            ).fetchone()
            return int(row[0])

    def insert_historical_source_run(
        self,
        source_id: str,
        provider: str,
        status: str,
        params: dict[str, Any],
        result: dict[str, Any],
        artifact_uri: str | None = None,
        error: str | None = None,
    ) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO historical_source_runs (
                    source_id, provider, status, params, result, artifact_uri, error, finished_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, now())
                RETURNING id
                """,
                (
                    source_id,
                    provider,
                    status,
                    _json(params),
                    _json(result),
                    artifact_uri,
                    error,
                ),
            ).fetchone()
            return str(row[0])

    def insert_historical_source_artifacts(
        self,
        run_id: str,
        source_id: str,
        artifact_role: str,
        artifacts: Iterable[dict[str, Any]],
    ) -> int:
        count = 0
        with self._connect() as conn:
            for artifact in artifacts:
                conn.execute(
                    """
                    INSERT INTO historical_source_artifacts (
                        run_id, source_id, artifact_role, local_path, bytes, sha256, metadata
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        run_id,
                        source_id,
                        artifact_role,
                        artifact["path"],
                        artifact.get("bytes"),
                        artifact.get("sha256"),
                        _json(artifact.get("metadata") or {}),
                    ),
                )
                count += 1
        return count

    def _connect(self):
        import psycopg

        return psycopg.connect(self.database_url)


def _json(value: Any) -> str:
    return json.dumps(value, default=str)
