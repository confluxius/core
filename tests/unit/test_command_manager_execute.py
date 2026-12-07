import asyncio
from dataclasses import replace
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
    state_reached,
    switch,
    until,
)

from confluxius.commands import CommandManager
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Failed, Origin, Written
from confluxius.storage.commands import fetch_command

FREE = {"device_min_interval_seconds": 0}


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def submit(manager, entity="number.dimmer", value=50, **extra):
    extra.setdefault("origin", Origin.USER)
    return manager.submit(entity_id=entity, setpoint=Decimal(str(value)), **extra)


def make_failing(db, new_state):
    """Make every write of `new_state` fail like a full disk."""
    return db.call(
        lambda conn: conn.execute(
            "CREATE TRIGGER disk_full BEFORE UPDATE ON commands"
            f" WHEN NEW.state = '{new_state}'"
            " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
        )
    )


class Recording:
    """An executor that reads the log row while it runs."""

    def __init__(self, db, result):
        self.db = db
        self.result = result
        self.seen = []

    async def execute(self, command):
        row = await self.db.call(lambda conn: fetch_command(conn, command.id))
        self.seen.append((row.state, row.sent_at))
        return self.result


def test_executor_sees_sent_state_already_on_disk(tmp_path):
    async def scenario(path):
        async with running(path, Targets(number())) as (manager, db, _):
            executor = Recording(db, Written(Decimal(50)))
            manager._executor = executor
            sub = await submit(manager)
            record = await manager.wait(sub.id, 5)
            return executor.seen, record, (await all_rows(db))[0]

    seen, record, row = go(tmp_path, scenario)
    assert seen[0][0] == "sent"
    assert seen[0][1] is not None
    assert record.state is S.CONFIRMED
    assert row.readback == "50"


def test_sent_cannot_be_persisted_so_executor_is_not_called(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor()
        async with running(path, Targets(number()), executor=executor) as (manager, db, _):
            await make_failing(db, "sent")
            sub = await submit(manager)
            record = await manager.wait(sub.id, 5)
            return executor.calls, record

    calls, record = go(tmp_path, scenario)
    assert calls == []
    assert (record.state, record.reason) == (S.FAILED, "commands_unavailable")


@pytest.mark.parametrize(
    ("result", "state", "reason"),
    [
        (Written(None), S.UNCONFIRMED, "no_readback"),
        (Written(Decimal(50)), S.CONFIRMED, None),
        (Written(Decimal(49)), S.CONFIRMED, None),  # inside the tolerance of 1
        (Failed("offline"), S.FAILED, "offline"),
    ],
)
def test_executor_results_end_the_command(tmp_path, result, state, reason):
    async def scenario(path):
        executor = BlockingExecutor(result)
        executor.release()
        async with running(path, Targets(number(tolerance=1)), executor=executor) as (
            manager,
            _,
            _,
        ):
            sub = await submit(manager)
            return await manager.wait(sub.id, 5)

    record = go(tmp_path, scenario)
    assert (record.state, record.reason) == (state, reason)


def test_written_outside_tolerance_waits_then_confirms_on_observe(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(40)))
        executor.release()
        async with running(path, Targets(number()), executor=executor) as (manager, _, _):
            sub = await submit(manager)
            await state_reached(manager, sub.id, S.PENDING_CONFIRMATION)
            await manager.observe("number.dimmer", Decimal(45))  # still not there
            still = (await manager.get(sub.id)).state
            await manager.observe("number.dimmer", Decimal(50))
            return still, await manager.wait(sub.id, 5)

    still, record = go(tmp_path, scenario)
    assert still is S.PENDING_CONFIRMATION
    assert (record.state, record.readback) == (S.CONFIRMED, Decimal(50))


