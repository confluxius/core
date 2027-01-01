"""What the store remembers of finished periods must never differ from their hours."""

import asyncio
import random
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from confluxius.core.statistics import StatRow, TooManyRows
from confluxius.storage import statistics as module
from confluxius.storage.database import Database
from confluxius.storage.statistics import StatisticsStore
from confluxius.storage.statistics_memory import PeriodMemory
from confluxius.storage.statistics_periods import RawHour

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
DAY = 86400
BEGIN = 20_000 * DAY
FAR = BEGIN + 1000 * DAY


def part(hour: int, *, uid: str = "e1", offset: int = 0, value: int = 10) -> StatRow:
    number = Decimal(value)
    return StatRow(
        uid, BEGIN + hour * 3600, offset, 1_800_000, number, number, number, number, None, None
    )


class Reads:
    """The windows read from the table."""

    def __init__(self, monkeypatch) -> None:
        self.windows: list[tuple[int, int]] = []
        original = module._raw_hours

        def recording(conn, uid, start_s, end_s, limit) -> list[RawHour]:
            self.windows.append((start_s, end_s))
            return original(conn, uid, start_s, end_s, limit)

        monkeypatch.setattr(module, "_raw_hours", recording)


@pytest.fixture
def reads(monkeypatch) -> Reads:
    return Reads(monkeypatch)


def run(path, body):
    async def main():
        db = Database(path / "m.db")
        await db.open(NOW)
        try:
            return await body(StatisticsStore(db), StatisticsStore(db))
        finally:
            await db.close()

    return asyncio.run(main())


def test_only_the_last_day_is_read_again(tmp_path, reads):
    async def body(store, _):
        store.write([part(h) for h in range(60)])
        first = await store.read_periods("e1", BEGIN, FAR, "day")
        return first, await store.read_periods("e1", BEGIN, FAR, "day")

    first, second = run(tmp_path, body)

    assert first == second
    assert [d.hours for d in second] == [24, 24, 12]
    assert reads.windows == [(BEGIN, FAR), (BEGIN + 2 * DAY, FAR)]


def test_new_hours_of_the_last_day_and_the_next_one_are_seen(tmp_path, reads):
    async def body(store, _):
        store.write([part(h) for h in range(47)])
        await store.read_periods("e1", BEGIN, FAR, "day")
        store.write([part(46), part(47), part(48)])
        return await store.read_periods("e1", BEGIN, FAR, "day")

    days = run(tmp_path, body)

    assert [d.hours for d in days] == [24, 24, 1]
    assert days[1].increase == 250  # the second part of an hour counts too
    assert len(reads.windows) == 2 and reads.windows[1][0] == BEGIN + DAY


def test_an_hour_written_later_into_a_finished_day_is_seen(tmp_path, reads):
    async def body(store, _):
        store.write([part(h) for h in range(60) if h != 3])
        await store.read_periods("e1", BEGIN, FAR, "day")
        store.write([part(3)])
        return await store.read_periods("e1", BEGIN, FAR, "day")

    days = run(tmp_path, body)

    assert [d.hours for d in days] == [24, 24, 12]
    assert reads.windows == [(BEGIN, FAR), (BEGIN, FAR)]


def test_an_earlier_end_does_not_show_later_days(tmp_path):
    async def body(store, _):
        store.write([part(h) for h in range(72)])
        await store.read_periods("e1", BEGIN, FAR, "day")
        return (
            await store.read_periods("e1", BEGIN, BEGIN + 30 * 3600, "day"),
            await store.read_periods("e1", BEGIN, FAR, "day"),
        )

    short, full = run(tmp_path, body)

    assert [d.hours for d in short] == [24, 6]
    assert [d.hours for d in full] == [24, 24, 24]


def test_the_limit_of_hours_counts_the_remembered_ones(tmp_path):
    async def body(store, _):
        store.write([part(h) for h in range(60)])
        await store.read_periods("e1", BEGIN, FAR, "day", max_rows=60)
        with pytest.raises(TooManyRows):
            await store.read_periods("e1", BEGIN, FAR, "day", max_rows=59)

    run(tmp_path, body)


def test_a_caller_that_changes_its_list_changes_nothing_else(tmp_path):
    async def body(store, _):
        store.write([part(h) for h in range(60)])
        for _ in range(2):
            (await store.read_periods("e1", BEGIN, FAR, "day")).clear()
        return await store.read_periods("e1", BEGIN, FAR, "day")

    assert len(run(tmp_path, body)) == 3


def test_a_change_of_the_time_zone_back_to_the_day_before_is_not_remembered(tmp_path):
    """Hour 24 is the next day at +0, hour 25 belongs to the day before at -10 hours."""

    async def body(store, _):
        store.write([part(h, offset=0 if h < 25 else -36000) for h in range(20, 30)])
        for _ in range(2):
            found = await store.read_periods("e1", BEGIN, FAR, "day")
        return found

    assert [d.hours for d in run(tmp_path, body)] == [9, 1]


def test_the_memory_is_bounded_and_forgets_the_least_used():
    memory = PeriodMemory(limit=5)
    hours = [RawHour(i * 3600, 0, 1000, "1", "1", "1", None, None, None) for i in range(4)]
    windows: list[tuple[str, int]] = []

    def read(uid: str) -> None:
        def fetch(start_s: int, end_s: int, limit: int) -> list[RawHour]:
            windows.append((uid, start_s))
            return [h for h in hours if start_s <= h.period_start < end_s][:limit]

        assert len(memory.read((uid, "hour", 0), 99999, 100, lambda _: (1, None), fetch)) == 4

    for uid in ("a", "b", "b", "a"):  # three finished hours each: only one fits
        read(uid)

    assert windows == [("a", 0), ("b", 0), ("b", 3 * 3600), ("a", 0)]
    assert memory.size == 3


@pytest.mark.parametrize("seed", range(6))
def test_a_store_with_a_memory_answers_like_a_new_one(tmp_path, seed):
    rng = random.Random(seed)

    def some_parts(hour: int) -> list[StatRow]:
        late = rng.random() < 0.15
        at = rng.randrange(hour) if late else hour
        offset = rng.choice([0, 3600, 3600, 7200, -36000])
        return [part(at, uid=rng.choice("ab"), offset=offset, value=rng.randint(-99, 99))]

    async def body(store, _):
        hour = 1
        for _ in range(250):
            hour += rng.choice([0, 1, 1, 5, 30])
            store.write(some_parts(hour))
            start = BEGIN + rng.choice([0, 0, 0, 7 * 3600, 10 * DAY])
            end = rng.choice([FAR, FAR, BEGIN + hour * 3600, BEGIN + rng.randint(1, hour) * 3600])
            period = rng.choice(["hour", "day", "month", "year"])
            uid = rng.choice("ab")
            fresh = StatisticsStore(store._db)
            expected = await fresh.read_periods(uid, start, end, period)
            assert await store.read_periods(uid, start, end, period) == expected

    run(tmp_path, body)
