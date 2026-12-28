import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.state import State
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage.database import Database
from confluxius.storage.history import PENDING_ROWS, HistoryStore, RawRow, raw_row
from confluxius.storage.migrations import MIGRATIONS

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def run_with_store(path, body):
    async def main():
        db = Database(path)
        await db.open(NOW)
        try:
            return await body(db, HistoryStore(db))
        finally:
            await db.close()

    return asyncio.run(main())


def row(uid="e1", ts=1000, value=Decimal(1), quality=Quality.VALID):
    moment = datetime.fromtimestamp(ts / 1000, UTC)
    return raw_row(
        State(entity_uid=uid, value=value, measured_at=moment, received_at=moment, quality=quality)
    )


def test_values_of_every_type_and_the_quality_round_trip(tmp_path):
    values = [Decimal("12.5"), True, "text", None]

    async def body(db, store):
        store.write([row(ts=1000 + i, value=v) for i, v in enumerate(values)])
        store.write([row(ts=2000, value=None, quality=Quality.UNAVAILABLE)])
        return await store.read("e1", 0, 10_000, 100)

    result = run_with_store(tmp_path / "a.db", body)

    assert [p.value for p in result.points] == [*values, None]
    assert result.points[-1].quality is Quality.UNAVAILABLE
    assert result.thinned is False
    assert result.points[0].ts_ms == 1000


def numbered(db):
    return db.call(
        lambda c: c.execute("SELECT ts, value, seq FROM raw_history ORDER BY seq").fetchall()
    )


def last_number(db):
    return db.call(lambda c: c.execute("SELECT last FROM history_sequence").fetchone()[0])


def test_a_row_at_a_taken_millisecond_gets_the_next_free_one(tmp_path):
    async def body(db, store):
        store.write([row(ts=1000, value=Decimal(1)), row(ts=1001, value=Decimal(2))])
        store.write([row(ts=1000, value=Decimal(3))])
        return await numbered(db)

    found = run_with_store(tmp_path / "b.db", body)

    assert found == [(1000, "1", 1), (1001, "2", 2), (1002, "3", 3)]


def test_numbers_are_never_given_twice(tmp_path):
    async def first(db, store):
        store.write([row(ts=1000), row(ts=2000)])

    async def second(db, store):
        await db.call(lambda c: c.execute("DELETE FROM raw_history"))

    async def third(db, store):
        store.write([row(ts=500)])
        return await numbered(db), await last_number(db)

    run_with_store(tmp_path / "n.db", first)
    run_with_store(tmp_path / "n.db", second)
    rows, last = run_with_store(tmp_path / "n.db", third)

    assert rows == [(500, "1", 3)]
    assert last == 3


def test_a_failing_write_in_the_same_batch_does_not_disturb_the_numbers(tmp_path):
    import threading

    async def body(db, store):
        started, release = threading.Event(), threading.Event()

        def gate(conn):
            started.set()
            release.wait(5)

        def broken(conn):
            raise ValueError("broken write")

        db.submit(gate)
        assert await asyncio.to_thread(started.wait, 5)
        # only what waits while the gate holds the thread is one batch, retried one by one
        store.write([row(ts=1000)])
        db.submit(broken)
        store.write([row(ts=2000)])
        release.set()
        return await numbered(db), await last_number(db), db.failed_writes

    rows, last, failed = run_with_store(tmp_path / "r.db", body)

    assert [seq for _, _, seq in rows] == [1, 2]
    assert last == 2
    assert failed == 1


def test_a_database_of_schema_4_keeps_its_rows_without_numbers(tmp_path):
    path = tmp_path / "old.db"

    async def old_schema():
        db = Database(path, migrations=MIGRATIONS[:4])
        await db.open(NOW)
        try:
            await db.call(
                lambda c: c.execute("INSERT INTO history_entities (entity_uid) VALUES ('e1')")
            )
            await db.call(
                lambda c: c.execute("INSERT INTO raw_history VALUES (1, 1000, 1, '1', 0)")
            )
        finally:
            await db.close()

    async def body(db, store):
        before = await numbered(db)
        store.write([row(ts=2000, value=Decimal(2))])
        return before, await numbered(db)

    asyncio.run(old_schema())
    before, after = run_with_store(path, body)

    assert before == [(1000, "1", None)]
    assert after == [(1000, "1", None), (2000, "2", 1)]