def test_written_outside_tolerance_expires_to_unconfirmed(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(40)))
        executor.release()
        async with running(path, Targets(number(confirm=30.0)), executor=executor) as (
            manager,
            _,
            clock,
        ):
            sub = await submit(manager)
            await state_reached(manager, sub.id, S.PENDING_CONFIRMATION)
            await clock.advance(29.9)
            early = (await manager.get(sub.id)).state
            await clock.advance(0.2)
            return early, await manager.wait(sub.id, 5)

    early, record = go(tmp_path, scenario)
    assert early is S.PENDING_CONFIRMATION
    assert (record.state, record.reason) == (S.UNCONFIRMED, "timeout")


def test_timeout_is_unconfirmed_not_failed_and_counts_for_spacing(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor()  # never answers
        async with running(
            path, Targets(number(interval=60.0)), executor=executor, execute_timeout_seconds=30
        ) as (manager, _, clock):
            sub = await submit(manager)
            await until(lambda: len(executor.calls) == 1)
            await clock.advance(30)
            record = await manager.wait(sub.id, 5)
            later = await submit(manager, value=60, key="other")
            return record, later

    record, later = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.UNCONFIRMED, "timeout")
    assert later.reason == "too_soon"
    assert later.retry_after == pytest.approx(30.0, abs=0.01)


def test_executor_exception_is_unconfirmed_and_hides_its_text(tmp_path):
    class Raising:
        async def execute(self, command):
            raise RuntimeError("secret password 123")

    async def scenario(path):
        async with running(path, Targets(number()), executor=Raising()) as (manager, db, _):
            sub = await submit(manager)
            return await manager.wait(sub.id, 5), (await all_rows(db))[0]

    record, row = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.UNCONFIRMED, "executor_error")
    assert "secret" not in repr(row)


def test_one_command_per_device_at_a_time_in_arrival_order(tmp_path):
    a = number("number.a", "a", interval=0.0)
    b = number("number.b", "b", interval=0.0)

    async def scenario(path):
        executor = BlockingExecutor(Written(None))
        async with running(path, Targets(a, b, switch()), executor=executor, **FREE) as (
            manager,
            _,
            _,
        ):
            first = await submit(manager, "number.a")
            second = await submit(manager, "number.b")
            third = await submit(manager, "switch.relay", 1)
            await until(lambda: len(executor.calls) == 2)  # first and the other device
            started = [call.id for call in executor.calls]
            waiting = (await manager.get(second.id)).state
            executor.release()
            await manager.wait(second.id, 5)
            return first, second, third, started, waiting, [c.id for c in executor.calls]

    first, second, third, started, waiting, order = go(tmp_path, scenario)
    assert sorted(started) == sorted([first.id, third.id])
    assert waiting is S.QUEUED
    assert order.index(first.id) < order.index(second.id)


def test_device_slot_is_free_during_pending_confirmation(tmp_path):
    a = number("number.a", "a", interval=0.0)
    b = number("number.b", "b", interval=0.0)

    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(99)))
        executor.release()
        async with running(path, Targets(a, b), executor=executor, **FREE) as (manager, _, _):
            first = await submit(manager, "number.a")
            await state_reached(manager, first.id, S.PENDING_CONFIRMATION)
            second = await submit(manager, "number.b")
            await state_reached(manager, second.id, S.PENDING_CONFIRMATION)
            return len(executor.calls), (await manager.get(first.id)).state

    calls, first_state = go(tmp_path, scenario)
    assert calls == 2
    assert first_state is S.PENDING_CONFIRMATION


def test_observe_applies_to_newest_pending_and_supersedes_older(tmp_path):
    free = Targets(number(interval=0.0))

    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(0)))
        executor.release()
        async with running(path, free, executor=executor, **FREE) as (manager, _, _):
            old = await submit(manager, value=50)
            await state_reached(manager, old.id, S.PENDING_CONFIRMATION)
            new = await submit(manager, value=60)
            await state_reached(manager, new.id, S.PENDING_CONFIRMATION)
            await manager.observe("number.dimmer", Decimal(60))
            return await manager.get(old.id), await manager.get(new.id)

    old, new = go(tmp_path, scenario)
    assert (old.state, old.reason) == (S.UNCONFIRMED, "superseded")
    assert new.state is S.CONFIRMED


