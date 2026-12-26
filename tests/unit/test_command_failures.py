"""What the command manager does when something fails: the log, the source of the write
points, a write point that changes under a waiting command."""

import asyncio
import logging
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
    state_reached,
    until,
)

from confluxius import commands
from confluxius.commands import CommandManager, NoWritePoints
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin, Written
from confluxius.storage.commands import NewCommand, insert_command, recover, set_state

DIMMER = number(interval=0.0)
FREE = {"device_min_interval_seconds": 0.0}


def go(scenario):
    return asyncio.run(scenario)


def submit(manager, value=50, entity_id="number.dimmer", **extra):
    return manager.submit(
        entity_id=entity_id, setpoint=Decimal(str(value)), origin=Origin.USER, **extra
    )


def answering(result):
    executor = BlockingExecutor(result)
    executor.release()
    return executor


async def without_table(db):
    """Every further access to the log fails with an sqlite3.Error."""
    await db.call(lambda conn: conn.execute("ALTER TABLE commands RENAME TO gone"))


async def table_back(db):
    await db.call(lambda conn: conn.execute("ALTER TABLE gone RENAME TO commands"))


async def refuse(db, event, state):
    """The log refuses rows that would get this state."""
    await db.call(
        lambda conn: conn.execute(
            f"CREATE TRIGGER full_{state} BEFORE {event} ON commands WHEN NEW.state = '{state}'"
            " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
        )
    )


# --- without a usable log ----------------------------------------------------------------


def test_a_log_that_cannot_be_read_at_start_leaves_only_the_commands_off(tmp_path, caplog):
    async def scenario():
        db = await open_db(tmp_path)
        executor = answering(Written(Decimal(50)))
        manager = CommandManager(
            database=db,
            clock=new_clock(),
            settings=settings(),
            targets=Targets(DIMMER),
            executor=executor,
        )
        try:
            await without_table(db)
            recovered = await manager.start()
            answer = await submit(manager)
            return recovered, manager.available, answer, executor.calls
        finally:
            await manager.stop()
            await db.close()

    recovered, available, answer, calls = go(scenario())
    assert recovered == {"failed": 0, "unknown": 0}
    assert not available
    assert (answer.state, answer.reason) == (S.REJECTED, "commands_unavailable")
    assert calls == []
    assert "command log unusable at start: OperationalError" in caplog.text


def test_without_a_log_nothing_is_known_and_nothing_fails(tmp_path):
    async def scenario():
        manager = CommandManager(
            database=None, clock=new_clock(), settings=settings(), targets=Targets(DIMMER)
        )
        assert await manager.start() == {"failed": 0, "unknown": 0}
        assert await manager.list_commands(limit=10) == []
        assert (await manager.prune(), await manager.reconcile()) == (0, 0)
        with pytest.raises(KeyError):
            await manager.get(1)
        with pytest.raises(KeyError):
            await manager.events(1)
        await manager.stop()

    go(scenario())


def test_before_the_platform_connects_nothing_can_be_written(tmp_path):
    async def scenario():
        async with running(tmp_path, NoWritePoints()) as (manager, _, _):
            return await submit(manager)

    answer = go(scenario())
    assert (answer.state, answer.reason) == (S.REJECTED, "unknown_entity")


# --- the log fails while running ---------------------------------------------------------


def test_a_duplicate_that_cannot_be_counted_is_not_written_again(tmp_path, caplog):
    async def scenario():
        executor = answering(Written(Decimal(50)))
        async with running(tmp_path, Targets(DIMMER), executor=executor) as (manager, db, _):
            first = await submit(manager, key="k")
            await state_reached(manager, first.id, S.CONFIRMED)
            await without_table(db)
            second = await submit(manager, key="k")
            await table_back(db)
            third = await submit(manager, key="k")
            return first, second, third, len(executor.calls)

    first, second, third, writes = go(scenario())
    assert (second.state, second.reason) == (S.REJECTED, "commands_unavailable")
    assert third.duplicate_of == first.id  # the identifier is still known
    assert writes == 1
    assert "duplicate could not be counted: OperationalError" in caplog.text


