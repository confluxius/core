import asyncio
from decimal import Decimal

import pytest
from command_fixtures import (
    BlockingExecutor,
    Targets,
    all_rows,
    new_clock,
    number,
    open_db,
    running,
    settings,
    stamp,
    switch,
)

from confluxius.commands import CommandManager
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin
from confluxius.storage.commands import NewCommand, insert_command, set_state

DIMMER = number()
TARGETS = Targets(DIMMER, switch())


def submit(manager, entity="number.dimmer", value=50, **extra):
    extra.setdefault("origin", Origin.USER)
    return manager.submit(entity_id=entity, setpoint=Decimal(str(value)), **extra)


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def test_each_rejection_code_leaves_a_row_with_reason(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, db, _):
            results = {
                "invalid_setpoint": await manager.submit(
                    entity_id="number.dimmer", setpoint=Decimal("NaN"), origin=Origin.USER
                ),
                "unknown_entity": await submit(manager, "number.nope"),
                "point_not_writable": await submit(manager, "sensor.power"),
                "out_of_range": await submit(manager, value=101),
                "bad_step": await submit(manager, value="0.5"),
            }
            first = await submit(manager, key="x")  # accepted: holds the point
            results["too_soon"] = await submit(manager, value=60, key="y")
            switched = await submit(manager, "switch.relay", 1, key="s")
            results["conflict"] = await submit(manager, "switch.relay", 0, key="s")
            return results, first, switched, await all_rows(db)

    results, first, switched, rows = go(tmp_path, scenario)
    for code, submission in results.items():
        assert submission.state is S.REJECTED
        assert submission.reason == code
        assert submission.duplicate_of is None
    assert results["too_soon"].retry_after == 60.0
    assert results["conflict"].duplicate_of is None
    by_id = {row.id: row for row in rows}
    for code, submission in results.items():
        assert (by_id[submission.id].state, by_id[submission.id].reason) == ("rejected", code)
    assert by_id[results["too_soon"].id].retry_after == 60.0
    assert by_id[results["conflict"].id].conflicts_with == switched.id
    assert first.state is S.QUEUED
    assert by_id[first.id].setpoint == "50"
    assert (by_id[first.id].integration, by_id[first.id].device_key) == ("shelly", "abc")


def test_unavailable_core_rejects_without_a_row(tmp_path):
    async def scenario(path):
        manager = CommandManager(
            database=None,
            clock=new_clock(),
            settings=settings(),
            targets=TARGETS,
            executor=None,
        )
        return await submit(manager)

    result = go(tmp_path, scenario)
    assert (result.state, result.reason, result.id) == (S.REJECTED, "commands_unavailable", 0)


def test_an_origin_that_is_not_an_origin_is_a_programming_error(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS) as (manager, _, _):
            await manager.submit(entity_id="number.dimmer", setpoint=Decimal(1), origin="user")

    with pytest.raises(TypeError, match="origin"):
        go(tmp_path, scenario)


def test_duplicate_returns_first_command_and_counts(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, device_min_interval_seconds=0) as (manager, db, _):
            first = await submit(manager, key="k")
            again = await submit(manager, key="k")
            return first, again, await all_rows(db)

    first, again, rows = go(tmp_path, scenario)
    assert again.duplicate_of == first.id
    assert again.id == first.id
    assert again.state is S.QUEUED
    assert [row.id for row in rows] == [first.id]
    assert rows[0].duplicates == 1


def test_dedup_boundaries_with_fake_clock(tmp_path):
    free = Targets(number(interval=0.0), switch())

    async def scenario(path):
        async with running(path, free, device_min_interval_seconds=0) as (manager, _, clock):
            first = await submit(manager, key="k")
            await clock.advance(59.9)
            inside = await submit(manager, key="k")
            await clock.advance(0.1)
            outside = await submit(manager, key="k")
            return first, inside, outside

    first, inside, outside = go(tmp_path, scenario)
    assert inside.duplicate_of == first.id
    assert outside.duplicate_of is None
    assert outside.state is S.QUEUED
    assert outside.id != first.id


def test_a_rejected_command_does_not_open_a_window(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, device_min_interval_seconds=0) as (manager, _, _):
            bad = await submit(manager, value=101, key="r")
            retry = await submit(manager, value=50, key="r")
            return bad, retry

    bad, retry = go(tmp_path, scenario)
    assert bad.reason == "out_of_range"
    assert retry.state is S.QUEUED
    assert retry.duplicate_of is None


