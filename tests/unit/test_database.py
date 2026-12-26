import asyncio
import logging
import sqlite3
from datetime import UTC, datetime

import pytest

from confluxius.storage.database import Database, SchemaTooNew, transaction_block
from confluxius.storage.migrations import MIGRATIONS

NOW = datetime(2026, 11, 16, 12, 0, 0, tzinfo=UTC)

STEPS = (
    "CREATE TABLE a (x INTEGER);",
    "ALTER TABLE a ADD COLUMN y TEXT;",
    "CREATE TABLE b (z TEXT); INSERT INTO b VALUES ('v3');",
)


async def open_close(path, migrations=MIGRATIONS):
    db = Database(path, migrations=migrations)
    result = await db.open(NOW)
    await db.close()
    return result


def schema_of(path):
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    return sorted(row[0] for row in rows), version


def test_new_file_gets_the_current_schema(tmp_path):
    result = asyncio.run(open_close(tmp_path / "c.db"))

    assert result.version == len(MIGRATIONS)
    assert result.recovered_from is None
    names, version = schema_of(tmp_path / "c.db")
    assert version == len(MIGRATIONS)
    assert {"devices", "entities", "last_states", "statistics"} <= set(names)


@pytest.mark.parametrize("start", [0, 1, 2])
def test_migrates_from_every_older_version(tmp_path, start):
    path = tmp_path / "m.db"

    async def scenario():
        await open_close(path, STEPS[:start])
        db = Database(path, migrations=STEPS)
        result = await db.open(NOW)
        columns = await db.call(lambda c: [r[1] for r in c.execute("PRAGMA table_info(a)")])
        rows = await db.call(lambda c: c.execute("SELECT z FROM b").fetchall())
        await db.close()
        return result, columns, rows

    result, columns, rows = asyncio.run(scenario())
    assert result.version == 3
    assert columns == ["x", "y"]
    assert rows == [("v3",)]


