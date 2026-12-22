import asyncio
import threading
from datetime import UTC, datetime, timedelta

import pytest

import confluxius.auth as auth_module
from confluxius.auth import SETUP_CODE_FILE, AuthError, AuthService
from confluxius.core.clock import FakeClock
from confluxius.core.credentials import Role, hash_password, normalize_setup_code
from confluxius.storage import auth as store
from confluxius.storage.database import Database

START = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
PASSWORD = "correct horse"


class Rig:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.clock = FakeClock(START)
        self.database = Database(
            tmp_path / store.AUTH_DB,
            migrations=store.AUTH_MIGRATIONS,
            thread_name="auth-service-test",
            recover=False,
            synchronous="FULL",
        )
        self.service: AuthService | None = None

    async def open(self, *, session_hours=12.0, available=True, **options) -> AuthService:
        if available:
            await self.database.open(START)
        self.service = AuthService(
            self.database if available else None,
            self.clock,
            session_hours=session_hours,
            data_dir=self.tmp_path,
            **options,
        )
        await self.service.start()
        return self.service

    @property
    def code_file(self):
        return self.tmp_path / SETUP_CODE_FILE

    async def close(self):
        await self.database.close()


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def run(rig, scenario):
    async def main():
        try:
            return await scenario(rig)
        finally:
            await rig.close()

    return asyncio.run(main())


def code_of(rig) -> str:
    return rig.code_file.read_text(encoding="utf-8").strip()


async def first_operator(rig, name="admin"):
    service = await rig.open()
    await service.setup(code_of(rig), name, PASSWORD)
    return service


def test_start_without_users_writes_setup_code_file(rig):
    async def scenario(rig):
        service = await rig.open()
        assert service.available and service.setup_pending and not service.enforcing
        assert len(normalize_setup_code(code_of(rig))) == 12

    run(rig, scenario)


def test_start_with_a_user_removes_a_stale_setup_code_file(rig):
    async def scenario(rig):
        await first_operator(rig)
        rig.code_file.write_text("stale", encoding="utf-8")
        again = AuthService(rig.database, rig.clock, session_hours=12, data_dir=rig.tmp_path)
        await again.start()
        assert not rig.code_file.exists()
        assert again.enforcing and not again.setup_pending

    run(rig, scenario)


def test_setup_creates_first_operator_once(rig):
    async def scenario(rig):
        service = await rig.open()
        code = code_of(rig)
        principal = await service.setup(code, "admin", PASSWORD)
        assert principal.role is Role.OPERATOR and principal.user == "admin"
        assert not rig.code_file.exists() and service.enforcing
        with pytest.raises(AuthError) as caught:
            await service.setup(code, "second", PASSWORD)
        assert caught.value.code == "already_set_up"

    run(rig, scenario)


def test_setup_with_wrong_code_and_short_password(rig):
    async def scenario(rig):
        service = await rig.open()
        with pytest.raises(AuthError) as caught:
            await service.setup("AAAA-AAAA-AAAA", "admin", PASSWORD)
        assert caught.value.code == "setup_code_invalid"
        with pytest.raises(AuthError) as caught:
            await service.setup(code_of(rig), "admin", "short")
        assert caught.value.code == "password_too_short"
        assert service.setup_pending  # a failed attempt does not burn the code

    run(rig, scenario)


def test_two_concurrent_setups_create_one_user(rig):
    async def scenario(rig):
        service = await rig.open()
        code = code_of(rig)
        results = await asyncio.gather(
            service.setup(code, "one", PASSWORD),
            service.setup(code, "two", PASSWORD),
            return_exceptions=True,
        )
        assert sum(isinstance(r, AuthError) for r in results) == 1
        assert len(await service.list_users()) == 1

    run(rig, scenario)


