"""The stop command: it goes first, is never refused for spacing or a full queue, and no
earlier movement command of its output is written after it."""

import asyncio
import threading
from dataclasses import replace
from decimal import Decimal

import pytest
from command_fixtures import (
    Targets,
    all_rows,
    button,
    new_clock,
    number,
    running,
    state_reached,
    until,
)

from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin, Written
from confluxius.plugin_api import OutputAction

SHUTTER = ("position", "up")  # the values of the output, without its stop
STOPS = frozenset({"stop", "stop2"})


def of_shutter(target, interval):
    return replace(
        target,
        write_point=replace(target.write_point, min_interval_seconds=interval),
        output_points=SHUTTER,
        stop_points=STOPS,
    )


def stop_target(entity="button.stop", point="stop", output="cover_0", interval=10.0):
    base = button(entity, point, device="abc", output=output, action=OutputAction.STOP)
    # its own interval would refuse it, were it asked for one
    return replace(
        of_shutter(base, interval),
        output_points=SHUTTER if output == "cover_0" else ("other",),
    )


def position_target(interval=0.0):
    base = number("number.position", "position", interval=interval)
    return of_shutter(
        replace(base, write_point=replace(base.write_point, output="cover_0")), interval
    )


def up_target(interval=0.0):
    base = button("button.up", "up", device="abc", output="cover_0", action=OutputAction.UP)
    return of_shutter(base, interval)


def lamp_target(interval=0.0):
    """A value of another output of the same device."""
    base = number("number.lamp", "lamp", interval=interval)
    return replace(
        base,
        write_point=replace(base.write_point, output="lamp"),
        output_points=("lamp",),
        stop_points=STOPS,
    )


def shutter(*, interval=0.0):
    return Targets(
        position_target(interval), up_target(interval), lamp_target(interval), stop_target()
    )


FREE = {"device_min_interval_seconds": 0}


class Calls:
    """Records every call. A call to an entity in `hold` waits for `release()`. A number
    is read back as 0, so a position of 50 waits for its confirmation."""

    def __init__(self, *hold):
        self.hold = set(hold)
        self.calls = []
        self.done = []
        self.gate = asyncio.Event()

    @property
    def names(self):
        return [command.entity_id for command in self.calls]

    def release(self):
        self.gate.set()

    async def execute(self, command):
        self.calls.append(command)
        if command.entity_id in self.hold:
            await self.gate.wait()
        self.done.append(command.id)
        return Written(Decimal(0))


class Hold:
    """Holds one answer back: the work is done, whoever waits for it gets it at `release`."""

    def __init__(self):
        self.reached = asyncio.Event()
        self.gate = asyncio.Event()

    async def here(self):
        self.reached.set()
        await self.gate.wait()

    async def wait_reached(self):
        await asyncio.wait_for(self.reached.wait(), 5)

    def release(self):
        self.gate.set()


def hold_next_db_call(db):
    """The answer of the next database call comes late (the work keeps its order)."""
    hold, original = Hold(), db.call

    async def call(work):
        db.call = original
        result = await original(work)
        await hold.here()
        return result

    db.call = call
    return hold


def hold_persist(manager, command_id, state):
    """Storing `state` of this command comes back late."""
    hold, original = Hold(), manager._persist

    async def persist(an_id, a_state, **extra):
        result = await original(an_id, a_state, **extra)
        if an_id == command_id and a_state is state:
            await hold.here()
        return result

    manager._persist = persist
    return hold


def go(tmp_path, scenario):
    return asyncio.run(asyncio.wait_for(scenario(tmp_path), 30))


def submit(manager, entity, value=None, **extra):
    if value is None:
        value = 1 if entity.startswith("button.") else 50
    extra.setdefault("origin", Origin.USER)
    return manager.submit(entity_id=entity, setpoint=Decimal(value), **extra)


def stop(manager, **extra):
    return submit(manager, "button.stop", **extra)


async def ended(manager, sub):
    record = await manager.wait(sub.id, 5)
    return record.state, record.reason


async def idle(manager):
    await until(lambda: all(task.done() for task in manager._workers.values()))


async def sent_of(manager, executor, count):
    await until(lambda: len(executor.calls) >= count)
    await idle(manager)