def test_a_new_file_is_logged_once_as_created(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    asyncio.run(open_close(tmp_path / "n.db", STEPS))
    assert caplog.messages == ["database n.db created"]


def test_an_older_file_is_logged_once_with_both_versions(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    asyncio.run(open_close(tmp_path / "o.db", STEPS[:1]))
    caplog.clear()  # its creation
    asyncio.run(open_close(tmp_path / "o.db", STEPS))
    assert caplog.messages == ["database o.db updated from schema version 1 to 3"]
    caplog.clear()
    asyncio.run(open_close(tmp_path / "o.db", STEPS))
    assert caplog.messages == []  # up to date: nothing to say


def test_a_throwaway_database_is_not_logged(tmp_path, caplog):
    async def scenario():
        db = Database(tmp_path / "t.db", migrations=STEPS, throwaway=True)
        await db.open(NOW)
        await db.close()

    caplog.set_level(logging.INFO)
    asyncio.run(scenario())
    assert caplog.messages == []


def test_failed_migration_rolls_back_tables_and_version(tmp_path):
    path = tmp_path / "f.db"
    asyncio.run(open_close(path, STEPS[:1]))
    broken = (STEPS[0], "CREATE TABLE c (q INTEGER); INSERT INTO nowhere VALUES (1);")

    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(open_close(path, broken))
    assert schema_of(path) == (["a"], 1)


def test_newer_schema_is_refused_and_left_untouched(tmp_path):
    path = tmp_path / "n.db"
    asyncio.run(open_close(path, STEPS))
    before = path.read_bytes()

    with pytest.raises(SchemaTooNew) as caught:
        asyncio.run(open_close(path, STEPS[:2]))
    assert (caught.value.found, caught.value.supported) == (3, 2)
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["n.db"]


def test_garbage_file_is_moved_aside_and_replaced(tmp_path):
    path = tmp_path / "g.db"
    path.write_bytes(b"this is not a database" * 100)

    result = asyncio.run(open_close(path))

    assert result.recovered_from == tmp_path / "g.db.damaged-20261116T120000Z"
    assert result.recovered_from.read_bytes().startswith(b"this is not")
    assert schema_of(path)[1] == len(MIGRATIONS)


def test_damaged_pages_are_detected(tmp_path):
    path = tmp_path / "p.db"
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("CREATE TABLE t (x TEXT)")
        conn.executemany("INSERT INTO t VALUES (?)", [("x" * 500,)] * 200)
        conn.execute("CREATE INDEX i ON t (x)")
    conn.close()
    data = bytearray(path.read_bytes())
    data[4096 * 2 : 4096 * 6] = b"\xa5" * (4096 * 4)
    path.write_bytes(bytes(data))

    result = asyncio.run(open_close(path))

    assert result.recovered_from is not None
    assert schema_of(path)[1] == len(MIGRATIONS)


def test_writes_are_batched_and_a_failing_write_loses_only_itself(tmp_path):
    async def scenario():
        db = Database(tmp_path / "w.db", migrations=STEPS[:1])
        await db.open(NOW)
        for i in range(5):
            db.submit(lambda c, i=i: c.execute("INSERT INTO a (x) VALUES (?)", (i,)))
        db.submit(lambda c: c.execute("INSERT INTO nowhere VALUES (1)"))
        db.submit(lambda c: c.execute("INSERT INTO a (x) VALUES (99)"))
        rows = await db.call(lambda c: [r[0] for r in c.execute("SELECT x FROM a ORDER BY x")])
        failed = db.failed_writes
        await db.close()
        return rows, failed

    rows, failed = asyncio.run(scenario())
    assert rows == [0, 1, 2, 3, 4, 99]
    assert failed == 1


def test_done_reports_the_final_outcome_of_each_write_once(tmp_path):
    async def scenario():
        db = Database(tmp_path / "d.db", migrations=STEPS[:1])
        await db.open(NOW)
        outcomes = []

        def note(name):
            return lambda error: outcomes.append((name, type(error).__name__ if error else None))

        db.submit(lambda c: c.execute("INSERT INTO a (x) VALUES (1)"), done=note("good"))
        db.submit(lambda c: c.execute("INSERT INTO nowhere VALUES (1)"), done=note("bad"))
        db.submit(lambda c: c.execute("INSERT INTO a (x) VALUES (2)"))  # without done
        await db.call(lambda c: None)
        db.submit(lambda c: c.execute("INSERT INTO a (x) VALUES (3)"), done=note("alone"))
        await db.call(lambda c: None)
        await db.close()
        return outcomes

    assert asyncio.run(scenario()) == [
        ("good", None),
        ("bad", "OperationalError"),
        ("alone", None),
    ]


def test_close_finishes_queued_writes(tmp_path):
    path = tmp_path / "q.db"

    async def scenario():
        db = Database(path, migrations=STEPS[:1])
        await db.open(NOW)
        for i in range(1000):
            db.submit(lambda c, i=i: c.execute("INSERT INTO a (x) VALUES (?)", (i,)))
        await db.close()

    asyncio.run(scenario())
    conn = sqlite3.connect(path)
    count = conn.execute("SELECT count(*) FROM a").fetchone()[0]
    conn.close()
    assert count == 1000


def test_call_raises_the_error_of_the_work(tmp_path):
    async def scenario():
        db = Database(tmp_path / "e.db")
        await db.open(NOW)
        try:
            await db.call(lambda c: c.execute("SELECT * FROM nowhere"))
        finally:
            await db.close()

    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(scenario())


def test_newer_schema_in_rollback_journal_mode_is_left_untouched(tmp_path):
    path = tmp_path / "r.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    before = path.read_bytes()

    with pytest.raises(SchemaTooNew):
        asyncio.run(open_close(path))
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["r.db"]


def test_a_broken_work_function_does_not_stop_the_database_thread(tmp_path):
    async def scenario():
        db = Database(tmp_path / "b.db", migrations=STEPS[:1])
        await db.open(NOW)
        try:

            def broken(conn):
                raise ValueError("bug in a work function")

            db.submit(broken)
            db.submit(lambda c: c.execute("INSERT INTO a (x) VALUES (1)"))
            rows = await asyncio.wait_for(
                db.call(lambda c: c.execute("SELECT x FROM a").fetchall()), 5
            )
            return rows, db.failed_writes
        finally:
            await db.close()

    assert asyncio.run(scenario()) == ([(1,)], 1)


def test_locked_file_is_an_error_not_damage(tmp_path):
    path = tmp_path / "l.db"
    asyncio.run(open_close(path, STEPS[:1]))
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("PRAGMA journal_mode = DELETE")
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            asyncio.run(Database(path, migrations=STEPS[:1], lock_timeout=0.1).open(NOW))
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["l.db"]


def test_call_after_close_fails_instead_of_hanging(tmp_path):
    async def scenario():
        db = Database(tmp_path / "x.db")
        await db.open(NOW)
        await db.close()
        await asyncio.wait_for(db.call(lambda c: 1), 5)

    with pytest.raises(RuntimeError):
        asyncio.run(scenario())


def test_base_exception_in_a_write_does_not_end_the_thread(tmp_path):
    async def scenario():
        db = Database(tmp_path / "s.db", migrations=STEPS[:1])
        await db.open(NOW)
        try:

            def exits(conn):
                raise SystemExit(3)

            db.submit(exits)
            db.submit(lambda c: c.execute("INSERT INTO a (x) VALUES (5)"))
            rows = await asyncio.wait_for(
                db.call(lambda c: c.execute("SELECT x FROM a").fetchall()), 5
            )
            return rows, db.failed_writes
        finally:
            await db.close()

    assert asyncio.run(scenario()) == ([(5,)], 1)


def test_failed_commit_does_not_block_later_writes(tmp_path):
    deferred = (
        (
            "CREATE TABLE p (id INTEGER PRIMARY KEY);"
            " CREATE TABLE c (pid INTEGER REFERENCES p (id) DEFERRABLE INITIALLY DEFERRED);"
        ),
    )

    async def scenario():
        db = Database(tmp_path / "d.db", migrations=deferred)
        await db.open(NOW)
        try:
            db.submit(lambda c: c.execute("INSERT INTO c VALUES (999)"))  # fails at COMMIT
            db.submit(lambda c: c.execute("INSERT INTO p VALUES (1)"))
            rows = await asyncio.wait_for(
                db.call(lambda c: c.execute("SELECT id FROM p").fetchall()), 5
            )
            return rows, db.failed_writes
        finally:
            await db.close()

    assert asyncio.run(scenario()) == ([(1,)], 1)


def test_close_with_timeout_returns_false_when_thread_hangs(tmp_path):
    import threading
    import time

    release = threading.Event()

    async def scenario():
        db = Database(tmp_path / "h.db")
        await db.open(NOW)
        db.submit(lambda _: release.wait(2))  # blocks the database thread
        started = time.monotonic()
        try:
            result = await db.close(timeout=0.1)
        finally:
            release.set()
        return result, time.monotonic() - started

    result, elapsed = asyncio.run(scenario())
    assert result is False
    assert elapsed < 1.0


def test_close_without_timeout_returns_true(tmp_path):
    async def scenario():
        db = Database(tmp_path / "t.db")
        await db.open(NOW)
        return await db.close(timeout=5)

    assert asyncio.run(scenario()) is True


def test_size_bytes_counts_wal_files(tmp_path):
    async def scenario():
        db = Database(tmp_path / "s.db")
        await db.open(NOW)
        try:
            db.submit(lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS t (x)"))
            db.submit(lambda conn: conn.execute("INSERT INTO t VALUES (1)"))
            await db.call(lambda conn: None)  # all queued writes are done
            return db.size_bytes()
        finally:
            await db.close()

    # the WAL files may disappear on close, so compare while open via a second run
    async def measured():
        db = Database(tmp_path / "m.db")
        await db.open(NOW)
        try:
            db.submit(lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS t (x)"))
            await db.call(lambda conn: None)
            expected = sum(
                p.stat().st_size
                for p in (tmp_path / "m.db", tmp_path / "m.db-wal", tmp_path / "m.db-shm")
                if p.exists()
            )
            return db.size_bytes(), expected
        finally:
            await db.close()

    assert asyncio.run(scenario()) > 0
    size, expected = asyncio.run(measured())
    assert size == expected
    assert size > 0


def test_asyncio_run_returns_while_database_thread_is_still_blocked(tmp_path):
    import threading
    import time

    release = threading.Event()

    async def scenario():
        db = Database(tmp_path / "x.db")
        await db.open(NOW)
        db.submit(lambda _: release.wait(10))
        return await db.close(timeout=0.1)

    started = time.monotonic()
    try:
        result = asyncio.run(scenario())  # shutdown_default_executor must not wait for the thread
        elapsed = time.monotonic() - started
        still_blocked = not release.is_set()
    finally:
        release.set()
    assert result is False
    assert still_blocked
    assert elapsed < 2.0


def test_reopen_after_stuck_close_is_independent(tmp_path):
    import threading

    release = threading.Event()
    crashes = []
    previous, threading.excepthook = threading.excepthook, crashes.append

    async def main():
        db = Database(tmp_path / "a.db")
        await db.open(NOW)
        db.submit(lambda conn: release.wait(5))  # blocks the old thread
        assert await db.close(timeout=0.1) is False
        await db.open(NOW)  # new thread, new run
        try:
            assert (
                await asyncio.wait_for(db.call(lambda c: c.execute("select 1").fetchone()[0]), 3)
                == 1
            )
            release.set()  # the old thread ends now and must not touch the new run
            await asyncio.sleep(0.3)
            assert not db._run.ended.is_set()  # only its own thread may set it
            assert await asyncio.wait_for(db.call(lambda c: 2), 3) == 2
        finally:
            release.set()
            assert await db.close(timeout=5) is True

    try:
        asyncio.run(main())
    finally:
        release.set()
        threading.excepthook = previous
    assert crashes == []  # the old thread did not touch the new run's connection


def test_second_close_waits_for_the_first(tmp_path):
    import threading

    release = threading.Event()

    async def main():
        db = Database(tmp_path / "b.db")
        await db.open(NOW)
        db.submit(lambda conn: release.wait(5))
        first = asyncio.create_task(db.close(timeout=5))
        try:
            await asyncio.sleep(0.1)
            assert await db.close(timeout=0.1) is False  # still running, not "True" at once
            release.set()
            assert await first is True
            assert await db.close(timeout=1) is True  # nothing left to wait for
        finally:
            release.set()
            await asyncio.wait_for(first, 5)

    try:
        asyncio.run(main())
    finally:
        release.set()


def test_ended_is_set_when_closing_the_connection_fails(tmp_path):
    class Failing:
        def __init__(self, real):
            self.real = real

        def close(self):
            self.real.close()  # same thread as the one that created it
            raise OSError("boom")

    async def main():
        db = Database(tmp_path / "c.db")
        await db.open(NOW)
        db._run.conn = Failing(db._run.conn)
        return await db.close(timeout=2)

    assert asyncio.run(main()) is True


def test_history_tables_exist_and_raw_history_has_no_rowid(tmp_path):
    asyncio.run(open_close(tmp_path / "h.db"))

    conn = sqlite3.connect(tmp_path / "h.db")
    try:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'raw_history'").fetchone()[0]
    finally:
        conn.close()
    assert {"history_entities", "raw_history"} <= tables
    assert "WITHOUT ROWID" in sql


def test_statistics_has_the_columns_of_phase_7b(tmp_path):
    asyncio.run(open_close(tmp_path / "s.db"))

    conn = sqlite3.connect(tmp_path / "s.db")
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(statistics)")}
    finally:
        conn.close()
    assert {"valid_ms", "energy_positive", "energy_negative"} <= columns


def test_synchronous_full_is_applied(tmp_path):
    async def scenario():
        db = Database(tmp_path / "x.db", synchronous="FULL")
        await db.open(NOW)
        try:
            return await db.call(lambda conn: conn.execute("PRAGMA synchronous").fetchone()[0])
        finally:
            await db.close()

    assert asyncio.run(scenario()) == 2  # FULL


def test_synchronous_defaults_to_normal(tmp_path):
    async def scenario():
        db = Database(tmp_path / "x.db")
        await db.open(NOW)
        try:
            return await db.call(lambda conn: conn.execute("PRAGMA synchronous").fetchone()[0])
        finally:
            await db.close()

    assert asyncio.run(scenario()) == 1  # NORMAL


def test_synchronous_rejects_unknown_value(tmp_path):
    with pytest.raises(ValueError, match="synchronous"):
        Database(tmp_path / "x.db", synchronous="OFF")


# --- one transaction for the stores ------------------------------------------------------


def _plain(path):
    conn = sqlite3.connect(path, isolation_level=None, timeout=0.05)
    conn.execute("CREATE TABLE IF NOT EXISTS t (x)")
    return conn


def _values(conn):
    return [row[0] for row in conn.execute("SELECT x FROM t ORDER BY x")]


def test_a_transaction_block_commits_and_rolls_back_on_an_error(tmp_path):
    conn = _plain(tmp_path / "a.db")
    with transaction_block(conn):
        conn.execute("INSERT INTO t VALUES (1)")
    with pytest.raises(RuntimeError), transaction_block(conn):
        conn.execute("INSERT INTO t VALUES (2)")
        raise RuntimeError
    assert (_values(conn), conn.in_transaction) == ([1], False)
    conn.close()


def test_a_commit_that_fails_leaves_no_transaction_open(tmp_path):
    """Without the rollback every later write would fail: "cannot start a transaction"."""
    conn, reader = _plain(tmp_path / "a.db"), _plain(tmp_path / "a.db")
    reader.execute("BEGIN")
    _values(reader)  # without WAL a reader blocks the commit
    with pytest.raises(sqlite3.OperationalError, match="locked"), transaction_block(conn):
        conn.execute("INSERT INTO t VALUES (1)")
    assert not conn.in_transaction
    reader.execute("ROLLBACK")
    with transaction_block(conn):
        conn.execute("INSERT INTO t VALUES (2)")
    assert _values(conn) == [2]
    conn.close()
    reader.close()
