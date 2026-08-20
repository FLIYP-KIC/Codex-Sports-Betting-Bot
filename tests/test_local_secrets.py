import importlib.util
import stat
from pathlib import Path
from urllib.parse import unquote, urlsplit


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "local_secrets.py"
SPEC = importlib.util.spec_from_file_location("local_secrets", SCRIPT)
assert SPEC and SPEC.loader
local_secrets = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local_secrets)


def test_initialize_env_generates_synchronized_unprinted_credentials(tmp_path) -> None:
    example = tmp_path / ".env.example"
    target = tmp_path / ".env"
    example.write_text(
        "DATABASE_URL=\nPOSTGRES_DB=mlb_betting\nPOSTGRES_USER=mlb_bot\n"
        "POSTGRES_PASSWORD=\nLOCAL_WORKER_SECRET=\nTHE_ODDS_API_KEY=\n"
    )

    local_secrets.initialize_env(target, example)

    values = local_secrets._parse_env(target.read_text())
    parsed_url = urlsplit(values["DATABASE_URL"])
    assert unquote(parsed_url.password or "") == values["POSTGRES_PASSWORD"]
    assert len(values["POSTGRES_PASSWORD"]) >= 32
    assert len(values["LOCAL_WORKER_SECRET"]) >= 32
    assert values["THE_ODDS_API_KEY"] == ""
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_initialize_env_refuses_to_overwrite_existing_file(tmp_path) -> None:
    target = tmp_path / ".env"
    target.write_text("existing=true\n")

    try:
        local_secrets.initialize_env(target, tmp_path / ".env.example")
    except RuntimeError as exc:
        assert "Refusing to overwrite" in str(exc)
    else:
        raise AssertionError("expected an overwrite refusal")


def test_replace_url_password_preserves_encoded_connection_fields() -> None:
    updated = local_secrets._replace_url_password(
        "postgresql://mlb_bot:old@localhost:5432/mlb_betting?sslmode=disable",
        "new/value?",
    )

    parsed = urlsplit(updated)
    assert unquote(parsed.password or "") == "new/value?"
    assert parsed.query == "sslmode=disable"
