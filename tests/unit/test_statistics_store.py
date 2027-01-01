import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.statistics import HourRow, StatRow
from confluxius.storage.database import Database
from confluxius.storage.statistics import StatisticsStore, _Changes

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
HOUR = 3600 * 10


def run_with_store(path, body):
    async def main():
        db = Database(path)
        await db.open(NOW)
        try:
            return await body(db, StatisticsStore(db))
        finally:
            await db.close()

    return asyncio.run(main())


def row(uid="e1", start=HOUR, offset=3600, valid=3600, **changes):
    values = {
        "mean": Decimal(10),
        "minimum": Decimal(5),
        "maximum": Decimal(12),
        "increase": None,
        "energy_positive": None,
        "energy_negative": None,
    }
    values.update(changes)
    return StatRow(uid, start, offset, valid * 1000, **values)  # `valid` in seconds


def test_a_row_round_trips_with_all_fields(tmp_path):
    original = row(
        increase=Decimal("1.5"), energy_positive=Decimal(200), energy_negative=Decimal(0)
    )

    async def body(db, store):
        store.write([original])
        return await store.read_hours("e1", 0, 10**9), await store.count()

    rows, count = run_with_store(tmp_path / "a.db", body)

    assert rows == [original]
    assert count == 1


def test_two_partial_rows_of_one_hour_are_merged(tmp_path):
    first = row(
        valid=1800,
        mean=Decimal(10),
        minimum=Decimal(5),
        maximum=Decimal(12),
        increase=Decimal(1),
        energy_positive=Decimal(100),
        energy_negative=Decimal(10),
    )
    second = row(
        valid=1800,
        mean=Decimal(30),
        minimum=Decimal(8),
        maximum=Decimal(40),
        increase=Decimal(2),
        energy_positive=Decimal(50),
        energy_negative=Decimal(5),
    )

    async def body(db, store):
        store.write([first])
        store.write([second])
        return await store.read_hours("e1", 0, 10**9)

    (merged,) = run_with_store(tmp_path / "b.db", body)

    assert merged.valid_ms == 3_600_000
    assert merged.mean == Decimal(20)
    assert (merged.minimum, merged.maximum) == (Decimal(5), Decimal(40))
    assert merged.increase == Decimal(3)
    assert (merged.energy_positive, merged.energy_negative) == (Decimal(150), Decimal(15))


def test_a_partial_row_without_a_mean_does_not_spoil_the_mean_of_the_other(tmp_path):
    counter = row(
        valid=600,
        mean=None,
        minimum=None,
        maximum=None,
        increase=Decimal(4),
    )
    measured = row(valid=1200, mean=Decimal(10))

    async def body(db, store):
        store.write([measured, counter])
        return await store.read_hours("e1", 0, 10**9)

    (merged,) = run_with_store(tmp_path / "c.db", body)

    assert merged.mean == Decimal(10)
    assert merged.valid_ms == 1_800_000
    assert merged.increase == Decimal(4)


def test_a_row_without_valid_time_is_merged_without_dividing_by_zero(tmp_path):
    async def body(db, store):
        store.write([row(valid=0, mean=None, minimum=None, maximum=None, increase=Decimal(2))])
        store.write([row(valid=0, mean=None, minimum=None, maximum=None, increase=Decimal(3))])
        return await store.read_hours("e1", 0, 10**9)

    (merged,) = run_with_store(tmp_path / "d.db", body)

    assert merged.valid_ms == 0 and merged.mean is None
    assert merged.increase == Decimal(5)


def test_valid_time_never_exceeds_the_hour(tmp_path):
    async def body(db, store):
        store.write([row(valid=3000)])
        store.write([row(valid=3000)])
        return await store.read_hours("e1", 0, 10**9)

    (merged,) = run_with_store(tmp_path / "e.db", body)

    assert merged.valid_ms == 3_600_000


def test_numbers_at_the_decimal_limit_do_not_raise_out_of_the_write(tmp_path):
    async def body(db, store):
        store.write([row(mean=Decimal("9E+999999"), valid=1800)])
        store.write([row(mean=Decimal("9E+999999"), valid=1800)])
        store.write([row(start=HOUR * 2)])  # a later row still goes in
        await db.call(lambda conn: None)
        return await store.read_hours("e1", 0, 10**9), store.errors, db.failed_writes

    rows, errors, failed = run_with_store(tmp_path / "f.db", body)

    assert [r.period_start for r in rows][-1] == HOUR * 2
    assert errors >= 1
    assert failed == 0


def test_read_hours_is_half_open_sorted_and_empty_for_an_unknown_entity(tmp_path):
    async def body(db, store):
        store.write([row(start=HOUR * 3), row(start=HOUR), row(start=HOUR * 2)])
        window = await store.read_hours("e1", HOUR, HOUR * 3)
        return window, await store.read_hours("nobody", 0, 10**9)

    window, nobody = run_with_store(tmp_path / "g.db", body)

    assert [r.period_start for r in window] == [HOUR, HOUR * 2]
    assert nobody == []