def test_spacing_rechecked_before_send_fails_with_too_soon(tmp_path):
    a = number("number.a", "a", interval=0.0)
    b = number("number.b", "b", interval=60.0)

    async def scenario(path):
        executor = BlockingExecutor(Written(None))
        async with running(path, Targets(a, b), executor=executor, **FREE) as (manager, _, clock):
            first = await submit(manager, "number.a")
            await until(lambda: len(executor.calls) == 1)
            second = await submit(manager, "number.b")
            manager._spacing.mark_sent(b, clock.monotonic())  # something else wrote that point
            executor.release()
            return await manager.wait(second.id, 5), executor.calls, first

    record, calls, first = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, "too_soon")
    assert [call.id for call in calls] == [first.id]


def test_queue_full(tmp_path):
    free = Targets(number(interval=0.0))

    async def scenario(path):
        executor = BlockingExecutor()
        async with running(path, free, executor=executor, queue_limit=1, **FREE) as (manager, _, _):
            await submit(manager, key="1")
            await until(lambda: len(executor.calls) == 1)  # executing: not in the queue
            second = await submit(manager, key="2")
            third = await submit(manager, key="3")
            return second, third

    second, third = go(tmp_path, scenario)
    assert second.state is S.QUEUED
    assert (third.state, third.reason) == (S.REJECTED, "queue_full")


def test_target_is_captured_at_submission(tmp_path):
    a = number("number.a", "a", interval=0.0)
    b = number("number.b", "b", interval=0.0)

    async def scenario(path):
        targets = Targets(a, b)
        executor = BlockingExecutor(Written(Decimal(50)))
        async with running(path, targets, executor=executor, **FREE) as (manager, _, _):
            await submit(manager, "number.a")
            await until(lambda: len(executor.calls) == 1)
            second = await submit(manager, "number.b")
            del targets.by_id["number.b"]  # the entity vanishes while the command waits
            executor.release()
            record = await manager.wait(second.id, 5)
            return record, executor.calls

    record, calls = go(tmp_path, scenario)
    assert record.state is S.CONFIRMED
    assert calls[1].target is b


def test_too_soon_can_be_retried_with_the_same_key_after_the_wait(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(50)))
        executor.release()
        async with running(path, Targets(number()), executor=executor, dedup_seconds=600) as (
            manager,
            _,
            clock,
        ):
            first = await submit(manager)
            await manager.wait(first.id, 5)
            early = await submit(manager, value=10, key="r")
            await clock.advance(61)
            retry = await submit(manager, value=10, key="r")
            return early, retry

    early, retry = go(tmp_path, scenario)
    assert early.reason == "too_soon"
    assert retry.state is S.QUEUED
    assert retry.duplicate_of is None


def test_no_executor_fails_with_no_executor(tmp_path):
    async def scenario(path):
        async with running(path, Targets(number()), executor=None) as (manager, _, _):
            sub = await submit(manager)
            return await manager.wait(sub.id, 5)

    record = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, "no_executor")