def test_a_rejection_that_cannot_be_logged_is_still_answered(tmp_path, caplog):
    async def scenario():
        async with running(tmp_path, Targets(DIMMER)) as (manager, db, _):
            await refuse(db, "INSERT", "rejected")
            answer = await submit(manager, entity_id="sensor.power")
            return answer, await all_rows(db), manager.status()

    answer, rows, status = go(scenario())
    assert (answer.state, answer.reason) == (S.REJECTED, "point_not_writable")
    assert rows == []
    assert status["rejections"] == {"point_not_writable": 1}
    assert "rejection could not be logged: IntegrityError" in caplog.text


def test_a_wait_for_confirmation_that_cannot_be_logged_ends_unconfirmed(tmp_path):
    async def scenario():
        executor = answering(Written(Decimal(40)))  # not there yet: waits for a reading
        async with running(tmp_path, Targets(DIMMER), executor=executor, **FREE) as setup:
            manager, db, _ = setup
            await refuse(db, "UPDATE", "pending_confirmation")
            sub = await submit(manager)
            record = await asyncio.wait_for(manager.wait(sub.id, 5), 3)
            await manager.observe("number.dimmer", Decimal(50))  # comes too late
            await submit(manager, 60)
            await until(lambda: len(executor.calls) == 2)  # the device goes on
            await until(lambda: manager.status()["oldest_open"] is None)
            return record, manager.status()["states"]

    record, states = go(scenario())
    assert record.state is S.UNCONFIRMED
    assert (states["unconfirmed"], states.get("confirmed", 0)) == (2, 0)


def test_the_hourly_pruning_survives_a_failing_log(tmp_path, caplog):
    async def scenario():
        async with running(tmp_path, Targets(DIMMER), keep_days=30) as (manager, db, clock):
            old = stamp(-40 * 86400, clock)

            def add(conn):
                insert_command(
                    conn,
                    NewCommand(
                        command_id=1,
                        key=None,
                        entity_id="number.dimmer",
                        integration="shelly",
                        device_key="abc",
                        point="brightness",
                        setpoint="50",
                        origin="user",
                        created_at=old,
                        state=S.REJECTED,
                        at=old,
                    ),
                )

            await db.call(add)
            await without_table(db)
            task = asyncio.create_task(manager.run())
            try:
                await clock.advance(3600)
                await until(lambda: "command log pruning failed" in caplog.text)
                await table_back(db)
                assert len(await all_rows(db)) == 1
                await clock.advance(3600)
                for _ in range(400):
                    if not (rows := await all_rows(db)):
                        break
                    await asyncio.sleep(0.005)
                return rows
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    assert go(scenario()) == []


# --- one command goes wrong ---------------------------------------------------------------


class Breaking(Targets):
    """A source of write points that fails while `broken` is set."""

    broken = False

    def send_block(self, target, setpoint):
        if self.broken:
            raise RuntimeError("secret detail")
        return super().send_block(target, setpoint)


def test_an_unexpected_failure_ends_one_command_and_the_device_goes_on(tmp_path, caplog):
    async def scenario():
        executor = answering(Written(Decimal(50)))
        targets = Breaking(DIMMER)
        async with running(tmp_path, targets, executor=executor, **FREE) as (manager, _, _):
            bad = await submit(manager, 13)
            targets.broken = True  # accepted; it fails when it is to be sent
            record = await asyncio.wait_for(manager.wait(bad.id, 5), 3)
            targets.broken = False
            good = await submit(manager, 50)
            after = await asyncio.wait_for(manager.wait(good.id, 5), 3)
            return record, after, [call.setpoint for call in executor.calls], manager.status()

    record, after, written, status = go(scenario())
    assert record.state is S.UNCONFIRMED
    assert after.state is S.CONFIRMED
    assert written == [Decimal(50)]  # the failed one never reached the device
    assert status["oldest_open"] is None
    assert "failed unexpectedly: RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