def test_queued_command_reserves_point_and_device(tmp_path):
    a = number("number.a", "a", interval=0.0)
    b = number("number.b", "b", interval=60.0)
    targets = Targets(a, b)

    async def scenario(path):
        async with running(path, targets, device_min_interval_seconds=0) as (manager, _, _):
            first = await submit(manager, "number.a")
            second = await submit(manager, "number.b", key="2")
            third = await submit(manager, "number.b", key="3")  # b is reserved by `second`
            return first, second, third

    first, second, third = go(tmp_path, scenario)
    assert first.state is S.QUEUED
    assert second.state is S.QUEUED
    assert (third.state, third.reason, third.retry_after) == (S.REJECTED, "too_soon", 60.0)


def test_the_device_interval_reserves_the_device(tmp_path):
    a = number("number.a", "a", interval=0.0)
    b = number("number.b", "b", interval=0.0)
    targets = Targets(a, b)

    async def scenario(path):
        async with running(path, targets, device_min_interval_seconds=2) as (manager, _, _):
            first = await submit(manager, "number.a")
            second = await submit(manager, "number.b")
            return first, second

    first, second = go(tmp_path, scenario)
    assert first.state is S.QUEUED
    assert (second.reason, second.retry_after) == ("too_soon", 2.0)


def test_two_submits_without_await_between_race_free(tmp_path):
    free = Targets(number(interval=0.0))

    async def scenario(path):
        async with running(path, free, device_min_interval_seconds=0) as (manager, db, _):
            one, two = await asyncio.gather(
                submit(manager, key="same"), submit(manager, key="same")
            )
            return one, two, await all_rows(db)

    one, two, rows = go(tmp_path, scenario)
    news = [s for s in (one, two) if s.duplicate_of is None]
    dups = [s for s in (one, two) if s.duplicate_of is not None]
    assert len(news) == 1
    assert len(dups) == 1
    assert dups[0].duplicate_of == news[0].id
    assert len(rows) == 1


def test_empty_key_is_no_key(tmp_path):
    free = Targets(number(interval=0.0))

    async def scenario(path):
        async with running(path, free, device_min_interval_seconds=0) as (manager, db, _):
            one = await submit(manager, key="")
            two = await submit(manager, key="")
            three = await submit(manager)
            return one, two, three, await all_rows(db)

    one, two, three, rows = go(tmp_path, scenario)
    assert {one.duplicate_of, two.duplicate_of, three.duplicate_of} == {None}
    assert len({one.id, two.id, three.id}) == 3
    assert [row.key for row in rows] == [None, None, None]


def test_rejected_and_unknown_ids_are_readable_and_ids_never_repeat(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS) as (manager, _, _):
            rejected = await submit(manager, value=101)
            record = await manager.get(rejected.id)
            waited = await manager.wait(rejected.id, 1.0)
            with pytest.raises(KeyError):
                await manager.get(9999)
            second = await submit(manager, value=102)
            return rejected, record, waited, second

    rejected, record, waited, second = go(tmp_path, scenario)
    assert record.state is S.REJECTED
    assert waited.state is S.REJECTED
    assert (record.entity_id, record.setpoint, record.origin) == (
        "number.dimmer",
        Decimal(101),
        Origin.USER,
    )
    assert second.id == rejected.id + 1


def test_counters_count_states_and_rejections_since_start(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, device_min_interval_seconds=0) as (manager, _, _):
            await submit(manager, value=101)
            await submit(manager, value=102)
            await submit(manager, value="0.5")
            await submit(manager, key="a")
            return manager.status()

    status = go(tmp_path, scenario)
    assert status["available"] is True
    assert status["rejections"] == {"out_of_range": 2, "bad_step": 1}
    assert status["states"]["rejected"] == 3
    assert status["states"]["queued"] == 1
    assert status["oldest_open"] is not None


async def _seed(db, clock, rows):
    """Rows of an earlier process: (key, final steps, age of creation in s, sent age in s)."""

    def work(conn):
        for key, steps, created_age, sent_age in rows:
            at = stamp(-created_age, clock)
            command_id = insert_command(
                conn,
                NewCommand(
                    key=key,
                    entity_id="number.dimmer",
                    integration="shelly",
                    device_key="abc",
                    point="brightness",
                    setpoint="50",
                    origin="user",
                    created_at=at,
                    state=S.QUEUED,
                    at=at,
                ),
            )
            for step in steps:
                set_state(
                    conn,
                    command_id,
                    step,
                    at=at,
                    sent_at=stamp(-sent_age, clock) if step is S.SENT else None,
                )

    await db.call(work)