def test_wait_times_out_on_the_manager_clock(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor()
        async with running(path, Targets(number()), executor=executor) as (manager, _, clock):
            sub = await submit(manager)
            await until(lambda: len(executor.calls) == 1)
            waiting = asyncio.ensure_future(manager.wait(sub.id, 5))
            await asyncio.sleep(0.05)
            await clock.advance(5)
            with pytest.raises(TimeoutError):
                await waiting

    go(tmp_path, scenario)


def test_stop_leaves_states_for_recovery_and_nothing_is_sent_again(tmp_path):
    a = number("number.a", "a", interval=0.0)
    b = number("number.b", "b", interval=0.0)

    async def scenario(path):
        clock = new_clock()
        db = await open_db(path)
        targets = Targets(a, b)
        executor = BlockingExecutor()
        first = CommandManager(
            database=db, clock=clock, settings=settings(**FREE), targets=targets, executor=executor
        )
        await first.start()
        await submit(first, "number.a")
        await until(lambda: len(executor.calls) == 1)
        await submit(first, "number.b")
        await first.stop()
        before = [row.state for row in await all_rows(db)]
        executor2 = BlockingExecutor()
        second = CommandManager(
            database=db, clock=clock, settings=settings(**FREE), targets=targets, executor=executor2
        )
        counts = await second.start()
        after = [(row.state, row.reason) for row in await all_rows(db)]
        await asyncio.sleep(0.05)
        await second.stop()
        await db.close()
        return before, counts, after, executor2.calls

    before, counts, after, calls = go(tmp_path, scenario)
    assert before == ["sent", "queued"]
    assert counts == {"failed": 1, "unknown": 1}
    assert after == [("unknown", "restart"), ("failed", "restart")]
    assert calls == []


def test_a_result_that_cannot_be_logged_leaves_the_row_sent_for_recovery(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(50)))
        executor.release()
        async with running(path, Targets(number()), executor=executor) as (manager, db, _):
            await make_failing(db, "confirmed")
            await submit(manager)
            await until(lambda: manager.status()["oldest_open"] is None)
            return (await all_rows(db))[0].state

    assert go(tmp_path, scenario) == "sent"


def of_output(entity_id, point, output="cover_0", *, device="abc", interval=0.0):
    """A value of an output; `cover_0` has a position and a button to drive up."""
    base = number(entity_id, point, device=device, interval=interval)
    return replace(
        base,
        write_point=replace(base.write_point, output=output),
        output_points=("position", "up") if output == "cover_0" else (point,),
    )


POSITION = of_output("number.position", "position")
UP = of_output("number.up", "up")


class Elsewhere:
    """An executor after which the device does not read the setpoint yet: every command
    waits for its confirmation. It notes what the log said about `watch` at each call."""

    def __init__(self, db=None):
        self.db = db
        self.watch = None
        self.seen = []

    async def execute(self, command):
        if self.watch is not None:
            row = await self.db.call(lambda conn: fetch_command(conn, self.watch))
            self.seen.append((row.state, row.reason))
        return Written(Decimal(0))


async def pending(manager, entity, value=50):
    sub = await submit(manager, entity, value)
    await state_reached(manager, sub.id, S.PENDING_CONFIRMATION)
    return sub


def test_a_new_command_supersedes_pending_ones_of_the_same_output(tmp_path):
    async def scenario(path):
        async with running(path, Targets(POSITION, UP), **FREE) as (manager, db, _):
            executor = manager._executor = Elsewhere(db)
            old = await pending(manager, "number.position")
            executor.watch = old.id
            new = await pending(manager, "number.up", 60)
            return executor.seen, await manager.get(old.id), await manager.get(new.id)

    seen, old, new = go(tmp_path, scenario)
    assert seen == [("unconfirmed", "superseded")]  # ended before the new one was written
    assert (old.state, old.reason) == (S.UNCONFIRMED, "superseded")
    assert new.state is S.PENDING_CONFIRMATION


def test_pending_commands_of_other_outputs_stay(tmp_path):
    lamp = of_output("number.lamp", "lamp", "lamp")
    far = of_output("number.far", "position", device="far")

    async def scenario(path):
        targets = Targets(POSITION, lamp, far)
        async with running(path, targets, executor=Elsewhere(), **FREE) as (manager, _, _):
            first = await pending(manager, "number.lamp")
            second = await pending(manager, "number.far")  # same output key, other device
            await pending(manager, "number.position")
            return await manager.get(first.id), await manager.get(second.id)

    first, second = go(tmp_path, scenario)
    assert first.state is S.PENDING_CONFIRMATION
    assert second.state is S.PENDING_CONFIRMATION


def test_passing_the_target_does_not_confirm_a_superseded_position(tmp_path):
    async def scenario(path):
        targets = Targets(POSITION, UP)
        async with running(path, targets, executor=Elsewhere(), **FREE) as (manager, _, _):
            old = await pending(manager, "number.position", 50)
            await pending(manager, "number.up", 60)
            await manager.observe("number.position", Decimal(50))  # on the way up
            return await manager.get(old.id)

    old = go(tmp_path, scenario)
    assert (old.state, old.reason) == (S.UNCONFIRMED, "superseded")


