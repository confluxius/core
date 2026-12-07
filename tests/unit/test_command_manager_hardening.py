"""Findings of the phase 8a review that were deferred to phase 8b1 (M2-M5, M7, M8)."""

import asyncio
import sqlite3
from decimal import Decimal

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
    until,
)

from confluxius.commands import CommandManager
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin, Written, judge
from confluxius.storage.commands import NewCommand, insert_command, set_state

DIMMER = number()


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def submit(manager, value=50, **extra):
    extra.setdefault("origin", Origin.USER)
    return manager.submit(entity_id="number.dimmer", setpoint=Decimal(str(value)), **extra)


def make_failing(db, new_state):
    return db.call(
        lambda conn: conn.execute(
            "CREATE TRIGGER disk_full BEFORE UPDATE ON commands"
            f" WHEN NEW.state = '{new_state}'"
            " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
        )
    )


def test_a_non_finite_readback_is_unconfirmed_no_readback(tmp_path):
    for bad in ("NaN", "Infinity", "-Infinity"):
        state, reason, readback = judge(Written(Decimal(bad)), Decimal(50), DIMMER.write_point)
        assert (state, reason, readback) == (S.UNCONFIRMED, "no_readback", None)

    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal("NaN")))
        executor.release()
        async with running(path, Targets(DIMMER), executor=executor) as (manager, db, _):
            sub = await submit(manager)
            record = await asyncio.wait_for(manager.wait(sub.id, 5), 3)
            return record, (await all_rows(db))[0]

    record, row = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.UNCONFIRMED, "no_readback")
    assert (row.state, row.reason) == ("unconfirmed", "no_readback")


def test_observe_ignores_non_finite_values(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(40)))
        executor.release()
        async with running(path, Targets(DIMMER), executor=executor) as (manager, _, _):
            sub = await submit(manager)
            await until(lambda: manager.status()["states"].get("pending_confirmation") == 1)
            await manager.observe("number.dimmer", Decimal("Infinity"))
            await manager.observe("number.dimmer", Decimal("NaN"))
            return (await manager.get(sub.id)).state

    assert go(tmp_path, scenario) is S.PENDING_CONFIRMATION


def test_a_submit_racing_stop_does_not_enqueue(tmp_path):
    async def scenario(path):
        async with running(path, Targets(DIMMER), executor=BlockingExecutor()) as (manager, db, _):
            gate = asyncio.Event()
            real = db.call

            async def slow(function, *args, **kwargs):
                await gate.wait()
                return await real(function, *args, **kwargs)

            db.call = slow
            task = asyncio.ensure_future(submit(manager))
            await asyncio.sleep(0.01)  # accepted, waiting for the log
            stopping = asyncio.ensure_future(manager.stop())
            await asyncio.sleep(0.01)
            gate.set()
            sub = await task
            await stopping
            db.call = real
            return sub, manager

    sub, manager = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.REJECTED, "commands_unavailable")
    assert all(task.done() for task in manager._workers.values())
    assert not any(manager._queues.values())


def test_a_duplicate_of_a_command_that_failed_to_log_is_unavailable(tmp_path):
    async def scenario(path):
        async with running(path, Targets(DIMMER), executor=BlockingExecutor()) as (manager, db, _):
            gate = asyncio.Event()
            real = db.call
            calls = []

            async def flaky(function, *args, **kwargs):
                calls.append(1)
                if len(calls) == 1:  # the insert of the first command
                    await gate.wait()
                    raise sqlite3.OperationalError("disk full")
                return await real(function, *args, **kwargs)

            db.call = flaky
            first = asyncio.ensure_future(submit(manager, key="x"))
            await asyncio.sleep(0.01)
            second = await submit(manager, key="x")
            gate.set()
            await first
            db.call = real
            return second

    second = go(tmp_path, scenario)
    assert (second.state, second.reason) == (S.REJECTED, "commands_unavailable")


def test_start_survives_unreadable_rows(tmp_path):
    async def scenario(path):
        clock = new_clock()
        db = await open_db(path)

        def damaged(conn):
            command_id = insert_command(
                conn,
                NewCommand(
                    key="k",
                    entity_id="number.dimmer",
                    integration="shelly",
                    device_key="abc",
                    point="brightness",
                    setpoint="abc",
                    origin="user",
                    created_at=stamp(-10, clock),
                    state=S.QUEUED,
                    at=stamp(-10, clock),
                ),
            )
            set_state(conn, command_id, S.SENT, at=stamp(-9, clock), sent_at="not a time")
            set_state(conn, command_id, S.CONFIRMED, at=stamp(-8, clock))

        await db.call(damaged)
        manager = CommandManager(
            database=db, clock=clock, settings=settings(), targets=Targets(DIMMER), executor=None
        )
        recovered = await manager.start()
        outcome = (manager.available, manager._db, manager.status()["available"])
        await db.close()
        return recovered, outcome

    recovered, outcome = go(tmp_path, scenario)
    assert recovered == {"failed": 0, "unknown": 0}
    assert outcome == (False, None, False)


def test_a_pending_timer_that_expires_during_a_failed_persist_finishes_once(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(40)))
        executor.release()
        async with running(path, Targets(DIMMER), executor=executor) as (manager, _, clock):
            real = manager._persist

            async def persist(command_id, state, **kwargs):
                if state is S.PENDING_CONFIRMATION:
                    await clock.advance(60)  # the confirmation time passes meanwhile
                    await until(lambda: manager.status()["states"].get("unconfirmed", 0) >= 1)
                    return False
                return await real(command_id, state, **kwargs)

            manager._persist = persist
            await submit(manager)
            await until(lambda: manager.status()["oldest_open"] is None)
            await asyncio.sleep(0.05)
            return manager.status()["states"]

    states = go(tmp_path, scenario)
    assert states.get("unconfirmed") == 1


def test_wait_returns_the_final_state_even_if_it_could_not_be_logged(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor(Written(Decimal(50)))
        executor.release()
        async with running(path, Targets(DIMMER), executor=executor) as (manager, db, _):
            await make_failing(db, "confirmed")
            sub = await submit(manager)
            record = await asyncio.wait_for(manager.wait(sub.id, 5), 3)
            return record, (await all_rows(db))[0].state

    record, logged = go(tmp_path, scenario)
    assert (record.state, record.readback) == (S.CONFIRMED, Decimal(50))
    assert logged == "sent"  # the log keeps its last state; recovery will mark it unknown
