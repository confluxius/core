import asyncio
import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from confluxius.core.state import State
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage.database import Database
from confluxius.storage.history import VALUE_TYPE, HistoryStore, RawPoint, RawRow, raw_row
from confluxius.storage.history_query import entry_of, thin

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def point(ts, value, quality=Quality.VALID):
    return RawPoint(ts, value, quality)


def test_a_short_series_is_returned_unchanged():
    points = [point(i * 1000, Decimal(i)) for i in range(10)]

    assert thin(points, 0, 10_000, 100) == points


def test_thinning_keeps_the_extremes_and_the_time_order():
    points = [point(i * 100, Decimal(round(1000 * math.sin(i / 50)))) for i in range(10_000)]
    result = thin(points, 0, 1_000_000, 1000)

    values = [p.value for p in result]
    assert len(result) <= 1000
    assert max(values) == max(p.value for p in points)
    assert min(values) == min(p.value for p in points)
    assert [p.ts_ms for p in result] == sorted(p.ts_ms for p in result)


def test_non_numbers_keep_only_the_last_point_of_a_bucket_and_gaps_stay_visible():
    texts = [point(i * 100, f"s{i}") for i in range(300)]
    mixed = [point(i * 100, Decimal(i)) for i in range(299)]
    mixed.append(point(29_900, None, Quality.UNAVAILABLE))

    from_text = thin(texts, 0, 30_000, 30)
    from_mixed = thin(mixed, 0, 30_000, 30)

    assert len(from_text) <= 30
    assert from_text[0].value == "s29"  # the last point of the first bucket (10 buckets of 3000 ms)
    assert any(p.quality is Quality.UNAVAILABLE for p in from_mixed)


def test_the_store_thins_in_the_database_thread_and_reports_it(tmp_path):
    async def main():
        db = Database(tmp_path / "q.db")
        await db.open(NOW)
        try:
            store = HistoryStore(db)
            start = NOW - timedelta(hours=2)
            store.write(
                [
                    raw_row(
                        State(
                            entity_uid="e1",
                            value=Decimal(i),
                            measured_at=start + timedelta(seconds=i),
                            received_at=NOW,
                            quality=Quality.VALID,
                        )
                    )
                    for i in range(5000)
                ]
            )
            lo = int(start.timestamp() * 1000)
            hi = lo + 5_000_000
            big = await store.read("e1", lo, hi, 300)
            small = await store.read("e1", lo, hi, 5000)
            empty = await store.read("e1", hi + 1, hi + 10, 300)
            return big, small, empty
        finally:
            await db.close()

    big, small, empty = asyncio.run(main())

    assert big.thinned is True and len(big.points) <= 300
    assert small.thinned is False and len(small.points) == 5000
    assert empty.points == [] and empty.thinned is False


def test_a_huge_range_with_data_in_a_small_part_is_still_resolved_finely(tmp_path):
    async def main():
        db = Database(tmp_path / "r.db")
        await db.open(NOW)
        try:
            store = HistoryStore(db)
            start = NOW - timedelta(hours=1)
            store.write(
                [
                    raw_row(
                        State(
                            entity_uid="e1",
                            value=Decimal(i % 100),
                            measured_at=start + timedelta(seconds=i),
                            received_at=NOW,
                            quality=Quality.VALID,
                        )
                    )
                    for i in range(3000)
                ]
            )
            return await store.read("e1", 0, 4_000_000_000_000, 300)
        finally:
            await db.close()

    result = asyncio.run(main())

    assert result.thinned is True
    assert 150 <= len(result.points) <= 300


def test_a_thinner_fed_in_pieces_gives_the_same_result_as_thin():
    from confluxius.storage.history_query import Thinner

    points = [point(i * 100, Decimal(round(1000 * math.sin(i / 50)))) for i in range(10_000)]
    thinner = Thinner(0, 1_000_000, 300)
    for start in range(0, 10_000, 777):
        thinner.add_all(map(entry_of, points[start : start + 777]))

    assert thinner.result() == thin(iter(points), 0, 1_000_000, 300)


