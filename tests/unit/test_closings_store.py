import asyncio
import sqlite3
from datetime import UTC, datetime

import pytest

from confluxius.storage.closings import (
    CLOSINGS_DB,
    CLOSINGS_MIGRATIONS,
    get_closing,
    insert_closing,
    latest_by_day,
    list_range,
    versions_of,
)
from confluxius.storage.database import Database

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


def run(tmp_path, work):
    async def scenario():
        db = Database(
            tmp_path / CLOSINGS_DB, migrations=CLOSINGS_MIGRATIONS, thread_name="closings-test"
        )
        await db.open(NOW)
        try:
            return await db.call(work)
        finally:
            await db.close()

    return asyncio.run(scenario())


def add(conn, day, content="{}", reason="closed", roles="{}"):
    return insert_closing(
        conn,
        day=day,
        closed_at="2026-11-22T12:00:00Z",
        reason=reason,
        zone="UTC",
        start_s=0,
        end_s=86400,
        roles=roles,
        content=content,
    )


def test_versions_count_up_per_day(tmp_path):
    def work(conn):
        return [
            add(conn, "2026-11-20"),
            add(conn, "2026-11-20", reason="late_data"),
            add(conn, "2026-11-21"),
        ]

    assert run(tmp_path, work) == [1, 2, 1]


def test_latest_by_day_returns_the_newest_version(tmp_path):
    def work(conn):
        add(conn, "2026-11-20", content='{"a": 1}')
        add(conn, "2026-11-20", content='{"a": 2}', reason="late_data")
        add(conn, "2026-11-21")
        return latest_by_day(conn, ["2026-11-20", "2026-11-21", "2026-11-19"])

    found = run(tmp_path, work)

    assert set(found) == {"2026-11-20", "2026-11-21"}
    assert (found["2026-11-20"].version, found["2026-11-20"].content) == (2, '{"a": 2}')


def test_get_and_versions_of(tmp_path):
    def work(conn):
        add(conn, "2026-11-20", content="one")
        add(conn, "2026-11-20", content="two", reason="late_data")
        return (
            get_closing(conn, "2026-11-20", None).content,
            get_closing(conn, "2026-11-20", 1).content,
            get_closing(conn, "2026-11-20", 3),
            get_closing(conn, "2026-11-19", None),
            [c.version for c in versions_of(conn, "2026-11-20")],
        )

    assert run(tmp_path, work) == ("two", "one", None, None, [1, 2])


def test_update_and_delete_are_refused(tmp_path):
    def work(conn):
        add(conn, "2026-11-20")
        errors = []
        for sql in ("UPDATE closings SET content = 'x'", "DELETE FROM closings"):
            with pytest.raises(sqlite3.IntegrityError) as caught:
                conn.execute(sql)
            errors.append(str(caught.value))
        return errors, conn.execute("SELECT COUNT(*) FROM closings").fetchone()[0]

    errors, count = run(tmp_path, work)

    assert all("immutable" in e for e in errors) and count == 1


def test_unknown_reason_is_refused(tmp_path):
    def work(conn):
        with pytest.raises(sqlite3.IntegrityError):
            add(conn, "2026-11-20", reason="because")

    run(tmp_path, work)


def test_list_range_orders_by_day_then_version_and_can_return_the_latest_only(tmp_path):
    def work(conn):
        add(conn, "2026-11-21")
        add(conn, "2026-11-20")
        add(conn, "2026-11-20", reason="late_data")
        add(conn, "2026-11-25")
        everything = list_range(conn, "2026-11-20", "2026-11-21", all_versions=True)
        latest = list_range(conn, "2026-11-20", "2026-11-21", all_versions=False)
        return [(c.day, c.version) for c in everything], [(c.day, c.version) for c in latest]

    everything, latest = run(tmp_path, work)

    assert everything == [("2026-11-20", 1), ("2026-11-20", 2), ("2026-11-21", 1)]
    assert latest == [("2026-11-20", 2), ("2026-11-21", 1)]


def test_the_schema_is_migrated_once(tmp_path):
    def version(conn):
        return conn.execute("PRAGMA user_version").fetchone()[0]

    assert run(tmp_path, version) == len(CLOSINGS_MIGRATIONS)
    assert run(tmp_path, version) == len(CLOSINGS_MIGRATIONS)
