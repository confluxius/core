import asyncio
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from confluxius.core.state import State
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage.database import Database
from confluxius.storage.history import HistoryStore, RawPoint, raw_row
from confluxius.storage.history_query import thin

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
        thinner.add_all(points[start : start + 777])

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