def test_a_stop_ignores_point_and_device_spacing(tmp_path):
    async def scenario(path):
        executor = Calls()
        targets = shutter(interval=10.0)
        async with running(path, targets, executor=executor, device_min_interval_seconds=2.0) as (
            manager,
            _,
            _,
        ):
            await submit(manager, "button.up")
            await sent_of(manager, executor, 1)
            sub = await stop(manager)  # at the same moment
            await sent_of(manager, executor, 2)
            return sub, executor.names, await manager.get(sub.id)

    sub, names, record = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.QUEUED, None)
    assert names == ["button.up", "button.stop"]
    assert record.reason != "too_soon"


def test_a_stop_is_taken_although_the_queue_is_full(tmp_path):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, queue_limit=1, **FREE) as (
            manager,
            _,
            _,
        ):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            await submit(manager, "button.up")  # fills the queue
            full = await submit(manager, "number.position")
            sub = await stop(manager)
            executor.release()
            await sent_of(manager, executor, 2)
            return full, sub, executor.names

    full, sub, names = go(tmp_path, scenario)
    assert full.reason == "queue_full"
    assert sub.state is S.QUEUED
    assert names == ["number.lamp", "button.stop"]


def test_a_stop_overtakes_waiting_commands_of_other_outputs(tmp_path):
    async def scenario(path):
        executor = Calls("button.up")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            await submit(manager, "button.up")
            await until(lambda: executor.calls)
            lamp = await submit(manager, "number.lamp")
            await stop(manager)
            executor.release()
            await sent_of(manager, executor, 3)
            return executor.names, await manager.get(lamp.id)

    names, lamp = go(tmp_path, scenario)
    assert names == ["button.up", "button.stop", "number.lamp"]
    assert lamp.reason != "stopped"


def test_waiting_commands_of_the_same_output_end_stopped_and_are_never_sent(tmp_path):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            first = await submit(manager, "button.up")
            second = await submit(manager, "number.position")
            await stop(manager)
            # they are finished when the stop is answered, while the device is still busy
            early = [(r.state, r.reason, r.sent_at) for r in await all_rows(db)]
            reserved = set(manager._spacing._reserved)
            executor.release()
            await sent_of(manager, executor, 2)
            return early, reserved, executor.names, first, second

    early, reserved, names, first, second = go(tmp_path, scenario)
    assert early[first.id - 1] == ("failed", "stopped", None)
    assert early[second.id - 1] == ("failed", "stopped", None)
    assert not reserved & {first.id, second.id}
    assert names == ["number.lamp", "button.stop"]


def test_a_command_still_being_logged_when_the_stop_comes_does_not_run_after_it(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            hold = hold_next_db_call(db)
            up = asyncio.create_task(submit(manager, "button.up"))
            await hold.wait_reached()
            await stop(manager)
            await sent_of(manager, executor, 1)
            hold.release()
            sub = await up
            state = await ended(manager, sub)
            await idle(manager)
            return sub, state, executor.names

    sub, state, names = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.FAILED, "stopped")
    assert state == (S.FAILED, "stopped")
    assert names == ["button.stop"]


