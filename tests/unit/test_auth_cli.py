import asyncio
import io
import json

import pytest

from confluxius.__main__ import main
from confluxius.auth import SETUP_CODE_FILE, AuthService
from confluxius.core.clock import FakeClock
from confluxius.storage.auth import AUTH_DB, AUTH_MIGRATIONS
from confluxius.storage.database import Database

PASSWORD = "correct horse"


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    monkeypatch.setenv("CONFLUXIUS_DATA_DIR", str(folder))
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path / "config"))
    return folder


def setup_cli(monkeypatch, name, password=PASSWORD):
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))
    return main(["auth", "setup", "--name", name, "--password-stdin"])


def login(folder, name, password):
    async def scenario():
        db = Database(
            folder / AUTH_DB, migrations=AUTH_MIGRATIONS, thread_name="cli-check", recover=False
        )
        from datetime import UTC, datetime

        await db.open(datetime.now(UTC))
        try:
            service = AuthService(
                db, FakeClock(datetime.now(UTC)), session_hours=1, data_dir=folder
            )
            await service.start()
            return await service.login(name, password)
        finally:
            await db.close()

    return asyncio.run(scenario())


def test_cli_setup_creates_first_operator_and_login_works(data, monkeypatch, capsys):
    assert setup_cli(monkeypatch, "admin") == 0
    body = json.loads(capsys.readouterr().out)
    assert body == {"name": "admin", "role": "operator", "first_user": True}
    _token, principal, _ = login(data, "admin", PASSWORD)
    assert principal.role.value == "operator"


def test_cli_setup_removes_the_setup_code_file(data, monkeypatch):
    data.mkdir()
    (data / SETUP_CODE_FILE).write_text("AAAA-AAAA-AAAA\n", encoding="utf-8")
    assert setup_cli(monkeypatch, "admin") == 0
    assert not (data / SETUP_CODE_FILE).exists()


def test_cli_setup_can_add_a_replacement_operator_but_not_a_duplicate(data, monkeypatch, capsys):
    assert setup_cli(monkeypatch, "admin") == 0
    capsys.readouterr()
    assert setup_cli(monkeypatch, "second") == 0
    assert json.loads(capsys.readouterr().out)["first_user"] is False
    assert setup_cli(monkeypatch, "ADMIN") == 1
    assert "user_exists" in capsys.readouterr().err


def test_cli_short_password_error(data, monkeypatch, capsys):
    assert setup_cli(monkeypatch, "admin", "short") == 1
    assert "password_too_short" in capsys.readouterr().err


def test_cli_never_prints_the_password(data, monkeypatch, capsys):
    setup_cli(monkeypatch, "admin")
    captured = capsys.readouterr()
    assert PASSWORD not in captured.out and PASSWORD not in captured.err


def test_cli_reset_writes_new_code_only_while_no_user_exists(data, monkeypatch, capsys):
    assert main(["auth", "reset"]) == 0
    path = json.loads(capsys.readouterr().out)["setup_code_file"]
    assert (data / SETUP_CODE_FILE).read_text(encoding="utf-8").strip() != ""
    assert path.endswith(SETUP_CODE_FILE)
    setup_cli(monkeypatch, "admin")
    capsys.readouterr()
    assert main(["auth", "reset"]) == 1
    assert "users_exist" in capsys.readouterr().err


def test_auth_setup_of_the_first_operator_writes_the_backup_key(data, monkeypatch):
    assert setup_cli(monkeypatch, "admin") == 0
    first = (data / "backup-key.json").read_bytes()
    assert setup_cli(monkeypatch, "zwei") == 0
    assert (data / "backup-key.json").read_bytes() == first
