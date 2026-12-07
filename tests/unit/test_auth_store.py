import asyncio
import sqlite3
from datetime import UTC, datetime

import pytest

from confluxius.storage import auth as store
from confluxius.storage.database import Database, SchemaTooNew

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
T0 = "2026-11-23T12:00:00.000000Z"
T1 = "2026-11-23T12:05:00.000000Z"


def run(tmp_path, work):
    async def scenario():
        db = Database(
            tmp_path / store.AUTH_DB,
            migrations=store.AUTH_MIGRATIONS,
            thread_name="auth-test",
            recover=False,
            synchronous="FULL",
        )
        await db.open(NOW)
        try:
            return await db.call(work)
        finally:
            await db.close()

    return asyncio.run(scenario())


def test_user_names_are_unique_ignoring_case(tmp_path):
    def work(conn):
        store.insert_user(conn, "Anna", "viewer", "x", T0)
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_user(conn, "anna", "viewer", "x", T0)
        assert store.get_user(conn, "ANNA").name == "Anna"

    run(tmp_path, work)


def test_token_hash_is_unique(tmp_path):
    def work(conn):
        store.insert_token(conn, None, "viewer", "h1", "a", T0, None)
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_token(conn, None, "viewer", "h1", "b", T0, None)

    run(tmp_path, work)


def test_role_is_checked_by_the_database(tmp_path):
    def work(conn):
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_user(conn, "x", "root", "x", T0)
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_token(conn, None, "root", "h", "", T0, None)

    run(tmp_path, work)


def test_delete_user_removes_its_tokens(tmp_path):
    def work(conn):
        keep = store.insert_user(conn, "op", "operator", "x", T0)
        gone = store.insert_user(conn, "v", "viewer", "x", T0)
        store.insert_token(conn, gone, "viewer", "h1", "", T0, None)
        store.insert_token(conn, keep, "operator", "h2", "", T0, None)
        assert store.delete_user(conn, gone) is None
        assert [t.hash for t in store.list_tokens(conn)] == ["h2"]

    run(tmp_path, work)


def test_count_active_operators_ignores_disabled(tmp_path):
    def work(conn):
        first = store.insert_user(conn, "a", "operator", "x", T0)
        store.insert_user(conn, "b", "operator", "x", T0)
        store.insert_user(conn, "c", "viewer", "x", T0)
        assert store.count_active_operators(conn) == 2
        assert store.update_user(conn, first, disabled=True, now=T1) is None
        assert store.count_active_operators(conn) == 1

    run(tmp_path, work)


def test_last_operator_is_protected_in_the_same_transaction(tmp_path):
    def work(conn):
        only = store.insert_user(conn, "a", "operator", "x", T0)
        assert store.delete_user(conn, only) == store.LAST_OPERATOR
        assert store.update_user(conn, only, role="viewer") == store.LAST_OPERATOR
        assert store.update_user(conn, only, disabled=True) == store.LAST_OPERATOR
        assert store.update_user(conn, only, password="new") is None
        assert store.get_user(conn, "a").password == "new"

    run(tmp_path, work)


def test_disabling_revokes_live_tokens(tmp_path):
    def work(conn):
        store.insert_user(conn, "a", "operator", "x", T0)
        other = store.insert_user(conn, "b", "viewer", "x", T0)
        store.insert_token(conn, other, "viewer", "h", "", T0, None)
        assert store.update_user(conn, other, disabled=True, now=T1) is None
        assert store.load_live_tokens(conn) == []

    run(tmp_path, work)


def test_revoked_tokens_are_not_loaded(tmp_path):
    def work(conn):
        one = store.insert_token(conn, None, "viewer", "h1", "", T0, None)
        store.insert_token(conn, None, "viewer", "h2", "", T0, T1)
        assert store.revoke_token(conn, one, T1) is True
        assert store.revoke_token(conn, one, T1) is False
        assert [t.hash for t in store.load_live_tokens(conn)] == ["h2"]
        assert len(store.list_tokens(conn, include_revoked=True)) == 2

    run(tmp_path, work)


