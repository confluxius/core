"""The helpers every database of the platform is opened, saved and closed with."""

import asyncio
import logging
import sqlite3
from datetime import UTC, datetime

from confluxius.core.clock import FakeClock
from confluxius.platform_storage import close_database, open_or_warn, save_or_log
from confluxius.storage.database import Database

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def damaged(tmp_path):
    path = tmp_path / "x.db"
    path.write_bytes(b"no database" * 500)
    return Database(path, recover=False)


def test_a_file_that_opens_gives_the_result(tmp_path):
    async def scenario():
        database = Database(tmp_path / "x.db")
        opened = await open_or_warn(database, NOW, "things", "things are unavailable")
        await close_database(database, FakeClock(NOW))
        return opened

    opened = asyncio.run(scenario())
    assert opened is not None and opened.recovered_from is None


def test_a_file_that_does_not_open_is_a_warning_without_the_error_text(tmp_path, caplog):
    database = damaged(tmp_path)
    with caplog.at_level(logging.WARNING):
        opened = asyncio.run(open_or_warn(database, NOW, "things", "things are unavailable"))
    assert opened is None
    assert [r.getMessage() for r in caplog.records] == [
        f"cannot open things {database.path}: DatabaseError; things are unavailable"
    ]


class Closing:
    def __init__(self, error=None):
        self.error, self.timeouts = error, []

    async def close(self, timeout=None):
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        return True


def test_closing_keeps_to_the_deadline_and_leaves_a_least_time():
    clock, database = FakeClock(NOW), Closing()

    async def scenario():
        now = clock.monotonic()
        await close_database(database, clock)
        await close_database(database, clock, now + 3)
        await close_database(database, clock, now - 3)

    asyncio.run(scenario())
    assert database.timeouts == [None, 3, 0.1]


def test_closing_nothing_and_a_failing_close_are_no_error(caplog):
    async def scenario():
        await close_database(None, FakeClock(NOW))
        await close_database(Closing(sqlite3.OperationalError("secret")), FakeClock(NOW))

    asyncio.run(scenario())
    assert [r.getMessage() for r in caplog.records] == ["cannot close database: OperationalError"]


def test_a_failing_save_is_logged_and_does_not_raise(caplog):
    def broken():
        raise RuntimeError("secret")

    save_or_log("the history", broken)
    assert [r.getMessage() for r in caplog.records] == ["cannot save the history: RuntimeError"]