def test_reading_by_number_uses_the_index(tmp_path):
    def plan(conn):
        return [r[-1] for r in conn.execute(f"EXPLAIN QUERY PLAN {PENDING_ROWS}", (0, 500))]

    def analyse_an_empty_history(conn):
        # statistics as ANALYZE takes them while there are entities but no rows yet: with a
        # plain JOIN SQLite then scans the entities and sorts every page
        conn.executemany(
            "INSERT INTO history_entities (entity_uid) VALUES (?)",
            [(f"e{i}",) for i in range(20)],
        )
        conn.execute("ANALYZE")

    async def body(db, store):
        fresh = await db.call(plan)
        await db.call(analyse_an_empty_history)
        return fresh, await db.call(plan)

    for steps in run_with_store(tmp_path / "q.db", body):
        assert any("raw_history_seq" in step for step in steps), steps
        assert not any(s.startswith("SCAN") or "TEMP B-TREE" in s for s in steps), steps


def test_extreme_decimals_come_back_exactly(tmp_path):
    values = [Decimal("1E+400"), Decimal("-0.000000000000000000000000001")]

    async def body(db, store):
        store.write([row(ts=1000 + i, value=v) for i, v in enumerate(values)])
        return await store.read("e1", 0, 10_000, 100)

    result = run_with_store(tmp_path / "c.db", body)

    assert [p.value for p in result.points] == values


def test_entities_get_a_number_once(tmp_path):
    async def body(db, store):
        store.write([row("a", 1), row("b", 2)])
        store.write([row("a", 3)])
        uids = await store.entity_uids()
        numbers = await db.call(
            lambda c: c.execute("SELECT COUNT(*) FROM history_entities").fetchone()[0]
        )
        return uids, numbers

    uids, numbers = run_with_store(tmp_path / "d.db", body)

    assert sorted(uids) == ["a", "b"]
    assert numbers == 2


def test_read_of_an_unknown_entity_is_none_and_the_range_is_half_open(tmp_path):
    async def body(db, store):
        store.write([row(ts=ts) for ts in (1000, 2000, 3000)])
        return (
            await store.read("nobody", 0, 10_000, 100),
            await store.read("e1", 1000, 3000, 100),
            await store.read("e1", 5000, 6000, 100),
        )

    unknown, window, empty = run_with_store(tmp_path / "e.db", body)

    assert unknown is None
    assert [p.ts_ms for p in window.points] == [1000, 2000]
    assert empty.points == []


def test_delete_older_removes_the_oldest_rows_up_to_the_limit(tmp_path):
    async def body(db, store):
        store.write([row(ts=ts) for ts in (1000, 2000, 3000, 4000)])
        deleted = await store.delete_older("e1", 3500, 2)
        rest = await store.read("e1", 0, 10_000, 100)
        return deleted, [p.ts_ms for p in rest.points], await store.delete_older("nobody", 9999, 5)

    deleted, rest, none = run_with_store(tmp_path / "f.db", body)

    assert deleted == 2
    assert rest == [3000, 4000]
    assert none == 0


def test_oldest_ts_spans_all_entities_and_is_none_when_empty(tmp_path):
    async def body(db, store):
        empty = await store.oldest_ts()
        store.write([row("a", 5000), row("b", 2000), row("a", 9000)])
        return empty, await store.oldest_ts()

    empty, oldest = run_with_store(tmp_path / "g.db", body)

    assert empty is None
    assert oldest == 2000


def test_used_bytes_excludes_free_pages(tmp_path):
    async def body(db, store):
        store.write([row(ts=ts, value=Decimal(ts)) for ts in range(5000)])
        full = await store.used_bytes()
        while await store.delete_older("e1", 10**9, 5000):
            pass
        return full, await store.used_bytes(), db.size_bytes()

    full, after, file_size = run_with_store(tmp_path / "h.db", body)

    assert 0 < after < full
    assert after <= file_size


def test_raw_row_encodes_type_and_time():
    result = row(ts=1234, value=True)

    assert isinstance(result, RawRow)
    assert (result.entity_uid, result.ts_ms, result.text) == ("e1", 1234, "true")
    assert result.value_type == 2


def test_an_unavailable_state_is_stored_without_its_old_value():
    result = row(value=Decimal("412.5"), quality=Quality.UNAVAILABLE)

    assert (result.value_type, result.text, result.quality) == (0, None, 3)


def test_the_valid_numbers_of_several_entities_are_read_as_floats(tmp_path):
    def points(uid, *found):
        return [RawRow(uid, ts, kind, text, quality) for ts, kind, text, quality in found]

    async def body(db, store):
        store.write(
            [
                *points("a", (1000, 1, "1.5", 0), (2000, 1, "9", 1), (3000, 0, None, 3)),
                *points("b", (1500, 1, "-2", 0), (1600, 3, "text", 0), (5000, 1, "7", 0)),
            ]
        )
        return await store.read_powers(["a", "b", "none"], 1000, 5000)

    found = run_with_store(tmp_path / "a.db", body)
    assert found == {
        "a": [(1000, 1.5), (2000, None), (3000, None)],
        "b": [(1500, -2.0), (1600, None)],
        "none": [],
    }