def test_touch_sets_last_used(tmp_path):
    def work(conn):
        one = store.insert_token(conn, None, "viewer", "h1", "", T0, None)
        store.touch_token(conn, one, T1)
        assert store.list_tokens(conn)[0].last_used_at == T1

    run(tmp_path, work)


def test_schema_too_new_is_refused(tmp_path):
    path = tmp_path / store.AUTH_DB
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {len(store.AUTH_MIGRATIONS) + 1}")
    conn.commit()
    conn.close()

    async def scenario():
        db = Database(
            path, migrations=store.AUTH_MIGRATIONS, thread_name="auth-test", recover=False
        )
        with pytest.raises(SchemaTooNew):
            await db.open(NOW)

    asyncio.run(scenario())


def test_role_or_password_change_revokes_live_tokens(tmp_path):
    def work(conn):
        store.insert_user(conn, "a", "operator", "x", T0)
        other = store.insert_user(conn, "b", "operator", "x", T0)
        store.insert_token(conn, other, "operator", "h", "", T0, None)
        assert store.update_user(conn, other, role="viewer", now=T1) is None
        assert store.load_live_tokens(conn) == []
        store.insert_token(conn, other, "viewer", "h2", "", T0, None)
        assert store.update_user(conn, other, password="new", now=T1) is None
        assert store.load_live_tokens(conn) == []

    run(tmp_path, work)


def _two_sessions(conn):
    user = store.insert_user(conn, "anna", "viewer", "old", T0)
    store.insert_token(conn, user, "viewer", "h1", "session", T0, None)
    store.insert_token(conn, user, "viewer", "h2", "session", T0, None)
    first, second = (t.id for t in store.list_tokens(conn))
    return user, first, second


def test_change_password_keeps_one_token_and_revokes_the_others(tmp_path):
    def work(conn):
        user, first, _second = _two_sessions(conn)
        assert store.change_password(conn, user, "old", "new", first, T1) is None
        assert store.get_user(conn, "anna").password == "new"
        alive = {t.id for t in store.list_tokens(conn)}
        assert alive == {first}

    run(tmp_path, work)


def test_change_password_with_a_stale_expected_hash_changes_nothing(tmp_path):
    def work(conn):
        user, first, second = _two_sessions(conn)
        assert store.change_password(conn, user, "other", "new", first, T1) == "password_wrong"
        assert store.get_user(conn, "anna").password == "old"
        assert {t.id for t in store.list_tokens(conn)} == {first, second}

    run(tmp_path, work)


def test_change_password_of_a_vanished_user(tmp_path):
    def work(conn):
        assert store.change_password(conn, 99, "old", "new", 1, T1) == "unknown_user"

    run(tmp_path, work)


def test_change_password_needs_a_live_token_of_this_user(tmp_path):
    def work(conn):
        user, first, _second = _two_sessions(conn)
        other = store.insert_user(conn, "ben", "viewer", "old", T0)
        store.insert_token(conn, other, "viewer", "h3", "session", T0, None)
        foreign = max(t.id for t in store.list_tokens(conn))
        assert store.change_password(conn, user, "old", "new", foreign, T1) == "unauthorized"
        store.revoke_token(conn, first, T1)
        assert store.change_password(conn, user, "old", "new", first, T1) == "unauthorized"
        assert store.get_user(conn, "anna").password == "old"

    run(tmp_path, work)


def test_change_password_of_a_disabled_user_changes_nothing(tmp_path):
    def work(conn):
        user, first, _second = _two_sessions(conn)
        store.update_user(conn, user, disabled=True)
        assert store.change_password(conn, user, "old", "new", first, T1) == "unauthorized"
        assert store.get_user(conn, "anna").password == "old"

    run(tmp_path, work)