def test_parts_with_odd_milliseconds_merge_to_exactly_the_hour(tmp_path):
    first = row(valid=0)
    first = (
        StatRow(**{**first.__dict__, "valid_ms": 1_800_500})
        if hasattr(first, "__dict__")
        else first
    )

    async def body(db, store):
        store.write(
            [StatRow("e1", HOUR, 3600, 1_800_500, Decimal(10), None, None, None, None, None)]
        )
        store.write(
            [StatRow("e1", HOUR, 3600, 1_799_500, Decimal(10), None, None, None, None, None)]
        )
        return await store.read_hours("e1", 0, 10**9)

    (merged,) = run_with_store(tmp_path / "ms.db", body)

    assert merged.valid_ms == 3_600_000


def test_last_counter_values_are_stored_with_the_rows_and_loaded_back(tmp_path):
    async def body(db, store):
        store.write([row()], counters={"c1": Decimal("1010.5")})
        store.write([], counters={"c1": Decimal(1020), "c2": Decimal(3)})
        return await store.load_counters()

    counters = run_with_store(tmp_path / "cnt.db", body)

    assert counters == {"c1": Decimal(1020), "c2": Decimal(3)}


def test_a_long_read_of_periods_is_refused_and_aggregated_in_the_database_thread(
    tmp_path, monkeypatch
):
    import threading

    import pytest

    from confluxius.core.statistics import TooManyRows
    from confluxius.storage import statistics_memory as module

    threads = set()
    original = module.aggregate

    def recording(rows, period):
        threads.add(threading.current_thread().name)
        return original(rows, period)

    monkeypatch.setattr(module, "aggregate", recording)

    async def main():
        db = Database(tmp_path / "per.db", thread_name="stats-test-db")
        await db.open(NOW)
        try:
            store = StatisticsStore(db)
            store.write([row(start=HOUR + i * 3600) for i in range(30)])
            days = await store.read_periods("e1", 0, 10**9, "day", max_rows=100)
            with pytest.raises(TooManyRows):
                await store.read_periods("e1", 0, 10**9, "day", max_rows=10)
            return days
        finally:
            await db.close()

    days = asyncio.run(main())

    assert sum(d.hours for d in days) == 30
    assert threads == {"stats-test-db"}


def test_an_overflowing_mean_keeps_the_other_fields_of_the_part(tmp_path):
    async def body(db, store):
        store.write([row(mean=Decimal("9E+999999"), valid=1800, increase=Decimal(1))])
        store.write([row(mean=Decimal("9E+999999"), valid=1800, increase=Decimal(2))])
        return await store.read_hours("e1", 0, 10**9), store.errors

    (merged,), errors = run_with_store(tmp_path / "ov.db", body)

    assert merged.increase == Decimal(3)
    assert merged.valid_ms == 3_600_000
    assert merged.mean == Decimal("9E+999999")  # the stored mean stays
    assert errors == 1


FAIL_TRIGGER = (
    "CREATE TABLE IF NOT EXISTS fail (x);"
    "CREATE TRIGGER IF NOT EXISTS fail_insert BEFORE INSERT ON statistics"
    " WHEN EXISTS (SELECT 1 FROM fail) BEGIN SELECT RAISE(ABORT, 'test'); END;"
)


async def failing(db, on):
    def work(conn):
        conn.executescript(FAIL_TRIGGER)
        conn.execute("DELETE FROM fail")
        if on:
            conn.execute("INSERT INTO fail VALUES (1)")

    await db.call(work)


def test_a_failed_flush_is_retried_with_the_next_one_and_counted_once(tmp_path):
    async def body(db, store):
        await failing(db, True)
        store.write([row(valid=600, increase=Decimal(1))], counters={"c1": Decimal(10)})
        await db.call(lambda conn: None)
        failed_once = await store.read_hours("e1", 0, 10**9)
        await failing(db, False)
        store.write([row(valid=600, increase=Decimal(2))])
        await db.call(lambda conn: None)
        store.write([])  # nothing held back any more: nothing written twice
        await db.call(lambda conn: None)
        return (
            failed_once,
            await store.read_hours("e1", 0, 10**9),
            await store.load_counters(),
            store.merged,
            store.retried,
        )

    before, (merged,), counters, merged_parts, retried = run_with_store(tmp_path / "r.db", body)

    assert before == []
    assert merged.increase == Decimal(3) and merged.valid_ms == 1_200_000
    assert counters == {"c1": Decimal(10)}
    assert merged_parts == 2
    assert retried == 1


def test_parts_held_back_are_bounded(tmp_path):
    from confluxius.storage.statistics import MAX_RETRY_PARTS

    async def body(db, store):
        await failing(db, True)
        store.write([row(start=HOUR * (i + 1)) for i in range(MAX_RETRY_PARTS + 1)])
        await db.call(lambda conn: None)
        await failing(db, False)
        store.write([])
        await db.call(lambda conn: None)
        return await store.count(), store.dropped_parts

    count, dropped = run_with_store(tmp_path / "b2.db", body)

    assert count == MAX_RETRY_PARTS
    assert dropped == 1


