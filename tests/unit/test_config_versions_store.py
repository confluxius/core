import asyncio
import sqlite3
import threading
from datetime import UTC, datetime

import pytest

from confluxius.storage.config_versions import (
    CONFIG_DB,
    CONFIG_MIGRATIONS,
    ActiveRead,
    active_revision,
    count_drafts,
    delete_draft,
    get_version,
    insert_version,
    list_versions,
    make_active,
    prune,
    read_active,
    restore_active,
    set_findings,
)
from confluxius.storage.database import Database

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
T = "2026-11-21T12:00:00Z"


def run(tmp_path, work, *, thread_name="confluxius-config-db"):
    """Open a config database, run work(conn) in its thread, close it."""

    async def scenario():
        db = Database(tmp_path / CONFIG_DB, migrations=CONFIG_MIGRATIONS, thread_name=thread_name)
        await db.open(NOW)
        try:
            return await db.call(work)
        finally:
            await db.close()

    return asyncio.run(scenario())


def draft(conn, base=None, content='{"a": 1}'):
    return insert_version(
        conn,
        base_revision=base,
        created_at=T,
        origin="test",
        comment="",
        content=content,
        findings="{}",
    )


def test_revisions_count_up_and_are_never_reused(tmp_path):
    def work(conn):
        first = [draft(conn) for _ in range(3)]
        assert delete_draft(conn, 3)
        return first, draft(conn)

    assert run(tmp_path, work) == ([1, 2, 3], 4)


def test_only_one_active(tmp_path):
    def work(conn):
        draft(conn)
        draft(conn)
        make_active(conn, 1, T)
        make_active(conn, 2, T)
        assert get_version(conn, 1).state == "superseded"
        assert get_version(conn, 2).activated_at == T
        assert active_revision(conn) == 2
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE config_versions SET state = 'active' WHERE revision = 1")

    run(tmp_path, work)


def test_delete_draft_never_touches_active_or_superseded(tmp_path):
    def work(conn):
        draft(conn)
        draft(conn)
        make_active(conn, 1, T)
        make_active(conn, 2, T)
        assert not delete_draft(conn, 1)
        assert not delete_draft(conn, 2)
        assert [v.revision for v in list_versions(conn)] == [2, 1]

    run(tmp_path, work)


def test_prune_keeps_twenty_of_each_and_the_active(tmp_path):
    def work(conn):
        for _ in range(26):
            draft(conn)
        for revision in range(1, 27):
            make_active(conn, revision, T)  # 25 superseded, 26 active
        for _ in range(25):
            draft(conn)  # 27..51
        assert count_drafts(conn) == 25
        removed = prune(conn)
        left = list_versions(conn)
        return removed, left

    removed, left = run(tmp_path, work)
    assert removed == 10
    by_state = {}
    for version in left:
        by_state.setdefault(version.state, []).append(version.revision)
    assert by_state["active"] == [26]
    assert by_state["superseded"] == list(range(25, 5, -1))
    assert by_state["draft"] == list(range(51, 31, -1))


def test_set_findings(tmp_path):
    def work(conn):
        draft(conn)
        set_findings(conn, 1, '{"issues": []}')
        return get_version(conn, 1).findings

    assert run(tmp_path, work) == '{"issues": []}'


def test_restore_keeps_the_revision_and_counting_goes_on(tmp_path):
    def work(conn):
        restore_active(conn, revision=7, activated_at=T, content='{"b": 2}', created_at=T)
        restored = get_version(conn, 7)
        return active_revision(conn), restored.origin, restored.content, draft(conn)

    assert run(tmp_path, work) == (7, "backup", '{"b": 2}', 8)


def test_restore_only_into_an_empty_table(tmp_path):
    def work(conn):
        draft(conn)
        with pytest.raises(ValueError):
            restore_active(conn, revision=7, activated_at=T, content="{}", created_at=T)

    run(tmp_path, work)


def test_read_active_without_file(tmp_path):
    path = tmp_path / "none.db"
    assert read_active(path) == ActiveRead(None, None, None, None)
    assert not path.exists()


def test_read_active_returns_the_active_content(tmp_path):
    def work(conn):
        draft(conn, content='{"x": 1}')
        draft(conn, content='{"x": 2}')
        make_active(conn, 2, T)

    run(tmp_path, work)
    assert read_active(tmp_path / CONFIG_DB) == ActiveRead(2, '{"x": 2}', T, None)


def test_read_active_without_active_row(tmp_path):
    run(tmp_path, draft)
    assert read_active(tmp_path / CONFIG_DB) == ActiveRead(None, None, None, None)


def test_read_active_on_garbage(tmp_path):
    path = tmp_path / CONFIG_DB
    garbage = bytes(range(256)) * 64
    path.write_bytes(garbage)
    assert read_active(path).problem == "unreadable"
    assert path.read_bytes() == garbage


def test_thread_name(tmp_path):
    async def scenario():
        db = Database(
            tmp_path / CONFIG_DB, migrations=CONFIG_MIGRATIONS, thread_name="confluxius-config-db"
        )
        await db.open(NOW)
        try:
            return [t.name for t in threading.enumerate()]
        finally:
            await db.close()

    assert "confluxius-config-db" in asyncio.run(scenario())


def test_read_active_leaves_no_files_behind(tmp_path):
    def work(conn):
        draft(conn)
        make_active(conn, 1, T)

    run(tmp_path, work)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert read_active(tmp_path / CONFIG_DB).revision == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_read_active_on_an_empty_file_is_empty(tmp_path):
    path = tmp_path / CONFIG_DB
    path.write_bytes(b"")
    assert read_active(path).problem == "empty"
    assert path.read_bytes() == b""
