import asyncio
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.series import SeriesUnavailable
from confluxius.plugin_api.series import SeriesPoint
from confluxius.series_service import SeriesService
from confluxius.storage.database import Database
from confluxius.storage.series import SERIES_DB, SERIES_MIGRATIONS, list_latest, list_versions
from confluxius.storage.series_settings import SeriesSettings

T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
STEP = timedelta(minutes=15)


def pts(values, start=T0):
    return [SeriesPoint(start + i * STEP, Decimal(v)) for i, v in enumerate(values)]


class Rig:
    def __init__(self, tmp_path, keep_days=90):
        self.tmp_path = tmp_path
        self.keep_days = keep_days
        self.clock = FakeClock(T0)

    async def __aenter__(self):
        self.db = Database(
            self.tmp_path / SERIES_DB, migrations=SERIES_MIGRATIONS, thread_name="series-svc"
        )
        await self.db.open(T0)
        self.service = SeriesService(
            self.db, clock=self.clock, settings=SeriesSettings(True, self.keep_days)
        )
        return self

    async def __aexit__(self, *exc):
        await self.db.close()


def run(tmp_path, body, **kwargs):
    async def main():
        async with Rig(tmp_path, **kwargs) as rig:
            return await body(rig)

    return asyncio.run(main())


def test_publish_twice_with_a_correction_keeps_version_one_readable(tmp_path):
    async def body(rig):
        first = await rig.service.publish(
            "awattar/price", pts(["10", "11"]), resolution=STEP, unit="ct/kWh"
        )
        await rig.clock.advance(3600)
        second = await rig.service.publish(
            "awattar/price", pts(["10", "12"]), resolution=STEP, unit="ct/kWh"
        )
        old = await rig.service.read("awattar/price", version=1)
        new = await rig.service.read("awattar/price")
        then = await rig.service.read("awattar/price", as_of=T0 + timedelta(minutes=30))
        return first, second, old, new, then

    first, second, old, new, then = run(tmp_path, body)
    assert (first.version, first.created) == (1, True)
    assert (second.version, second.created) == (2, True)
    assert [p.value for p in old.points] == [Decimal(10), Decimal(11)]
    assert [p.value for p in new.points] == [Decimal(10), Decimal(12)]
    assert then.version == 1 and old.unit == "ct/kWh"


def test_unchanged_republish_counts_and_writes_nothing(tmp_path):
    async def body(rig):
        for _ in range(60):
            await rig.service.publish("a/x", pts(["1", "2"]), resolution=STEP, unit="")
            await rig.clock.advance(60)
        return rig.service.counters(), await rig.service.keys()

    counters, keys = run(tmp_path, body)
    assert counters["versions_written"] == 1 and counters["unchanged"] == 59
    assert [(k.key, k.version, k.versions) for k in keys] == [("a/x", 1, 1)]