def test_a_long_read_is_paged_so_other_database_work_gets_in_between(tmp_path):
    async def main():
        db = Database(tmp_path / "p.db")
        await db.open(NOW)
        try:
            store = HistoryStore(db, page_rows=1000)
            start = NOW - timedelta(hours=3)
            store.write(
                [
                    raw_row(
                        State(
                            entity_uid="e1",
                            value=Decimal(i),
                            measured_at=start + timedelta(seconds=i),
                            received_at=NOW,
                            quality=Quality.VALID,
                        )
                    )
                    for i in range(5000)
                ]
            )
            lo = int(start.timestamp() * 1000)
            order = []

            async def reader():
                result = await store.read("e1", lo, lo + 5_000_000, 300)
                order.append("read done")
                return result

            async def probe():
                for _ in range(3):
                    await db.call(lambda conn: conn.execute("SELECT 1").fetchone())
                    order.append("probe")
                    await asyncio.sleep(0)

            result, _ = await asyncio.gather(reader(), probe())
            return result, order
        finally:
            await db.close()

    result, order = asyncio.run(main())

    assert result.thinned is True and len(result.points) <= 300
    assert order.index("probe") < order.index("read done")


def test_reading_decodes_the_rows_in_the_database_thread_not_on_the_event_loop(
    tmp_path, monkeypatch
):
    import threading

    from confluxius.storage import history as history_module

    threads = set()
    original = history_module._decode

    def recording(entity_uid, row):
        threads.add(threading.current_thread().name)
        return original(entity_uid, row)

    monkeypatch.setattr(history_module, "_decode", recording)

    async def main():
        db = Database(tmp_path / "t.db", thread_name="history-test-db")
        await db.open(NOW)
        try:
            store = HistoryStore(db, page_rows=500)
            start = NOW - timedelta(hours=2)
            store.write(
                [
                    raw_row(
                        State(
                            entity_uid="e1",
                            value=Decimal(i),
                            measured_at=start + timedelta(seconds=i),
                            received_at=NOW,
                            quality=Quality.VALID,
                        )
                    )
                    for i in range(3000)
                ]
            )
            lo = int(start.timestamp() * 1000)
            await store.read("e1", lo, lo + 3_000_000, 100)  # thinned, paged
            await store.read("e1", lo, lo + 3_000_000, 5000)  # all rows
        finally:
            await db.close()

    asyncio.run(main())

    assert threads == {"history-test-db"}


def row_of(p):
    state = State(
        entity_uid="e1", value=p.value, measured_at=NOW, received_at=NOW, quality=p.quality
    )
    return raw_row(state, p.ts_ms)


def test_reading_gives_the_points_that_decoding_every_row_would_give(tmp_path):
    """Rows are chosen before they are decoded; what comes out must not change by that."""
    rng = random.Random(7)
    begin = int(NOW.timestamp() * 1000)
    odd = [Decimal("1E+400"), Decimal("-1E+400"), None, True, "eco"]
    points = []
    for i in range(4000):
        value = rng.choice(odd) if i % 9 == 0 else Decimal(rng.randrange(-500, 500)) / 7
        quality = Quality.IMPLAUSIBLE if i % 31 == 0 else Quality.VALID
        if value is None:
            quality = Quality.UNAVAILABLE
        points.append(point(begin + i * 1000 + rng.randrange(900), value, quality))

    async def main():
        db = Database(tmp_path / "o.db")
        await db.open(NOW)
        try:
            store = HistoryStore(db, page_rows=700)
            store.write([row_of(p) for p in points])
            unreadable = RawRow("e1", begin + 950, VALUE_TYPE["decimal"], "oops", 0)
            store.write([unreadable])
            return await store.read("e1", begin, begin + 5_000_000, 300)
        finally:
            await db.close()

    found = asyncio.run(main())
    first = min(points[0].ts_ms, begin + 950)
    assert found.thinned
    assert found.points == thin(points, first, points[-1].ts_ms + 1, 300)


