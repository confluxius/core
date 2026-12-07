import asyncio
import logging
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from confluxius.core.clock import FakeClock
from confluxius.core.state import State
from confluxius.core.timezones import use_bundled_timezones, zone
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage.database import Database
from confluxius.storage.history import HistoryStore, raw_row
from confluxius.storage.history_cleaner import HistoryCleaner, next_run_delay
from confluxius.storage.history_settings import HistorySettings

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def settings(max_mb=0):
    return HistorySettings(True, 30, 7, max_mb, time(3, 30), ())


def row(uid, moment, value=Decimal(1)):
    return raw_row(
        State(
            entity_uid=uid,
            value=value,
            measured_at=moment,
            received_at=moment,
            quality=Quality.VALID,
        )
    )


def run_with(path, body):
    async def main():
        db = Database(path)
        await db.open(NOW)
        try:
            return await body(db)
        finally:
            await db.close()

    return asyncio.run(main())


async def until(condition, seconds=3.0):
    for _ in range(int(seconds / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)


def cleaner(clock, store, max_mb=0, keep=lambda uid: 7, tz=None, **extra):
    return HistoryCleaner(
        clock=clock,
        store=store,
        settings=settings(max_mb),
        keep_days_for=keep,
        tz=lambda: tz,
        pause_seconds=0,
        **extra,
    )


def test_rows_older_than_the_retention_of_their_entity_are_deleted(tmp_path):
    async def body(db):
        store = HistoryStore(db)
        old, recent = NOW - timedelta(days=8), NOW - timedelta(days=6)
        store.write([row("a", old), row("a", recent), row("b", old), row("b", recent)])
        clean = cleaner(FakeClock(NOW), store, keep=lambda uid: 7 if uid == "a" else 30)
        await clean.clean_once()
        return (
            [p.ts_ms for p in (await store.read("a", 0, 2**62, 10)).points],
            [p.ts_ms for p in (await store.read("b", 0, 2**62, 10)).points],
            clean.counters(),
        )

    a, b, counters = run_with(tmp_path / "a.db", body)

    assert len(a) == 1
    assert len(b) == 2
    assert counters["deleted_expired"] == 1


class CountingStore(HistoryStore):
    def __init__(self, db):
        super().__init__(db)
        self.events = []

    async def delete_older(self, entity_uid, before_ms, limit):
        result = await super().delete_older(entity_uid, before_ms, limit)
        self.events.append("delete")
        return result

    async def entity_uids(self):
        self.events.append("scan")
        return await super().entity_uids()


def test_a_large_cleanup_runs_in_portions_and_leaves_the_database_thread_free(tmp_path):
    async def body(db):
        store = CountingStore(db)
        old = NOW - timedelta(days=10)
        store.write([row("a", old + timedelta(seconds=i)) for i in range(12_000)])
        clean = cleaner(FakeClock(NOW), store, portion_rows=5000)

        async def probe():
            for _ in range(3):
                await db.call(lambda conn: conn.execute("SELECT 1").fetchone())
                store.events.append("probe")
                await asyncio.sleep(0)

        await asyncio.gather(clean.clean_once(), probe())
        return store.events, await store.count()

    events, remaining = run_with(tmp_path / "b.db", body)

    assert remaining == 0
    assert events.count("delete") == 3
    assert events.index("probe") < len(events) - 1 - events[::-1].index("delete")


def test_next_run_follows_the_local_time_including_a_dst_change():
    use_bundled_timezones()
    berlin = zone("Europe/Berlin")

    morning = next_run_delay(datetime(2026, 11, 21, 12, 0, tzinfo=UTC), time(3, 30), berlin)
    fall_back = next_run_delay(datetime(2026, 10, 24, 23, 0, tzinfo=UTC), time(3, 30), berlin)
    without_zone = next_run_delay(datetime(2026, 11, 21, 12, 0, tzinfo=UTC), time(3, 30), None)
    just_after = next_run_delay(datetime(2026, 11, 21, 2, 30, tzinfo=UTC), time(3, 30), berlin)

    assert morning == 14.5 * 3600  # 03:30 CET is 02:30 UTC
    assert fall_back == 3.5 * 3600  # the night with 25 hours: 03:30 CET is 02:30 UTC
    assert without_zone == 15.5 * 3600
    assert just_after == 24 * 3600  # exactly at the time: the next day


def test_run_cleans_once_after_the_startup_delay_and_then_daily(tmp_path):
    async def body(db):
        clock = FakeClock(NOW)
        store = CountingStore(db)
        clean = cleaner(clock, store, tz=None, startup_delay_seconds=120)
        task = asyncio.ensure_future(clean.run())
        await clock.advance(119)
        before = store.events.count("scan")
        await clock.advance(1)
        await until(lambda: clean.counters()["last_run"] > 0)  # the database answers in real time
        first = store.events.count("scan")
        await clock.advance(15.5 * 3600 - 122)  # up to one second before 03:30 UTC
        still = store.events.count("scan")
        await clock.advance(2)
        await until(lambda: store.events.count("scan") >= 2)
        second = store.events.count("scan")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return before, first, still, second

    assert run_with(tmp_path / "c.db", body) == (0, 1, 1, 2)


def test_the_size_limit_deletes_the_oldest_rows_down_to_ninety_percent(tmp_path, caplog):
    async def body(db):
        store = HistoryStore(db)
        start = NOW - timedelta(days=5)
        text = "x" * 200
        store.write([row("a", start + timedelta(seconds=40 * i), text) for i in range(10_000)])
        before = await store.used_bytes()
        clean = cleaner(FakeClock(NOW), store, max_mb=1)
        await clean.clean_once()
        return before, await store.used_bytes(), await store.oldest_ts(), clean.counters()

    with caplog.at_level(logging.WARNING):
        before, after, oldest, counters = run_with(tmp_path / "d.db", body)

    assert before > 1024 * 1024
    assert after <= 0.9 * 1024 * 1024
    assert counters["size_limit_hits"] == 1
    assert counters["deleted_for_size"] > 0
    assert oldest > int((NOW - timedelta(days=5)).timestamp() * 1000)
    assert counters["size_limit_unreachable"] == 0
    assert any("size limit" in record.getMessage() for record in caplog.records)


class Stuck(HistoryStore):
    async def used_bytes(self):
        return 10**9


def test_the_size_limit_ends_even_if_the_used_size_never_drops(tmp_path, caplog):
    async def body(db):
        store = Stuck(db)
        old = NOW - timedelta(days=3)
        store.write([row("a", old + timedelta(seconds=i)) for i in range(100)])
        store.write([row("a", NOW - timedelta(hours=2) + timedelta(seconds=i)) for i in range(10)])
        clean = cleaner(FakeClock(NOW), store, max_mb=1)
        await clean.clean_once()
        return await store.count(), clean.counters()

    with caplog.at_level(logging.WARNING):
        remaining, counters = run_with(tmp_path / "e.db", body)

    assert remaining == 10  # the last 24 hours are never removed for size
    assert counters["size_limit_unreachable"] == 1
    assert any("too small" in record.getMessage() for record in caplog.records)


def test_a_limit_below_the_database_without_raw_values_keeps_the_last_day(tmp_path):
    async def body(db):
        store = Stuck(db)
        store.write([row("a", NOW - timedelta(hours=2) + timedelta(seconds=i)) for i in range(10)])
        clean = cleaner(FakeClock(NOW), store, max_mb=1)
        await clean.clean_once()
        await cleaner(FakeClock(NOW), store, max_mb=1).clean_once()  # a second run ends as well
        return await store.count(), clean.counters()

    remaining, counters = run_with(tmp_path / "g.db", body)

    assert remaining == 10
    assert counters["deleted_for_size"] == 0
    assert counters["size_limit_unreachable"] == 1


def test_a_limit_of_zero_switches_the_size_check_off(tmp_path):
    async def body(db):
        store = HistoryStore(db)
        store.write([row("a", NOW - timedelta(hours=1), "x" * 500) for _ in range(1)])
        clean = cleaner(FakeClock(NOW), store, max_mb=0)
        await clean.clean_once()
        return await store.count(), clean.counters()["size_limit_hits"]

    assert run_with(tmp_path / "f.db", body) == (1, 0)


def test_the_cleanup_time_follows_the_zone(tmp_path):
    async def body(db):
        clock = FakeClock(NOW)
        store = CountingStore(db)
        place = []
        clean = HistoryCleaner(
            clock=clock,
            store=store,
            settings=settings(),
            keep_days_for=lambda uid: 7,
            tz=lambda: place[0] if place else None,
            pause_seconds=0,
            startup_delay_seconds=120,
        )
        task = asyncio.ensure_future(clean.run())
        place.append(zone("Europe/Berlin"))  # saved before the first sleep until the next night
        await clock.advance(120)
        await until(lambda: clean.counters()["last_run"] > 0)
        # 03:30 in Berlin is 02:30 UTC, an hour before the 03:30 UTC without a zone
        await clock.advance(14.5 * 3600 - 122)
        still = store.events.count("scan")
        await clock.advance(2)
        await until(lambda: store.events.count("scan") >= 2)
        later = store.events.count("scan")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return still, later

    use_bundled_timezones()
    assert run_with(tmp_path / "c.db", body) == (1, 2)