def test_nothing_confirms_a_superseded_command_while_the_ends_are_logged(tmp_path):
    # two commands of one output can only wait together if the output was grouped anew
    # between them; here the test regroups them by hand
    targets = Targets(of_output("number.a", "a", "first"), of_output("number.b", "b", "second"), UP)

    async def scenario(path):
        async with running(path, targets, executor=Elsewhere(), **FREE) as (manager, _, _):
            one = await pending(manager, "number.a")
            two = await pending(manager, "number.b")
            for items in manager._pending.values():
                for item in items:
                    view = item.entry.view
                    moved = replace(view.target.write_point, output="cover_0")
                    item.entry.view = replace(view, target=replace(view.target, write_point=moved))
            persist = manager._persist

            async def reading_meanwhile(command_id, state, **extra):
                if command_id == one.id and state is S.UNCONFIRMED:
                    await manager.observe("number.b", Decimal(50))
                return await persist(command_id, state, **extra)

            manager._persist = reading_meanwhile
            await pending(manager, "number.up", 60)
            return await manager.get(one.id), await manager.get(two.id)

    one, two = go(tmp_path, scenario)
    assert (one.state, one.reason) == (S.UNCONFIRMED, "superseded")
    assert (two.state, two.reason) == (S.UNCONFIRMED, "superseded")


def test_the_interval_counts_from_the_write_after_slow_superseding(tmp_path):
    position = of_output("number.position", "position", interval=5.0)
    up = of_output("number.up", "up", interval=5.0)

    async def scenario(path):
        targets = Targets(position, up)
        async with running(path, targets, executor=Elsewhere(), **FREE) as (manager, _, clock):
            old = await pending(manager, "number.position")
            await clock.advance(5)
            persist = manager._persist

            async def slow(command_id, state, **extra):
                if command_id == old.id and state is S.UNCONFIRMED:
                    await clock.advance(3)  # logging the superseded end takes a while
                return await persist(command_id, state, **extra)

            manager._persist = slow
            await pending(manager, "number.up", 60)  # written only now
            return await submit(manager, "number.position", 70)

    result = go(tmp_path, scenario)
    assert result.reason == "too_soon"
    assert result.retry_after == pytest.approx(5.0, abs=0.01)


def test_a_command_that_is_not_sent_supersedes_nothing(tmp_path):
    async def scenario(path):
        targets = Targets(POSITION, UP)
        async with running(path, targets, executor=Elsewhere(), **FREE) as (manager, db, _):
            old = await pending(manager, "number.position")
            await make_failing(db, "sent")
            new = await submit(manager, "number.up", 60)
            await manager.wait(new.id, 5)
            return await manager.get(old.id)

    assert go(tmp_path, scenario).state is S.PENDING_CONFIRMATION


def test_the_interval_of_an_output_holds_after_a_restart(tmp_path):
    targets = Targets(POSITION, of_output("number.up", "up", interval=5.0))

    async def scenario(path):
        clock = new_clock()
        db = await open_db(path)
        executor = BlockingExecutor(Written(Decimal(50)))
        executor.release()
        first = CommandManager(
            database=db, clock=clock, settings=settings(**FREE), targets=targets, executor=executor
        )
        await first.start()
        sent = await submit(first, "number.position")
        await first.wait(sent.id, 5)
        await first.stop()
        await clock.advance(1)
        second = CommandManager(
            database=db, clock=clock, settings=settings(**FREE), targets=targets, executor=executor
        )
        await second.start()
        result = await submit(second, "number.up")
        await second.stop()
        await db.close()
        return result

    result = go(tmp_path, scenario)
    assert result.reason == "too_soon"
    assert result.retry_after == pytest.approx(4.0, abs=0.01)