def test_the_extremes_of_a_page_are_the_first_lowest_and_highest_of_each_bucket():
    from confluxius.storage.history_query import Thinner

    thinner = Thinner(0, 100, 6)  # two buckets of 50 ms

    assert thinner.extremes([0, 10, 20, 30, 60, 99], [2.0, 1.0, 1.0, 2.0, 5.0, 5.0]) == [0, 1, 4]
    assert thinner.extremes([], []) == []
    assert thinner.extremes([-5, 200], [1.0, 2.0]) == [0, 1]  # beyond the range: the outer ones


def _odd_row(rng, ts):
    """A row as it may lie in the table, now and then one that is no ordinary number."""
    kind = rng.random()
    if kind < 0.80:
        return ts, 1, str(rng.choice([rng.randint(-3, 3), Decimal(rng.randint(-999, 999)) / 7])), 0
    if kind < 0.85:
        return ts, 1, str(rng.randint(-9, 9)), rng.choice([1, 2])
    if kind < 0.90:
        return ts, 0, None, 3
    if kind < 0.94:
        return ts, 3, rng.choice(["Standby", "a,b", ""]), 0
    if kind < 0.96:
        return ts, 2, "true", 0
    if kind < 0.98:
        return ts, 1, rng.choice(["1E+400", "-2E+400", "0.10000000000000000000001"]), 0
    return ts, 1, "1", 0


def _read_back(path, rows, page_rows, max_points, window):
    async def main():
        db = Database(path)
        await db.open(NOW)
        try:

            def fill(conn):
                conn.execute("INSERT INTO history_entities (id, entity_uid) VALUES (1, 'e1')")
                conn.executemany(
                    "INSERT INTO raw_history (entity, ts, value_type, value, quality, seq)"
                    " VALUES (1, ?, ?, ?, ?, ?)",
                    [(*row, number) for number, row in enumerate(rows)],
                )

            await db.call(fill)
            return await HistoryStore(db, page_rows=page_rows).read("e1", *window, max_points)
        finally:
            await db.close()

    return asyncio.run(main())


@pytest.mark.parametrize("seed", range(12))
def test_reading_in_one_piece_leaves_the_points_that_row_by_row_leaves(tmp_path, seed):
    rng = random.Random(seed)
    times = sorted(rng.sample(range(-5_000, 900_000), 3000))
    rows = [_odd_row(rng, ts) for ts in times]
    if seed % 3 == 0:  # unreadable: skipped, and it disturbs no other row
        rows[100] = (rows[100][0], 1, "1,2", 0)
        rows[200] = (rows[200][0], 1, None, 0)
        rows[300] = (rows[300][0], 1, "NaN", 0)
    start, end = rng.choice([(-9_000, 10**6), (50_000, 700_001)])
    max_points, page_rows = rng.choice([30, 300, 1000]), rng.choice([499, 20_000])
    inside = [row for row in rows if start <= row[0] < end]
    points = HistoryStore._decode_all("e1", inside)

    found = _read_back(tmp_path / "o.db", rows, page_rows, max_points, (start, end))

    assert found.thinned is True
    assert found.points == thin(iter(points), inside[0][0], inside[-1][0] + 1, max_points)


@pytest.mark.parametrize(("count", "thinned"), [(300, False), (301, True)])
def test_a_window_is_thinned_from_one_row_more_than_wanted_on(tmp_path, count, thinned):
    rows = [(i * 1000, 1, str(i), 0) for i in range(count)]

    found = _read_back(tmp_path / "c.db", rows, 20_000, 300, (0, 10**9))

    assert found.thinned is thinned
    assert (len(found.points) == count) is not thinned


def test_a_missing_value_and_one_with_a_comma_do_not_shift_the_others(tmp_path):
    rows = [(i * 1000, 1, str(i), 0) for i in range(1000)]
    rows[100], rows[500] = (100_000, 1, None, 0), (500_000, 1, "7,7", 0)

    found = _read_back(tmp_path / "s.db", rows, 20_000, 300, (0, 10**9))

    assert len(found.points) > 150
    assert all(p.value == p.ts_ms // 1000 for p in found.points)