def test_slightly_changing_series_every_half_hour_are_bounded_by_retention(tmp_path):
    async def body(rig):
        for minute in range(100 * 24 * 60 // 30):  # every 30 minutes over 100 days
            await rig.service.publish("a/x", pts([str(minute), "1"]), resolution=STEP, unit="")
            await rig.clock.advance(30 * 60)
            if minute % 12 == 0:  # about every six hours
                await rig.service.cleanup()
        await rig.service.cleanup()
        return await rig.db.call(lambda conn: list_versions(conn, "a/x", 100_000))

    versions = run(tmp_path, body)
    assert versions[0].version == 4800  # the newest is there
    assert len(versions) <= 90 * 48 + 12 * 2  # 90 days of 48 versions plus the cleanup lag


def test_cleanup_never_removes_the_newest_version_of_a_series_that_is_never_updated(tmp_path):
    async def body(rig):
        await rig.service.publish("a/x", pts(["1"]), resolution=STEP, unit="")
        await rig.clock.advance(3600)
        await rig.service.publish("a/x", pts(["2"]), resolution=STEP, unit="")
        await rig.clock.advance(400 * 86400)  # a year later nothing new came
        removed = await rig.service.cleanup()
        return removed, await rig.service.read("a/x")

    removed, newest = run(tmp_path, body)
    assert removed == 1 and newest.version == 2


def test_cleanup_works_in_batches_until_nothing_old_is_left(tmp_path):
    async def body(rig):
        for n in range(120):
            await rig.service.publish("a/x", pts([str(n)]), resolution=STEP, unit="")
            await rig.clock.advance(60)
        await rig.clock.advance(200 * 86400)
        removed = await rig.service.cleanup()
        return removed, await rig.db.call(lambda conn: len(list_versions(conn, "a/x", 1000)))

    assert run(tmp_path, body) == (119, 1)


def test_two_instances_and_a_concurrent_double_publish_get_gapless_versions(tmp_path):
    async def body(rig):
        calls = []
        for n in range(20):
            key = "sgi_1/x" if n % 2 == 0 else "sgi_2/x"
            calls.append(rig.service.publish(key, pts([str(n)]), resolution=STEP, unit=""))
        results = await asyncio.gather(*calls)
        versions = await rig.db.call(
            lambda conn: {
                k: sorted(v.version for v in list_versions(conn, k, 100))
                for k in ("sgi_1/x", "sgi_2/x")
            }
        )
        return results, versions

    results, versions = run(tmp_path, body)
    assert versions == {"sgi_1/x": list(range(1, 11)), "sgi_2/x": list(range(1, 11))}
    assert all(r.created for r in results)


def test_database_errors_become_series_unavailable_and_are_counted(tmp_path):
    async def body(rig):
        async def broken(work):
            raise sqlite3.OperationalError("disk I/O error")

        rig.db.call = broken
        errors = []
        for action in (
            rig.service.publish("a/x", pts(["1"]), resolution=STEP, unit=""),
            rig.service.read("a/x"),
            rig.service.keys(),
            rig.service.versions("a/x", 10),
            rig.service.info("a/x"),
            rig.service.cleanup(),
        ):
            with pytest.raises(SeriesUnavailable):
                await action
            errors.append(1)
        return len(errors), rig.service.counters()["publish_errors"]

    assert run(tmp_path, body) == (6, 1)


def test_a_closed_database_is_series_unavailable_not_a_crash(tmp_path):
    async def main():
        async with Rig(tmp_path) as rig:
            service = rig.service
        with pytest.raises(SeriesUnavailable):
            await service.read("a/x")

    asyncio.run(main())


def test_run_logs_each_failure_kind_once_and_keeps_going(tmp_path, caplog):
    async def body(rig):
        calls = []

        async def failing(work):
            calls.append(1)
            raise sqlite3.OperationalError("boom")

        rig.db.call = failing
        task = asyncio.create_task(rig.service.run())
        for _ in range(4):
            await rig.clock.advance(21_600 + 130)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return len(calls)

    with caplog.at_level(logging.ERROR, logger="confluxius.series_service"):
        calls = run(tmp_path, body)

    assert calls >= 3  # it kept trying
    assert sum("series failed: SeriesUnavailable" in r.getMessage() for r in caplog.records) == 1


async def settled(rig, done):
    """Wait (really) until the cleanup of the loop has finished, then return its time."""
    for _ in range(300):
        status = rig.service.status()
        if done(status):
            return status["last_cleanup"]
        await asyncio.sleep(0.01)
    return None


def test_run_cleans_after_two_minutes_and_then_every_six_hours(tmp_path):
    async def body(rig):
        await rig.service.publish("a/x", pts(["1"]), resolution=STEP, unit="")
        await rig.clock.advance(3600)
        await rig.service.publish("a/x", pts(["2"]), resolution=STEP, unit="")
        await rig.clock.advance(200 * 86400)
        await rig.service.publish("a/x", pts(["3"]), resolution=STEP, unit="")
        task = asyncio.create_task(rig.service.run())
        await asyncio.sleep(0)
        before = rig.service.status()["last_cleanup"]
        await rig.clock.advance(119)
        still = rig.service.status()["last_cleanup"]
        await rig.clock.advance(2)
        first = await settled(rig, lambda s: s["last_cleanup"] is not None)
        await rig.service.publish("a/x", pts(["4"]), resolution=STEP, unit="")
        await rig.clock.advance(21_600 + 5)
        second = await settled(rig, lambda s: s["last_cleanup"] not in (None, first))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return before, still, first, second, rig.service.counters()["cleaned"]

    before, still, first, second, cleaned = run(tmp_path, body)
    assert before is None and still is None  # nothing before the two minutes are over
    assert first is not None and second is not None and second > first
    assert cleaned == 2  # versions 1 and 2, once


def test_status_and_counters(tmp_path):
    async def body(rig):
        await rig.service.publish("a/x", pts(["1"]), resolution=STEP, unit="")
        await rig.service.publish("a/y", pts(["1"]), resolution=STEP, unit="")
        await rig.service.publish("a/y", pts(["1"]), resolution=STEP, unit="")
        await rig.service.keys()
        return rig.service.status(), await rig.db.call(list_latest)

    status, latest = run(tmp_path, body)
    assert status["available"] is True and status["keys"] == 2
    assert (status["versions_written"], status["unchanged"], status["publish_errors"]) == (2, 1, 0)
    assert (status["cleaned"], status["last_cleanup"]) == (0, None)
    assert len(latest) == 2