def test_start_recovers_open_commands(tmp_path):
    async def scenario(path):
        clock = new_clock()
        db = await open_db(path)
        await _seed(
            db,
            clock,
            [("a", (), 30, 0), ("b", (S.SENT,), 30, 30), ("c", (S.SENT, S.CONFIRMED), 30, 30)],
        )
        executor = BlockingExecutor()
        manager = CommandManager(
            database=db, clock=clock, settings=settings(), targets=TARGETS, executor=executor
        )
        counts = await manager.start()
        rows = await all_rows(db)
        await manager.stop()
        await db.close()
        return counts, [(row.key, row.state, row.reason) for row in rows], executor.calls

    counts, rows, calls = go(tmp_path, scenario)
    assert counts == {"failed": 1, "unknown": 1}
    assert rows == [
        ("a", "failed", "restart"),
        ("b", "unknown", "restart"),
        ("c", "confirmed", None),
    ]
    assert calls == []  # nothing is sent after a start


def test_start_rebuilds_dedup_and_spacing_from_log(tmp_path):
    async def scenario(path):
        clock = new_clock()
        db = await open_db(path)
        await _seed(
            db,
            clock,
            [("u", (S.SENT,), 20, 10), ("f", (), 20, 0)],  # u was sent 10 s ago, f never was
        )
        manager = CommandManager(
            database=db, clock=clock, settings=settings(), targets=TARGETS, executor=None
        )
        await manager.start()
        duplicate = await submit(manager, key="u")  # u is unknown now but opened its window
        spacing = await submit(manager, key="other", value=60)  # the point was written 10 s ago
        fresh = await submit(manager, key="f")  # failed (restart) opens no window
        await manager.stop()
        await db.close()
        return duplicate, spacing, fresh

    duplicate, spacing, fresh = go(tmp_path, scenario)
    assert duplicate.duplicate_of is not None
    assert spacing.reason == "too_soon"
    assert spacing.retry_after == pytest.approx(50.0, abs=0.01)
    assert fresh.duplicate_of is None
    assert fresh.reason == "too_soon"  # but it still waits for the point interval


def test_a_log_time_in_the_future_counts_as_just_sent(tmp_path):
    async def scenario(path):
        clock = new_clock()
        db = await open_db(path)
        await _seed(db, clock, [("u", (S.SENT,), 0, -3600)])  # sent "in an hour": clock went back
        manager = CommandManager(
            database=db, clock=clock, settings=settings(), targets=TARGETS, executor=None
        )
        await manager.start()
        result = await submit(manager, key="n")
        await manager.stop()
        await db.close()
        return result

    result = go(tmp_path, scenario)
    assert (result.reason, result.retry_after) == ("too_soon", 60.0)


def test_a_cancelled_submit_does_not_block_the_device(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, _, _):
            task = asyncio.ensure_future(submit(manager, key="K"))
            await asyncio.sleep(0)  # accepted, waiting for the log
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            again = await submit(manager, key="K")  # same key and same point
            other = await submit(manager, "switch.relay", 1, key="S")  # same device
            return again, other

    again, other = go(tmp_path, scenario)
    assert again.state is S.QUEUED and again.duplicate_of is None
    assert other.state is S.QUEUED


@pytest.mark.parametrize(
    "reason", ["unknown_entity", "control_off", "device_not_released", "point_not_writable"]
)
def test_each_block_reason_becomes_the_rejection_reason(tmp_path, reason):
    async def scenario(path):
        targets = Targets(DIMMER, reasons={"number.dimmer": reason})
        async with running(path, targets, executor=BlockingExecutor()) as (manager, db, _):
            sub = await submit(manager)
            return sub, (await all_rows(db))[0], manager.status()["rejections"]

    sub, row, rejections = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.REJECTED, reason)
    assert (row.state, row.reason, row.integration, row.device_key) == ("rejected", reason, "", "")
    assert rejections == {reason: 1}


def test_connect_replaces_the_source_and_executor_once(tmp_path):
    async def scenario(path):
        async with running(path, Targets(read_only=()), executor=None) as (manager, _, _):
            before = await submit(manager)
            executor = BlockingExecutor()
            executor.release()
            manager.connect(Targets(DIMMER), executor)
            after = await submit(manager)
            record = await manager.wait(after.id, 5)
            with pytest.raises(RuntimeError):
                manager.connect(Targets(DIMMER), executor)
            return before, record

    before, record = go(tmp_path, scenario)
    assert before.reason == "unknown_entity"
    assert record.state is S.UNCONFIRMED  # the blocking executor answers Written(None)
    assert record.reason == "no_readback"