def test_a_foreign_failure_in_the_same_batch_neither_loses_nor_doubles_parts(tmp_path):
    async def body(db, store):
        await failing(db, True)
        store.write([row(valid=600, increase=Decimal(1))])  # fails, held back
        await db.call(lambda conn: None)
        await failing(db, False)
        store.write([row(valid=600, increase=Decimal(2))])  # takes over the held part
        db.submit(lambda conn: conn.execute("INSERT INTO nowhere VALUES (1)"))  # same batch
        await db.call(lambda conn: None)
        store.write([])
        await db.call(lambda conn: None)
        return await store.read_hours("e1", 0, 10**9), store.merged

    (merged,), parts = run_with_store(tmp_path / "fb.db", body)

    assert merged.increase == Decimal(3) and merged.valid_ms == 1_200_000
    assert parts == 2


def test_parts_held_back_survive_a_second_failure_in_a_row(tmp_path):
    async def body(db, store):
        await failing(db, True)
        store.write([row(valid=600, increase=Decimal(1))])
        await db.call(lambda conn: None)
        store.write([row(valid=600, increase=Decimal(2))])  # fails again, carrying the first
        await db.call(lambda conn: None)
        await failing(db, False)
        store.write([row(valid=600, increase=Decimal(4))])
        await db.call(lambda conn: None)
        return await store.read_hours("e1", 0, 10**9), store.dropped_parts

    (merged,), dropped = run_with_store(tmp_path / "two.db", body)

    assert merged.increase == Decimal(7)
    assert dropped == 0


def test_the_balance_reads_several_entities_and_computes_in_the_database_thread(tmp_path):
    import threading

    import pytest

    from confluxius.core.statistics import TooManyRows

    seen = {}

    def compute(rows, spans):
        seen["spans"] = spans
        seen["thread"] = threading.current_thread().name
        return {uid: [r.period_start for r in found] for uid, found in rows.items()}

    async def main():
        db = Database(tmp_path / "bal.db", thread_name="balance-test-db")
        await db.open(NOW)
        try:
            store = StatisticsStore(db)
            store.write([row("a", HOUR), row("a", HOUR + 3600), row("b", HOUR + 3600)])
            store.write([row("c", HOUR)])
            found = await store.read_balance(
                ["a", "b", "x"], HOUR + 3600, HOUR + 7200, compute, siblings=["c"]
            )
            with pytest.raises(TooManyRows):  # the window, not the rows, is too long
                await store.read_balance(["x"], 0, 11 * 3600, compute, max_rows=10)
            return found
        finally:
            await db.close()

    found = asyncio.run(main())
    assert found == {"a": [HOUR + 3600], "b": [HOUR + 3600], "x": []}
    # over all hours, not only those of the window
    assert seen["spans"] == {
        "a": (HOUR, HOUR + 3600),
        "b": (HOUR + 3600, HOUR + 3600),
        "c": (HOUR, HOUR),
    }
    assert seen["thread"] == "balance-test-db"


def test_the_store_names_the_earliest_hour_written_since_a_token(tmp_path):
    async def body(db, store):
        first, _ = store.changed_from(0)
        seen = []
        for start in (HOUR, HOUR * 3, HOUR * 2):
            store.write([row(start=start)])
            await store.count()
            seen.append(store.changed_from(first)[1])
        token, _ = store.changed_from(first)
        return first, seen, store.changed_from(token), store.changed_from(1)

    first, seen, quiet, later = run_with_store(tmp_path / "a.db", body)
    assert first == 0
    assert seen == [HOUR] * 3
    assert quiet == (3, None)
    assert later == (3, HOUR * 2)


def test_very_many_written_hours_only_make_the_answer_earlier():
    changes = _Changes()
    for hour in range(3000):
        changes.add(hour)
    assert changes.since(2999) == (3000, 2999)
    assert changes.since(500)[1] <= 500
    assert len(changes._entries) <= 1000


def test_only_the_wanted_fields_of_several_entities_are_read(tmp_path):
    full = row(increase=Decimal(3), energy_positive=Decimal(5), energy_negative=Decimal(7))

    async def body(db, store):
        store.write([full, replace(full, entity_uid="e2")])
        wanted = {
            "e1": {"increase"},
            "e2": {"energy_positive", "energy_negative"},
            "e3": {"increase"},
        }
        return await store.read_hours_of(wanted, 0, 10**9)

    found = run_with_store(tmp_path / "a.db", body)
    assert found["e1"] == [HourRow(HOUR, 3600, 3_600_000, increase=Decimal(3))]
    assert found["e2"] == [
        HourRow(HOUR, 3600, 3_600_000, energy_positive=Decimal(5), energy_negative=Decimal(7))
    ]
    assert found["e3"] == []