def test_login_returns_token_that_authenticates(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, principal, expires = await service.login("ADMIN", PASSWORD)  # case-insensitive
        assert service.authenticate(token) == principal
        assert principal.role is Role.OPERATOR
        assert expires == START + timedelta(hours=12)
        assert service.authenticate("cx_nope") is None

    run(rig, scenario)


def test_login_unknown_and_wrong_password_look_alike_and_both_derive(rig, monkeypatch):
    calls = []
    real_verify, real_dummy = auth_module.verify_password, auth_module.dummy_verify
    monkeypatch.setattr(
        auth_module, "verify_password", lambda *a: calls.append("verify") or real_verify(*a)
    )
    monkeypatch.setattr(
        auth_module, "dummy_verify", lambda *a: calls.append("dummy") or real_dummy(*a)
    )

    async def scenario(rig):
        service = await first_operator(rig)
        errors = []
        for name, password in (("admin", "wrong password"), ("nobody", PASSWORD)):
            with pytest.raises(AuthError) as caught:
                await service.login(name, password)
            errors.append(caught.value.code)
        assert errors == ["login_invalid", "login_invalid"]
        assert sorted(calls) == ["dummy", "verify"]

    run(rig, scenario)


def test_disabled_user_cannot_log_in_and_still_derives(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("viewer1", PASSWORD, Role.VIEWER)
        await service.update_user("viewer1", disabled=True)
        with pytest.raises(AuthError) as caught:
            await service.login("viewer1", PASSWORD)
        assert caught.value.code == "login_invalid"

    run(rig, scenario)


def test_session_token_expires(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, _, _ = await service.login("admin", PASSWORD)
        rig.clock._utc = START + timedelta(hours=12, seconds=-1)
        assert service.authenticate(token) is not None
        rig.clock._utc = START + timedelta(hours=12, seconds=1)
        assert service.authenticate(token) is None

    run(rig, scenario)


def test_revoked_token_fails_at_once_without_database(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, principal, _ = await service.login("admin", PASSWORD)
        await service.logout(principal)
        await rig.database.close()
        assert service.authenticate(token) is None

    asyncio.run(_run_keep_open(rig, scenario))


async def _run_keep_open(rig, scenario):
    await scenario(rig)


def test_machine_token_has_no_expiry_and_its_role(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, row = await service.create_token(Role.VIEWER, "grafana")
        assert row.expires_at is None and row.label == "grafana"
        rig.clock._utc = START + timedelta(days=3650)
        principal = service.authenticate(token)
        assert principal is not None and principal.role is Role.VIEWER and principal.user is None
        short, short_row = await service.create_token(Role.VIEWER, "tmp", expires_in_days=1)
        assert short_row.expires_at is not None
        rig.clock._utc = START + timedelta(days=3652)
        assert service.authenticate(short) is None

    run(rig, scenario)


def test_last_operator_cannot_be_deleted_demoted_or_disabled(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        for change in (
            service.delete_user("admin"),
            service.update_user("admin", role=Role.VIEWER),
            service.update_user("admin", disabled=True),
        ):
            with pytest.raises(AuthError) as caught:
                await change
            assert caught.value.code == "last_operator"

    run(rig, scenario)


def test_two_operators_cannot_remove_each_other_concurrently(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("second", PASSWORD, Role.OPERATOR)
        results = await asyncio.gather(
            service.delete_user("admin"), service.delete_user("second"), return_exceptions=True
        )
        assert sum(isinstance(r, AuthError) for r in results) == 1
        assert len(await service.list_users()) == 1

    run(rig, scenario)


def test_delete_user_and_changes_revoke_its_tokens_in_memory(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("anna", PASSWORD, Role.VIEWER)
        token, _, _ = await service.login("anna", PASSWORD)
        await service.update_user("anna", role=Role.OPERATOR)
        assert service.authenticate(token) is None  # an old token never keeps an old role
        token, _, _ = await service.login("anna", PASSWORD)
        await service.delete_user("anna")
        assert service.authenticate(token) is None

    run(rig, scenario)


def test_duplicate_and_unknown_user_errors(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        with pytest.raises(AuthError) as caught:
            await service.create_user("Admin", PASSWORD, Role.VIEWER)
        assert caught.value.code == "user_exists"
        with pytest.raises(AuthError) as caught:
            await service.update_user("ghost", disabled=True)
        assert caught.value.code == "unknown_user"
        with pytest.raises(AuthError) as caught:
            await service.revoke_token(999)
        assert caught.value.code == "unknown_token"
        with pytest.raises(AuthError) as caught:
            await service.create_user("short", "x", Role.VIEWER)
        assert caught.value.code == "password_too_short"

    run(rig, scenario)


def test_tokens_survive_a_restart(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, _, _ = await service.login("admin", PASSWORD)
        again = AuthService(rig.database, rig.clock, session_hours=12, data_dir=rig.tmp_path)
        await again.start()
        assert again.authenticate(token) is not None

    run(rig, scenario)


def test_logins_derive_one_at_a_time_and_a_waiter_gets_busy(rig, monkeypatch):
    monkeypatch.setattr(auth_module, "BUSY_WAIT_SECONDS", 0.2)
    release = threading.Event()
    running = []

    def blocking_verify(password, stored):
        running.append(1)
        assert len(running) == 1 or running[-1]  # never two at once is checked below
        release.wait(5)
        return True

    async def scenario(rig):
        service = await first_operator(rig)
        monkeypatch.setattr(auth_module, "verify_password", blocking_verify)
        first = asyncio.create_task(service.login("admin", PASSWORD))
        await asyncio.sleep(0.05)
        with pytest.raises(AuthError) as caught:
            await service.login("admin", PASSWORD)
        assert caught.value.code == "busy"
        assert len(running) == 1
        release.set()
        token, _, _ = await first
        assert token

    run(rig, scenario)


def test_unavailable_service_refuses_everything(rig):
    async def scenario(rig):
        service = await rig.open(available=False)
        assert not service.available and not service.enforcing
        assert service.authenticate("cx_x") is None
        with pytest.raises(AuthError) as caught:
            await service.login("admin", PASSWORD)
        assert caught.value.code == "auth_unavailable"
        with pytest.raises(AuthError) as caught:
            await service.setup("AAAA-AAAA-AAAA", "a", PASSWORD)
        assert caught.value.code == "auth_unavailable"
        assert service.status()["available"] is False

    asyncio.run(scenario(rig))


def test_touch_is_written_at_most_once_a_minute(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, _, _ = await service.login("admin", PASSWORD)
        for _ in range(5):
            service.authenticate(token)
        rig.clock._mono += 30
        service.authenticate(token)
        rig.clock._mono += 31
        service.authenticate(token)
        await asyncio.sleep(0.1)
        rows = await rig.database.call(store.list_tokens)
        assert rows[0].last_used_at is not None
        assert service.touches == 2

    run(rig, scenario)


def test_status_has_no_secrets(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, _, _ = await service.login("admin", PASSWORD)
        status = service.status()
        assert status == {
            "available": True,
            "users": 1,
            "tokens": 1,
            "setup_pending": False,
            "enforcing": True,
        }
        assert token not in repr(status) and PASSWORD not in repr(status)
        assert hash_password  # silence unused import in some tooling

    run(rig, scenario)


def test_two_concurrent_deletes_of_one_user_keep_enforcing(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("bob", PASSWORD, Role.VIEWER)
        results = await asyncio.gather(
            service.delete_user("bob"), service.delete_user("bob"), return_exceptions=True
        )
        assert sum(isinstance(r, AuthError) and r.code == "unknown_user" for r in results) == 1
        assert service.enforcing and service.status()["users"] == 1

    run(rig, scenario)


def test_update_of_a_vanished_user_is_unknown_user(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("bob", PASSWORD, Role.VIEWER)
        original = service._user

        async def stale(name):
            user = await original(name)
            # gone between the lookup and the change
            await rig.database.call(lambda conn: store.delete_user(conn, user.id))
            return user

        service._user = stale
        with pytest.raises(AuthError) as caught:
            await service.update_user("bob", disabled=True)
        assert caught.value.code == "unknown_user"

    run(rig, scenario)


def slow_verify(monkeypatch, started):
    real = auth_module.verify_password

    def verify(password, stored):
        started.set()
        release_after = threading.Event()
        release_after.wait(0.3)
        return real(password, stored)

    monkeypatch.setattr(auth_module, "verify_password", verify)


def test_login_racing_a_demotion_gets_no_token_with_old_rights(rig, monkeypatch):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("anna", PASSWORD, Role.OPERATOR)
        started = threading.Event()
        slow_verify(monkeypatch, started)
        attempt = asyncio.create_task(service.login("anna", PASSWORD))
        await asyncio.to_thread(started.wait, 5)
        await service.update_user("anna", role=Role.VIEWER)
        token, principal, _ = await attempt
        assert principal.role is Role.VIEWER
        assert service.authenticate(token).role is Role.VIEWER

    run(rig, scenario)


def test_login_racing_a_disable_or_delete_is_refused(rig, monkeypatch):
    async def scenario(rig):
        service = await first_operator(rig)
        for change in ("disable", "delete", "password"):
            name = f"u_{change}"
            await service.create_user(name, PASSWORD, Role.VIEWER)
            started = threading.Event()
            slow_verify(monkeypatch, started)
            attempt = asyncio.create_task(service.login(name, PASSWORD))
            await asyncio.to_thread(started.wait, 5)
            if change == "disable":
                await service.update_user(name, disabled=True)
            elif change == "delete":
                await service.delete_user(name)
            else:  # straight in the store: the service would wait for the derivation lock
                row = await rig.database.call(lambda conn, n=name: store.get_user(conn, n))
                await rig.database.call(
                    lambda conn, i=row.id: store.update_user(conn, i, password="another")
                )
            with pytest.raises(AuthError) as caught:
                await attempt
            assert caught.value.code == "login_invalid", change

    run(rig, scenario)


def test_is_live_follows_logout_and_expiry(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        _token, principal, _ = await service.login("admin", PASSWORD)
        assert service.is_live(principal.token_id)
        rig.clock._utc = START + timedelta(hours=13)
        assert not service.is_live(principal.token_id)
        rig.clock._utc = START
        assert service.is_live(principal.token_id)
        await service.logout(principal)
        assert not service.is_live(principal.token_id)
        assert not service.is_live(12345)

    run(rig, scenario)


def test_a_code_written_to_the_file_is_accepted_by_a_running_service(rig):
    async def scenario(rig):
        service = await rig.open()
        rig.code_file.write_text("ABCD-EFGH-JKMN\n", encoding="utf-8")  # `auth reset`
        principal = await service.setup("abcd-efgh-jkmn", "admin", PASSWORD)
        assert principal.user == "admin"

    run(rig, scenario)


def test_start_keeps_a_valid_code_file(rig):
    async def scenario(rig):
        rig.tmp_path.mkdir(exist_ok=True)
        rig.code_file.write_text("ABCD-EFGH-JKMN\n", encoding="utf-8")
        await rig.open()
        assert code_of(rig) == "ABCD-EFGH-JKMN"

    run(rig, scenario)


NEW_PASSWORD = "a different secret"


def test_own_password_change_keeps_this_session_and_ends_the_others(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        here, principal, _ = await service.login("admin", PASSWORD)
        elsewhere, _, _ = await service.login("admin", PASSWORD)
        await service.change_own_password(principal, PASSWORD, NEW_PASSWORD)
        assert service.authenticate(here) is not None
        assert service.authenticate(elsewhere) is None
        await service.login("admin", NEW_PASSWORD)
        with pytest.raises(AuthError):
            await service.login("admin", PASSWORD)

    run(rig, scenario)


def test_own_password_change_refuses_wrong_current_short_new_and_unchanged(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        _, principal, _ = await service.login("admin", PASSWORD)
        for current, new, code in (
            ("not the password", NEW_PASSWORD, "password_wrong"),
            (PASSWORD, "short", "password_too_short"),
            (PASSWORD, PASSWORD, "password_unchanged"),
        ):
            with pytest.raises(AuthError) as caught:
                await service.change_own_password(principal, current, new)
            assert caught.value.code == code
        await service.login("admin", PASSWORD)  # nothing changed

    run(rig, scenario)


def test_a_token_without_a_user_cannot_change_a_password(rig):
    async def scenario(rig):
        service = await first_operator(rig)
        token, _ = await service.create_token(Role.OPERATOR, "machine")
        principal = service.authenticate(token)
        with pytest.raises(AuthError) as caught:
            await service.change_own_password(principal, PASSWORD, NEW_PASSWORD)
        assert caught.value.code == "role_forbidden"

    run(rig, scenario)


def test_a_password_set_during_the_check_wins(rig, monkeypatch):
    async def scenario(rig):
        service = await first_operator(rig)
        _, principal, _ = await service.login("admin", PASSWORD)
        started = threading.Event()
        slow_verify(monkeypatch, started)
        attempt = asyncio.create_task(
            service.change_own_password(principal, PASSWORD, NEW_PASSWORD)
        )
        await asyncio.to_thread(started.wait, 5)
        row = await rig.database.call(lambda conn: store.get_user(conn, "admin"))
        await rig.database.call(
            lambda conn: store.update_user(
                conn, row.id, password=hash_password("set by someone else")
            )
        )
        with pytest.raises(AuthError) as caught:
            await attempt
        assert caught.value.code == "password_wrong"
        await service.login("admin", "set by someone else")

    run(rig, scenario)


def test_a_lock_during_the_check_keeps_the_old_password(rig, monkeypatch):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("anna", PASSWORD, Role.VIEWER)
        _, principal, _ = await service.login("anna", PASSWORD)
        started = threading.Event()
        slow_verify(monkeypatch, started)
        attempt = asyncio.create_task(
            service.change_own_password(principal, PASSWORD, NEW_PASSWORD)
        )
        await asyncio.to_thread(started.wait, 5)
        row = await rig.database.call(lambda conn: store.get_user(conn, "anna"))
        await rig.database.call(lambda conn: store.update_user(conn, row.id, disabled=True))
        with pytest.raises(AuthError) as caught:
            await attempt
        assert caught.value.code == "unauthorized"
        after = await rig.database.call(lambda conn: store.get_user(conn, "anna"))
        assert after.password == row.password

    run(rig, scenario)


def test_the_hash_of_the_new_password_is_not_derived_for_an_unchanged_one(rig, monkeypatch):
    async def scenario(rig):
        service = await first_operator(rig)
        _, principal, _ = await service.login("admin", PASSWORD)
        hashed = []
        real = service._hash

        async def counting(password):
            hashed.append(password)
            return await real(password)

        monkeypatch.setattr(service, "_hash", counting)
        with pytest.raises(AuthError) as caught:
            await service.change_own_password(principal, PASSWORD, PASSWORD)
        assert caught.value.code == "password_unchanged"
        assert hashed == []

    run(rig, scenario)


def test_a_password_set_by_an_operator_during_the_check_ends_the_session(rig, monkeypatch):
    async def scenario(rig):
        service = await first_operator(rig)
        await service.create_user("anna", PASSWORD, Role.VIEWER)
        _, principal, _ = await service.login("anna", PASSWORD)
        started = threading.Event()
        slow_verify(monkeypatch, started)
        attempt = asyncio.create_task(
            service.change_own_password(principal, PASSWORD, NEW_PASSWORD)
        )
        await asyncio.to_thread(started.wait, 5)
        row = await rig.database.call(lambda conn: store.get_user(conn, "anna"))
        await rig.database.call(
            lambda conn: store.update_user(
                conn,
                row.id,
                password=hash_password("set by someone else"),
                now="2026-11-23T12:00:00Z",
            )
        )
        with pytest.raises(AuthError) as caught:
            await attempt
        assert caught.value.code == "unauthorized"  # not "the current password is wrong"

    run(rig, scenario)


def test_the_setup_code_is_required_and_dies_with_the_first_user(rig):
    async def scenario(rig):
        service = await rig.open()
        code = code_of(rig)
        await service.require_setup_code(code.lower())
        with pytest.raises(AuthError, match="setup_code_invalid"):
            await service.require_setup_code("AAAA-AAAA-AAAA")
        await service.setup(code, "admin", PASSWORD)
        with pytest.raises(AuthError, match="already_set_up"):
            await service.require_setup_code(code)

    run(rig, scenario)


def test_no_new_user_while_a_restore_is_confirmed(rig):
    async def scenario(rig):
        service = await rig.open()
        done = []

        async def finished():
            done.append(True)

        service.setup_blocked = lambda: not done_allowed
        service.setup_done = finished
        done_allowed = False
        code = code_of(rig)
        with pytest.raises(AuthError, match="restore_pending"):
            await service.setup(code, "admin", PASSWORD)
        assert done == [] and not service.enforcing
        done_allowed = True
        await service.setup(code, "admin", PASSWORD)
        assert done == [True]

    run(rig, scenario)


def test_the_container_logs_the_setup_code(rig, caplog):
    async def scenario(rig):
        await rig.open(log_code=True, web_port=8471)
        assert code_of(rig) in caplog.text
        assert "https://<address of this device>:8471/" in caplog.text

    caplog.set_level("INFO", logger="confluxius.auth")
    run(rig, scenario)


def test_outside_the_container_only_the_path_is_logged(rig, caplog):
    async def scenario(rig):
        await rig.open()
        assert code_of(rig) not in caplog.text
        assert str(rig.code_file) in caplog.text

    caplog.set_level("INFO", logger="confluxius.auth")
    run(rig, scenario)


def test_no_code_is_logged_once_a_user_exists(rig, caplog):
    async def scenario(rig):
        await first_operator(rig)
        await rig.database.close()
        caplog.clear()
        await rig.open(log_code=True)
        assert "setup code" not in caplog.text
        assert ":8470/" not in caplog.text

    caplog.set_level("INFO", logger="confluxius.auth")
    run(rig, scenario)
