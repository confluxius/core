import asyncio
import logging

import pytest
from net import free_port, wait_until
from test_app import RecordingPlatform, run_app
from test_app_auth import web_config
from test_auth_service import PASSWORD, START, code_of, first_operator, rig, run

from confluxius.auth import SETUP_CODE_FILE
from confluxius.backup_keeper import BackupKeeper
from confluxius.core.clock import FakeClock
from confluxius.core.credentials import MIN_PASSWORD_LENGTH, AuthError, Role, _derive
from confluxius.storage import auth as store
from confluxius.storage.backup_key import KEY_FILE, KeyFileError, unwrap_key

__all__ = ["rig"]
NEW = "ein ganz neues Passwort"


class Spy:
    def __init__(self, result=True, error=None):
        self.calls, self.renewed, self.result, self.error = [], 0, result, error

    def seen(self, user_id, password, password_hash):
        self.calls.append((user_id, password, password_hash))
        if self.error is not None:
            raise self.error
        return self.result

    def key_renewed(self):
        asyncio.get_running_loop()  # raises outside the loop
        self.renewed += 1

    def connect(self, service):
        service.password_seen = self.seen
        service.key_renewed = self.key_renewed


async def stored(rig, name):
    return await rig.database.call(lambda conn: store.get_user(conn, name))


def test_a_new_wrap_means_a_new_key(tmp_path):
    keeper = BackupKeeper(tmp_path, FakeClock(START))
    assert keeper.current() is None and keeper.problem() is None
    assert keeper.password_seen(1, "erstes Passwort!", "hash-1") is True
    first = keeper.current()
    assert keeper.password_seen(1, "erstes Passwort!", "hash-1") is False
    assert keeper.password_seen(1, "zweites Passwort", "hash-2") is True
    assert keeper.current().key != first.key and keeper.current().key_id != first.key_id


@pytest.mark.parametrize("content", [b"", b"{", b'{"key": 1}', b"\xff\xfe", b"[]"])
def test_a_garbled_key_file_is_named_and_replaced(tmp_path, content):
    (tmp_path / KEY_FILE).write_bytes(content)
    keeper = BackupKeeper(tmp_path, FakeClock(START))
    assert keeper.current() is None and keeper.problem() == "key_unreadable"
    assert keeper.password_seen(1, "erstes Passwort!", "hash-1") is True
    assert keeper.problem() is None and keeper.current() is not None


def test_setup_login_and_password_changes_of_the_first_operator_are_passed_on(rig):
    async def scenario(rig):
        spy = Spy()
        service = await rig.open()
        spy.connect(service)
        await service.setup(code_of(rig), "admin", PASSWORD)
        first = await stored(rig, "admin")
        assert spy.calls == [(first.id, PASSWORD, first.password)]
        _token, principal, _ = await service.login("admin", PASSWORD)
        assert spy.calls[-1] == (first.id, PASSWORD, first.password)
        await service.change_own_password(principal, PASSWORD, NEW)
        assert spy.calls[-1] == (first.id, NEW, (await stored(rig, "admin")).password)
        await service.update_user("admin", password=PASSWORD)
        assert spy.calls[-1] == (first.id, PASSWORD, (await stored(rig, "admin")).password)
        assert len(spy.calls) == 4 and spy.renewed == 4

    run(rig, scenario)


def test_others_are_not_passed_on_until_they_are_the_first_operator(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("zwei", PASSWORD, Role.OPERATOR)
        await service.create_user("leser", PASSWORD, Role.VIEWER)
        spy = Spy()
        spy.connect(service)
        await service.login("zwei", PASSWORD)
        await service.login("leser", PASSWORD)
        with pytest.raises(AuthError):
            await service.login("admin", "ganz falsches Passwort")
        assert spy.calls == []
        await service.update_user("admin", disabled=True)
        await service.login("zwei", PASSWORD)
        assert [c[0] for c in spy.calls] == [(await stored(rig, "zwei")).id]

    run(rig, scenario)


def test_nothing_renewed_means_no_notice(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        spy = Spy(result=False)
        spy.connect(service)
        await service.login("admin", PASSWORD)
        assert len(spy.calls) == 1 and spy.renewed == 0

    run(rig, scenario)


def test_a_failing_key_write_never_fails_the_login_and_logs_only_the_type(rig, caplog):
    async def scenario(rig):
        service = await first_operator(rig)
        spy = Spy(error=OSError("secret path /x"))
        spy.connect(service)
        token, _, _ = await service.login("admin", PASSWORD)
        assert token and spy.renewed == 0

    with caplog.at_level(logging.WARNING, logger="confluxius.auth"):
        run(rig, scenario)
    messages = [r.getMessage() for r in caplog.records]
    assert "backup key not updated: OSError" in messages
    assert not any("secret path" in m or PASSWORD in m for m in messages)


def test_after_a_change_only_the_new_password_opens_the_key(rig):
    async def scenario(rig):
        service = await rig.open()
        keeper = BackupKeeper(rig.tmp_path, rig.clock)
        service.password_seen = keeper.password_seen
        await service.setup(code_of(rig), "admin", PASSWORD)
        _, principal, _ = await service.login("admin", PASSWORD)
        await service.change_own_password(principal, PASSWORD, NEW)
        key = keeper.current()
        assert unwrap_key(key.wrap, key.key_id, NEW) == key.key
        with pytest.raises(KeyFileError):
            unwrap_key(key.wrap, key.key_id, PASSWORD)

    run(rig, scenario)


def test_new_passwords_need_12_characters_and_old_shorter_ones_still_sign_in(rig):
    async def scenario(rig):
        assert MIN_PASSWORD_LENGTH == 12
        service = await first_operator(rig)
        with pytest.raises(AuthError, match="password_too_short"):
            await service.create_user("kurz", "e" * 11, Role.VIEWER)
        await service.create_user("lang", "e" * 12, Role.VIEWER)
        salt = b"s" * 16
        old = f"scrypt$16384$8$1${salt.hex()}${_derive('zehnzeiche', salt, 16384, 8, 1).hex()}"
        await rig.database.call(
            lambda conn: store.insert_user(conn, "alt", "viewer", old, "2026-01-01T00:00:00Z")
        )
        token, _, _ = await service.login("alt", "zehnzeiche")
        assert token

    run(rig, scenario)


def test_the_running_platform_writes_the_key_at_the_first_setup(tmp_path):
    platform = RecordingPlatform(tmp_path)
    web_config(platform, free_port())

    async def during(app):
        await wait_until(lambda: app.auth is not None and app.auth.setup_pending)
        code = (platform.data_dir / SETUP_CODE_FILE).read_text(encoding="utf-8")
        await app.auth.setup(code, "admin", PASSWORD)
        assert app.backup_keeper.current() is not None

    _, code, _, _ = run_app(platform, during, start_web=True)

    assert code == 0 and (platform.data_dir / KEY_FILE).exists()