def test_a_stop_arriving_while_sent_is_being_stored_prevents_the_write(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            hold = hold_persist(manager, 1, S.SENT)
            up = await submit(manager, "button.up")
            await hold.wait_reached()
            await stop(manager)
            hold.release()
            state = await ended(manager, up)
            await sent_of(manager, executor, 1)
            return state, executor.names, dict(manager._spacing._sent)

    state, names, sent = go(tmp_path, scenario)
    assert state == (S.FAILED, "stopped")
    assert names == ["button.stop"]
    assert "up" not in sent[("shelly", "abc")]  # no interval was taken


def test_a_stop_still_being_logged_prevents_the_write_too(tmp_path):
    # the log answers in order: `sent` of the movement is stored before the stop is, so
    # the stop has arrived but is not in the queue yet
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            sent = hold_persist(manager, 1, S.SENT)
            up = await submit(manager, "button.up")
            await sent.wait_reached()
            logging = hold_next_db_call(db)
            stopping = asyncio.create_task(stop(manager))
            await logging.wait_reached()
            sent.release()
            state = await ended(manager, up)
            logging.release()
            await stopping
            await sent_of(manager, executor, 1)
            return state, executor.names

    state, names = go(tmp_path, scenario)
    assert state == (S.FAILED, "stopped")
    assert names == ["button.stop"]


@pytest.mark.parametrize("arrives", ["stop", "switched_off"])
def test_what_arrives_while_older_ends_are_logged_prevents_the_write(tmp_path, arrives):
    async def scenario(path):
        executor = Calls()
        targets = shutter()
        async with running(path, targets, executor=executor, **FREE) as (manager, _, _):
            old = await submit(manager, "number.position")
            await state_reached(manager, old.id, S.PENDING_CONFIRMATION)
            hold = hold_persist(manager, old.id, S.UNCONFIRMED)
            up = await submit(manager, "button.up")
            await hold.wait_reached()
            stopping = None
            if arrives == "stop":
                stopping = asyncio.create_task(stop(manager))
                await until(lambda: manager._queues[("shelly", "abc")])
            else:
                targets.blocked["button.up"] = "control_off"
            hold.release()
            state = await ended(manager, up)
            if stopping is not None:
                await stopping
            await sent_of(manager, executor, 2 if stopping else 1)
            return state, await ended(manager, old), executor.names

    state, old, names = go(tmp_path, scenario)
    wanted = "stopped" if arrives == "stop" else "control_off"
    assert state == (S.FAILED, wanted)
    assert old == (S.UNCONFIRMED, "superseded")
    assert "button.up" not in names


def test_switching_off_while_sent_is_being_stored_takes_no_spacing(tmp_path):
    async def scenario(path):
        executor = Calls()
        targets = shutter(interval=10.0)
        async with running(path, targets, executor=executor, device_min_interval_seconds=2.0) as (
            manager,
            _,
            _,
        ):
            hold = hold_persist(manager, 1, S.SENT)
            up = await submit(manager, "button.up")
            await hold.wait_reached()
            targets.blocked["button.up"] = "control_off"
            hold.release()
            state = await ended(manager, up)
            targets.blocked.clear()
            again = await submit(manager, "button.up")
            await sent_of(manager, executor, 1)
            return state, again, [command.id for command in executor.calls]

    state, again, calls = go(tmp_path, scenario)
    assert state == (S.FAILED, "control_off")
    assert (again.state, again.reason) == (S.QUEUED, None)
    assert calls == [again.id]


def test_a_double_tapped_stop_writes_once(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            first, second = await asyncio.gather(stop(manager), stop(manager))
            await sent_of(manager, executor, 1)
            return first, second, executor.names, await all_rows(db)

    first, second, names, rows = go(tmp_path, scenario)
    assert second.duplicate_of == first.id
    assert second.id == first.id
    assert names == ["button.stop"]
    assert [row.duplicates for row in rows] == [1]


def test_a_repeated_stop_also_ends_what_was_accepted_since_the_first(tmp_path):
    # the user's last word is "stop": a movement accepted between the two must not run
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            first = await stop(manager)
            up = await submit(manager, "button.up")
            second = await stop(manager)
            state = await ended(manager, up)
            executor.release()
            await sent_of(manager, executor, 2)
            return first, second, state, executor.names

    first, second, state, names = go(tmp_path, scenario)
    assert second.duplicate_of == first.id
    assert state == (S.FAILED, "stopped")
    assert names == ["number.lamp", "button.stop"]


def test_a_repeated_stop_also_ends_what_is_still_being_logged(tmp_path):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            await stop(manager)
            hold = hold_next_db_call(db)
            up = asyncio.create_task(submit(manager, "button.up"))
            await hold.wait_reached()
            await stop(manager)
            hold.release()
            sub = await up
            executor.release()
            await sent_of(manager, executor, 2)
            return sub, executor.names

    sub, names = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.FAILED, "stopped")
    assert names == ["number.lamp", "button.stop"]


def test_a_command_given_after_the_stop_runs_after_it(tmp_path):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            await stop(manager)
            await submit(manager, "button.up")
            executor.release()
            await sent_of(manager, executor, 3)
            return executor.names

    assert go(tmp_path, scenario) == ["number.lamp", "button.stop", "button.up"]


def test_a_second_stop_after_the_first_was_sent_is_a_new_command(tmp_path):
    async def scenario(path):
        executor = Calls("button.stop")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            first = await stop(manager)
            await until(lambda: executor.calls)  # the first one is being written
            second = await stop(manager)
            executor.release()
            await sent_of(manager, executor, 2)
            return first, second, executor.names

    first, second, names = go(tmp_path, scenario)
    assert (second.state, second.duplicate_of) == (S.QUEUED, None)
    assert second.id != first.id
    assert names == ["button.stop", "button.stop"]


def test_stops_of_two_outputs_are_both_written(tmp_path):
    async def scenario(path):
        executor = Calls("number.position")
        other = stop_target("button.stop2", "stop2", output="cover_1")
        targets = Targets(position_target(), stop_target(), other)
        async with running(path, targets, executor=executor, **FREE) as (manager, _, _):
            await submit(manager, "number.position")
            await until(lambda: executor.calls)
            one = await stop(manager)
            two = await submit(manager, "button.stop2")
            executor.release()
            await sent_of(manager, executor, 3)
            return one, two, executor.names

    one, two, names = go(tmp_path, scenario)
    assert two.duplicate_of is None
    assert two.id != one.id
    assert names[1:] == ["button.stop", "button.stop2"]  # in the order they were given


def test_a_stop_that_cannot_be_logged_leaves_no_mark_and_waiting_commands_stay(tmp_path):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            up = await submit(manager, "button.up")
            await db.call(
                lambda conn: conn.execute(
                    "CREATE TRIGGER disk_full BEFORE INSERT ON commands"
                    " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
                )
            )
            lost = await stop(manager)
            await db.call(lambda conn: conn.execute("DROP TRIGGER disk_full"))
            kept = await manager.get(up.id)
            again = await stop(manager)
            executor.release()
            await sent_of(manager, executor, 2)
            return lost, kept, again, executor.names

    lost, kept, again, names = go(tmp_path, scenario)
    assert lost.reason == "commands_unavailable"
    assert kept.state is S.QUEUED
    assert (again.state, again.duplicate_of) == (S.QUEUED, None)
    assert names == ["number.lamp", "button.stop"]


def block_database_thread(db):
    """The database thread answers nothing until the returned event is set."""
    release = threading.Event()
    blocker = asyncio.ensure_future(db.call(lambda conn: release.wait(20)))
    return release, blocker


def next_db_call_entered(db):
    """Set once the next database call has put its work into the thread's queue."""
    entered, original = asyncio.Event(), db.call

    async def call(work):
        db.call = original
        entered.set()  # `original` queues the work before it first yields
        return await original(work)

    db.call = call
    return entered


def second_stop_waits(manager):
    """Whether a repeated stop has raised the mark and now waits for the first one."""
    return manager._stop_high.get((("shelly", "abc"), "cover_0")) == 2


@pytest.mark.parametrize("insert", ["already_ran", "not_yet_run"])
def test_a_stop_whose_caller_goes_away_is_written_all_the_same(tmp_path, insert):
    # the second tap is answered as a duplicate of the first, so the first must be written
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            if insert == "already_ran":
                hold = hold_next_db_call(db)  # the row is written, the answer comes late
                first = asyncio.create_task(stop(manager))
                await hold.wait_reached()
                release = hold.release
            else:
                gate, _blocker = block_database_thread(db)
                queued = next_db_call_entered(db)
                first = asyncio.create_task(stop(manager))
                await queued.wait()  # the insert waits behind the blocker
                release = gate.set
            second = asyncio.create_task(stop(manager))
            await until(lambda: second_stop_waits(manager))
            first.cancel()
            gone = await asyncio.gather(first, return_exceptions=True)
            if insert == "already_ran":
                await db.call(lambda conn: None)  # time for an answer that does not wait
            answered_early = second.done()
            release()
            answer = await second
            await sent_of(manager, executor, 1)
            rows = await all_rows(db)
            marks = dict(manager._stop_waiting)
            return gone[0], answered_early, answer, executor.calls, rows, marks

    gone, answered_early, answer, calls, rows, marks = go(tmp_path, scenario)
    assert isinstance(gone, asyncio.CancelledError)  # the caller's cancel still reaches it
    assert (answer.id, answer.duplicate_of, answer.reason) == (1, 1, None)
    assert not answered_early  # no duplicate answer before the first stop is safe
    assert [command.id for command in calls] == [1]
    assert [(row.id, row.duplicates) for row in rows] == [(1, 1)]
    assert marks == {}


def test_a_stop_that_cannot_be_logged_answers_both_taps_and_frees_everything(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            await db.call(
                lambda conn: conn.execute(
                    "CREATE TRIGGER disk_full BEFORE INSERT ON commands"
                    " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
                )
            )
            both = await asyncio.gather(stop(manager), stop(manager))
            left = (
                dict(manager._stop_waiting),
                manager._accepting[("shelly", "abc")],
                dict(manager._spacing._reserved),
            )
            await db.call(lambda conn: conn.execute("DROP TRIGGER disk_full"))
            again = await stop(manager)
            await sent_of(manager, executor, 1)
            return both, left, again, executor.names

    both, left, again, names = go(tmp_path, scenario)
    assert [sub.reason for sub in both] == ["commands_unavailable"] * 2
    assert left == ({}, 0, {})
    assert (again.state, again.duplicate_of) == (S.QUEUED, None)
    assert names == ["button.stop"]


@pytest.mark.parametrize("database", ["answers_late", "does_not_answer"])
def test_shutting_down_while_a_stop_is_logged_answers_its_callers(tmp_path, database):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            gate, blocker = block_database_thread(db)
            first = asyncio.create_task(stop(manager))
            second = asyncio.create_task(stop(manager))
            await until(lambda: second_stop_waits(manager))
            if database == "answers_late":
                # real time on purpose: the answer comes within the grace `stop` gives the log
                asyncio.get_running_loop().call_later(0.1, gate.set)
            await asyncio.wait_for(manager.stop(), 5)  # must not hang on the log
            done, _ = await asyncio.wait({first, second}, timeout=3)
            blocked = not gate.is_set()
            gate.set()
            await blocker
            answers = [first.result(), second.result()] if len(done) == 2 else None
            await asyncio.gather(first, second, return_exceptions=True)
            return answers, blocked, executor.calls

    answers, blocked, calls = go(tmp_path, scenario)
    assert answers is not None
    assert blocked == (database == "does_not_answer")  # then answered without the log
    assert [(a.state, a.reason) for a in answers] == [(S.REJECTED, "commands_unavailable")] * 2
    assert calls == []


def test_a_database_closed_under_a_stop_answers_both_callers(tmp_path):
    # what the database does with work it can no longer take, or that waits as it closes
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            hold, original = Hold(), db.call

            async def closed(work):
                db.call = original
                await hold.here()
                raise RuntimeError("database is closed")

            db.call = closed
            first = asyncio.create_task(stop(manager))
            await hold.wait_reached()
            second = asyncio.create_task(stop(manager))
            await until(lambda: second_stop_waits(manager))
            hold.release()
            answers = await asyncio.gather(first, second, return_exceptions=True)
            left = (dict(manager._stop_waiting), manager._accepting[("shelly", "abc")])
            return answers, left, executor.calls

    answers, left, calls = go(tmp_path, scenario)
    assert [getattr(a, "reason", repr(a)) for a in answers] == ["commands_unavailable"] * 2
    assert left == ({}, 0)
    assert calls == []


@pytest.mark.parametrize("caller", ["the_stop", "the_overtaken_command"])
def test_shutting_down_while_stopped_ends_are_logged_cancels_no_caller(tmp_path, caller):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            if caller == "the_stop":
                await submit(manager, "button.up")  # id 2, taken by the stop
                hold = hold_persist(manager, 2, S.FAILED)
                waiting = asyncio.create_task(stop(manager))
            else:
                logging = hold_next_db_call(db)
                waiting = asyncio.create_task(submit(manager, "button.up"))  # id 2
                await logging.wait_reached()
                hold = hold_persist(manager, 2, S.FAILED)
                halt = asyncio.create_task(stop(manager))
                await until(lambda: manager._stop_high)
                logging.release()
            await hold.wait_reached()
            await asyncio.wait_for(manager.stop(), 5)
            if caller != "the_stop":
                await halt
            return (await asyncio.gather(waiting, return_exceptions=True))[0]

    answer = go(tmp_path, scenario)
    assert not isinstance(answer, BaseException), repr(answer)
    assert answer.id > 0


def test_cancelling_the_stop_does_not_lose_the_ends_of_what_it_took(tmp_path):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            first = await submit(manager, "button.up")
            second = await submit(manager, "number.position")
            # holds the storing of the first end, so the second one has not begun
            original, hold = manager._persist, Hold()

            async def slow(command_id, state, **extra):
                if command_id == first.id:
                    await hold.here()
                return await original(command_id, state, **extra)

            manager._persist = slow
            stopping = asyncio.create_task(stop(manager))
            await hold.wait_reached()
            stopping.cancel()
            await asyncio.gather(stopping, return_exceptions=True)
            hold.release()
            states = [await ended(manager, first), await ended(manager, second)]
            executor.release()
            await sent_of(manager, executor, 2)
            rows = await all_rows(db)
            return states, [(r.state, r.reason) for r in rows[1:3]], executor.names

    states, rows, names = go(tmp_path, scenario)
    assert states == [(S.FAILED, "stopped")] * 2
    assert rows == [("failed", "stopped")] * 2
    assert names == ["number.lamp", "button.stop"]  # the stop itself was already queued


def test_a_pending_position_ends_stopped(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            position = await submit(manager, "number.position")
            await state_reached(manager, position.id, S.PENDING_CONFIRMATION)
            await stop(manager)
            return await ended(manager, position)

    assert go(tmp_path, scenario) == (S.UNCONFIRMED, "stopped")


def test_a_stop_does_not_make_a_queued_command_of_another_output_too_soon(tmp_path):
    async def scenario(path):
        executor = Calls("button.up")
        async with running(path, shutter(), executor=executor, device_min_interval_seconds=2.0) as (
            manager,
            _,
            clock,
        ):
            await submit(manager, "button.up")
            await until(lambda: executor.calls)
            await clock.advance(2)
            lamp = await submit(manager, "number.lamp")
            await stop(manager)
            executor.release()
            await sent_of(manager, executor, 3)
            return lamp, await manager.get(lamp.id), executor.names

    lamp, record, names = go(tmp_path, scenario)
    assert lamp.state is S.QUEUED
    assert record.reason != "too_soon"
    assert names == ["button.up", "button.stop", "number.lamp"]


@pytest.mark.parametrize("where", ["layers", "send_block"])
def test_a_stop_of_a_revoked_output_is_rejected(tmp_path, where):
    async def scenario(path):
        executor = Calls("number.lamp")
        targets = shutter()
        async with running(path, targets, executor=executor, **FREE) as (manager, _, _):
            await submit(manager, "number.lamp")
            await until(lambda: executor.calls)
            up = await submit(manager, "button.up")
            if where == "layers":
                targets.reasons["button.stop"] = "output_not_released"
            else:
                targets.blocked["button.stop"] = "output_not_released"
            sub = await stop(manager)
            waiting = await manager.get(up.id)
            executor.release()
            await sent_of(manager, executor, 2)
            return sub, waiting, executor.names

    sub, waiting, names = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.REJECTED, "output_not_released")
    assert waiting.state is S.QUEUED  # a refused stop takes nothing out of the queue
    assert names == ["number.lamp", "button.up"]


def test_a_running_write_is_not_cancelled(tmp_path):
    async def scenario(path):
        executor = Calls("button.up")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            up = await submit(manager, "button.up")
            await until(lambda: executor.calls)
            sub = await stop(manager)
            during = (await manager.get(up.id)).state, list(executor.done)
            executor.release()
            await sent_of(manager, executor, 2)
            return up, sub, during, executor.done, await manager.get(up.id)

    up, sub, during, done, record = go(tmp_path, scenario)
    assert during == (S.SENT, [])
    assert done == [up.id, sub.id]
    assert record.state is not S.FAILED  # it ran to its own result


# --- the same command identifier for another value -------------------------------------


def test_a_stop_with_the_key_of_another_value_is_written(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            up = await submit(manager, "button.up", key="k")
            await sent_of(manager, executor, 1)
            halt = await stop(manager, key="k")
            await idle(manager)
            retried = await submit(manager, "button.up", key="k")
            await idle(manager)
            return up, halt, retried, executor.names

    up, halt, retried, names = go(tmp_path, scenario)
    assert (halt.state, halt.duplicate_of) == (S.QUEUED, None)
    assert names == ["button.up", "button.stop"]
    assert retried.duplicate_of == up.id  # the stop took nothing from the identifier


def test_a_stop_retried_at_once_with_its_key_is_a_duplicate(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            both = await asyncio.gather(stop(manager, key="s"), stop(manager, key="s"))
            await sent_of(manager, executor, 1)
            return both, executor.names, await all_rows(db)

    (first, second), names, rows = go(tmp_path, scenario)
    assert (second.id, second.duplicate_of, second.reason) == (first.id, first.id, None)
    assert names == ["button.stop"]
    assert [row.duplicates for row in rows] == [1]


def test_a_waiting_stop_with_a_foreign_key_still_answers_the_next_one(tmp_path):
    async def scenario(path):
        executor = Calls("number.lamp")
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            lamp = await submit(manager, "number.lamp", 1, key="k")
            await until(lambda: executor.calls)
            first = await stop(manager, key="k")
            second = await stop(manager, key="k")
            executor.release()
            await idle(manager)
            return lamp, first, second, executor.names

    lamp, first, second, names = go(tmp_path, scenario)
    assert (first.id, first.duplicate_of) == (lamp.id + 1, None)
    assert second.duplicate_of == first.id
    assert names == ["number.lamp", "button.stop"]


def test_a_stop_with_a_foreign_key_that_fails_to_log_keeps_the_other_key(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            up = await submit(manager, "button.up", key="k")
            await sent_of(manager, executor, 1)
            await db.call(
                lambda conn: conn.execute(
                    "CREATE TRIGGER disk_full BEFORE INSERT ON commands"
                    " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
                )
            )
            lost = await stop(manager, key="k")
            await db.call(lambda conn: conn.execute("DROP TRIGGER disk_full"))
            return up, lost, await submit(manager, "button.up", key="k")

    up, lost, retried = go(tmp_path, scenario)
    assert lost.reason == "commands_unavailable"
    assert retried.duplicate_of == up.id


def test_the_key_of_another_value_is_a_conflict_for_other_commands(tmp_path):
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, _, _):
            await submit(manager, "number.lamp", 50, key="k")
            other = await submit(manager, "number.position", 50, key="k")
            await sent_of(manager, executor, 1)
            # the identifier of a stop belongs to the stop alone
            await stop(manager, key="s")
            as_up = await submit(manager, "button.up", key="s")
            await idle(manager)
            return other, as_up, executor.names

    other, as_up, names = go(tmp_path, scenario)
    assert (other.state, other.reason, other.duplicate_of) == (S.REJECTED, "conflict", None)
    assert (as_up.state, as_up.reason) == (S.REJECTED, "conflict")
    assert names == ["number.lamp", "button.stop"]


def test_keys_of_different_values_stay_apart_after_a_restart(tmp_path):
    async def scenario(path):
        clock = new_clock()
        executor = Calls()
        options = {"executor": executor, "clock": clock, **FREE}
        async with running(path, shutter(), **options) as (manager, _, _):
            up = await submit(manager, "button.up", key="k")
            await sent_of(manager, executor, 1)
            await stop(manager, key="k")
            await idle(manager)
        executor = options["executor"] = Calls()
        async with running(path, shutter(), **options) as (manager, _, _):
            retried = await submit(manager, "button.up", key="k")
            other = await submit(manager, "number.position", 1, key="k")
            halt = await stop(manager, key="k")
            await idle(manager)
            return up, retried, other, halt, executor.names

    up, retried, other, halt, names = go(tmp_path, scenario)
    assert retried.duplicate_of == up.id
    assert other.reason == "conflict"
    assert (halt.state, halt.duplicate_of) == (S.QUEUED, None)
    assert names == ["button.stop"]


def test_a_duplicate_of_a_command_cancelled_while_logged_ends_failed(tmp_path):
    # the row is written, the answer comes late: the duplicate is told "queued", but nobody
    # queues a command whose caller went away
    async def scenario(path):
        executor = Calls()
        async with running(path, shutter(), executor=executor, **FREE) as (manager, db, _):
            hold = hold_next_db_call(db)
            first = asyncio.create_task(submit(manager, "number.position", key="K"))
            await hold.wait_reached()
            answer = await submit(manager, "number.position", key="K")
            first.cancel()
            gone = await asyncio.gather(first, return_exceptions=True)
            hold.release()
            record = await asyncio.wait_for(manager.wait(1, 5), 3)
            rows = await all_rows(db)
            return gone[0], answer, record, rows, executor.calls, manager.status()["states"]

    gone, answer, record, rows, calls, states = go(tmp_path, scenario)
    assert isinstance(gone, asyncio.CancelledError)
    assert (answer.id, answer.duplicate_of, answer.state) == (1, 1, S.QUEUED)
    assert (record.state, record.reason) == (S.FAILED, "cancelled")
    assert [(row.id, row.state, row.reason) for row in rows] == [(1, "failed", "cancelled")]
    assert calls == []
    assert states.get("failed") == 1
