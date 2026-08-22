#!/usr/bin/env python3
"""Initialize or rotate local-only database and worker credentials without printing them."""

from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_PATH = ROOT / ".env"
DEFAULT_EXAMPLE_PATH = ROOT / ".env.example"


def initialize_env(
    env_path: Path = DEFAULT_ENV_PATH,
    example_path: Path = DEFAULT_EXAMPLE_PATH,
) -> None:
    if env_path.exists():
        raise RuntimeError(f"Refusing to overwrite existing {env_path}")
    text = example_path.read_text()
    values = _parse_env(text)
    password = secrets.token_urlsafe(32)
    worker_secret = secrets.token_hex(32)
    user = values.get("POSTGRES_USER") or "mlb_bot"
    database = values.get("POSTGRES_DB") or "mlb_betting"
    database_url = _local_database_url(user, password, database)
    _atomic_write(
        env_path,
        _replace_values(
            text,
            {
                "DATABASE_URL": database_url,
                "POSTGRES_PASSWORD": password,
                "LOCAL_WORKER_SECRET": worker_secret,
            },
        ),
    )


def rotate_env(env_path: Path = DEFAULT_ENV_PATH) -> None:
    if not env_path.exists():
        raise RuntimeError(f"Missing {env_path}; initialize it first")
    text = env_path.read_text()
    values = _parse_env(text)
    current_database_url = values.get("DATABASE_URL") or ""
    if not current_database_url:
        raise RuntimeError("DATABASE_URL is required to rotate an initialized database")
    role = values.get("POSTGRES_USER") or unquote(urlsplit(current_database_url).username or "")
    if not role:
        raise RuntimeError("POSTGRES_USER or a DATABASE_URL username is required")

    password = secrets.token_urlsafe(32)
    worker_secret = secrets.token_hex(32)
    updated = _replace_values(
        text,
        {
            "DATABASE_URL": _replace_url_password(current_database_url, password),
            "POSTGRES_PASSWORD": password,
            "LOCAL_WORKER_SECRET": worker_secret,
        },
    )
    recovery_path = env_path.with_name(f"{env_path.name}.next")
    if recovery_path.exists():
        raise RuntimeError(f"Refusing to overwrite recovery file {recovery_path}")
    _atomic_write(recovery_path, updated)

    try:
        import psycopg
        from psycopg import sql

        with psycopg.connect(current_database_url) as connection:
            connection.execute(
                sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(
                    sql.Identifier(role),
                    sql.Literal(password),
                )
            )
        os.replace(recovery_path, env_path)
        os.chmod(env_path, 0o600)
    except Exception:
        # If the database commit succeeded immediately before an interruption,
        # .env.next intentionally remains as the recovery credential file.
        raise


def _parse_env(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        result[key] = value
    return result


def _replace_values(text: str, replacements: dict[str, str]) -> str:
    remaining = dict(replacements)
    lines: list[str] = []
    for line in text.splitlines():
        key = line.split("=", 1)[0] if "=" in line and not line.lstrip().startswith("#") else None
        if key in remaining:
            lines.append(f"{key}={remaining.pop(key)}")
        else:
            lines.append(line)
    lines.extend(f"{key}={value}" for key, value in remaining.items())
    return "\n".join(lines) + "\n"


def _local_database_url(user: str, password: str, database: str) -> str:
    return (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@localhost:5432/{quote(database, safe='')}"
    )


def _replace_url_password(database_url: str, password: str) -> str:
    parsed = urlsplit(database_url)
    user = unquote(parsed.username or "")
    host = parsed.hostname or ""
    if not user or not host:
        raise RuntimeError("DATABASE_URL must include a username and host")
    formatted_host = f"[{host}]" if ":" in host else host
    port = f":{parsed.port}" if parsed.port is not None else ""
    netloc = f"{quote(user, safe='')}:{quote(password, safe='')}@{formatted_host}{port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _atomic_write(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("init", "rotate"))
    args = parser.parse_args()
    if args.operation == "init":
        initialize_env()
        print("Created mode-0600 .env with generated local credentials.")
    else:
        rotate_env()
        print("Rotated database and worker credentials; recreate worker services now.")


if __name__ == "__main__":
    main()