def test_an_end_nobody_waits_for_reports_its_failure(caplog):
    async def scenario():
        async def broken():
            raise RuntimeError("secret detail")

        async def fine():
            return None

        failed, ended, cancelled = (asyncio.ensure_future(c) for c in (broken(), fine(), fine()))
        cancelled.cancel()
        await asyncio.wait([failed, ended, cancelled])
        for task in (ended, cancelled):
            CommandManager._log_failed_end(task)
        assert caplog.text == ""
        CommandManager._log_failed_end(failed)

    with caplog.at_level(logging.DEBUG, logger="confluxius.commands"):
        go(scenario())
    assert "command end failed unexpectedly: RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


def test_the_memory_of_ended_commands_stays_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "FINAL_MEMORY", 3)

    async def scenario():
        executor = answering(Written(Decimal(50)))
        async with running(tmp_path, Targets(DIMMER), executor=executor, **FREE) as setup:
            manager, _, _ = setup
            ids = []
            for _ in range(5):
                sub = await submit(manager)
                ids.append(sub.id)
                await asyncio.wait_for(manager.wait(sub.id, 5), 3)
            kept = list(manager._final)
            first = await asyncio.wait_for(manager.wait(ids[0], 5), 3)  # the log still knows it
            return ids, kept, first

    ids, kept, first = go(scenario())
    assert kept == ids[-3:]
    assert (first.id, first.state) == (ids[0], S.CONFIRMED)


# --- a write point that changes, a damaged row --------------------------------------------


def test_an_entity_that_moved_to_another_device_confirms_only_the_newest(tmp_path):
    """The write point of an entity changes while a command waits for its confirmation: the
    new command is another output, so only the reading ends the older one."""

    async def scenario():
        targets = Targets(DIMMER)
        executor = answering(Written(Decimal(0)))
        async with running(tmp_path, targets, executor=executor, **FREE) as (manager, _, _):
            old = await submit(manager, 50)
            await state_reached(manager, old.id, S.PENDING_CONFIRMATION)
            targets.by_id["number.dimmer"] = number(device="new", interval=0.0)
            new = await submit(manager, 50)
            await state_reached(manager, new.id, S.PENDING_CONFIRMATION)
            await manager.observe("number.dimmer", Decimal(50))
            return await manager.get(old.id), await manager.get(new.id)

    old, new = go(scenario())
    assert (old.state, old.reason) == (S.UNCONFIRMED, "superseded")
    assert (new.state, new.readback) == (S.CONFIRMED, Decimal(50))


def test_a_damaged_setpoint_stays_open_and_does_not_hold_up_the_others(tmp_path):
    async def scenario():
        async with running(tmp_path, Targets()) as (manager, db, clock):
            at = stamp(-60, clock)

            def add(conn):
                for command_id, setpoint in ((1, "garbage"), (2, "50")):
                    insert_command(
                        conn,
                        NewCommand(
                            command_id=command_id,
                            key=None,
                            entity_id="number.dimmer",
                            integration="shelly",
                            device_key="abc",
                            point="brightness",
                            setpoint=setpoint,
                            origin="user",
                            created_at=at,
                            state=S.QUEUED,
                            at=at,
                        ),
                    )
                    set_state(conn, command_id, S.SENT, at=at)
                recover(conn, at=at)  # the process ended: their outcome is unknown

            await db.call(add)
            manager.connect(Targets(DIMMER), None, lambda _: Decimal(50))
            done = await manager.reconcile()
            steps = [
                await db.call(
                    lambda conn, i=i: conn.execute(
                        "SELECT reason FROM command_events WHERE command_id = ? ORDER BY id", (i,)
                    ).fetchall()
                )
                for i in (1, 2)
            ]
            return done, [step[-1][0] for step in steps]

    assert go(scenario()) == (1, ["restart", "reconciled_match"])
