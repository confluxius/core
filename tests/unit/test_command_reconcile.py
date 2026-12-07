"""Commands of unknown outcome are reconciled with what the device reads now (phase 8b2)."""

import asyncio
import sqlite3
from datetime import timedelta
from decimal import Decimal

from command_fixtures import (
    NOW,
    Targets,
    all_rows,
    new_clock,
    number,
    open_db,
    settings,
    stamp,
    until,
)

from confluxius.commands import CommandManager
from confluxius.control import StateReader
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.commands import CommandState as S
from confluxius.core.registry import Registry
from confluxius.core.state import Quality, StateManager
from confluxius.plugin_api import EntityDescription, EntityType
from confluxius.storage.commands import NewCommand, insert_command, set_state

DIMMER = number(tolerance=2)


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


class CountingExecutor:
    def __init__(self):
        self.calls = 0

    async def execute(self, command):
        self.calls += 1
        raise AssertionError("the reconciliation must never send")


class Value:
    """The current value of the entity; `None` until a test sets it."""

    def __init__(self, value=None):
        self.value = value

    def __call__(self, entity_id):
        return None if self.value is None else Decimal(self.value)


async def with_unknown(
    path,
    value,
    *,
    targets=None,
    count=1,
    entity_id="number.dimmer",
    steps=(S.SENT,),
    entity_type=None,
    **setting_overrides,
):
    """A manager that started over a log with `count` commands of unknown outcome: each went
    through `steps` in an earlier run."""
    clock = new_clock()
    db = await open_db(path)
    at = stamp(-60, clock)

    def seed(conn):
        for number_ in range(count):
            command_id = insert_command(
                conn,
                NewCommand(
                    key=f"k{number_}",
                    entity_id=entity_id,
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
                set_state(conn, command_id, step, at=at, sent_at=at if step is S.SENT else None)

    await db.call(seed)
    executor = CountingExecutor()
    manager = CommandManager(
        database=db,
        clock=clock,
        settings=settings(**setting_overrides),
        targets=Targets(DIMMER),
    )
    await manager.start()
    manager.connect(
        targets or Targets(DIMMER), executor, current_value=value, entity_type=entity_type
    )
    return manager, db, clock, executor


async def events_of(db, command_id):
    return await db.call(
        lambda conn: [
            tuple(row)
            for row in conn.execute(
                "SELECT state, reason FROM command_events WHERE command_id = ? ORDER BY id",
                (command_id,),
            )
        ]
    )


def test_reconcile_marks_a_matching_unknown_and_never_sends(tmp_path):
    async def scenario(path):
        manager, db, _clock, executor = await with_unknown(path, Value(51))
        try:
            before = manager.status()["unknown"]
            done = await manager.reconcile()
            rows = await all_rows(db)
            return before, done, rows, await events_of(db, rows[0].id), manager.status(), executor
        finally:
            await manager.stop()
            await db.close()

    before, done, rows, events, status, executor = go(tmp_path, scenario)
    assert (before, done, status["unknown"]) == (1, 1, 0)
    assert (rows[0].state, rows[0].reconciled) == ("unknown", 1)
    assert events[-1] == ("unknown", "reconciled_match")
    assert executor.calls == 0


def test_reconcile_marks_a_differing_value(tmp_path):
    async def scenario(path):
        manager, db, _clock, _executor = await with_unknown(path, Value(80))
        try:
            await manager.reconcile()
            rows = await all_rows(db)
            return rows[0], await events_of(db, rows[0].id)
        finally:
            await manager.stop()
            await db.close()

    row, events = go(tmp_path, scenario)
    assert (row.state, row.reconciled) == ("unknown", 1)
    assert events[-1] == ("unknown", "reconciled_differs")


def test_reconcile_leaves_the_command_without_a_current_value(tmp_path):
    async def scenario(path):
        manager, db, _clock, _executor = await with_unknown(path, Value(None))
        try:
            done = await manager.reconcile()
            return done, (await all_rows(db))[0].reconciled, manager.status()["unknown"]
        finally:
            await manager.stop()
            await db.close()

    assert go(tmp_path, scenario) == (0, 0, 1)


def test_reconcile_leaves_the_command_when_the_point_is_blocked(tmp_path):
    async def scenario(path):
        blocked = Targets(DIMMER, reasons={"number.dimmer": "control_off"})
        manager, db, _clock, _executor = await with_unknown(path, Value(50), targets=blocked)
        try:
            done = await manager.reconcile()
            return done, (await all_rows(db))[0].reconciled
        finally:
            await manager.stop()
            await db.close()

    assert go(tmp_path, scenario) == (0, 0)


def test_reconcile_without_a_state_source_does_nothing(tmp_path):
    async def scenario(path):
        manager, db, _clock, _executor = await with_unknown(path, None)
        try:
            return await manager.reconcile(), (await all_rows(db))[0].reconciled
        finally:
            await manager.stop()
            await db.close()

    assert go(tmp_path, scenario) == (0, 0)


def test_reconcile_runs_after_start_and_periodically_until_nothing_is_left(tmp_path):
    async def scenario(path):
        value = Value(None)
        manager, db, clock, _executor = await with_unknown(
            path, value, reconcile_seconds=300, count=2
        )
        task = asyncio.create_task(manager.run())
        try:
            await clock.advance(0)
            await clock.advance(14)
            early = manager.status()["unknown"]  # the first run is after 15 s
            await clock.advance(1)  # a first run finds no value
            await asyncio.sleep(0.05)
            none_yet = manager.status()["unknown"]
            value.value = 50
            await clock.advance(299)
            await asyncio.sleep(0.05)
            still = manager.status()["unknown"]  # the next run is after reconcile_seconds
            await clock.advance(1)
            await until(lambda: manager.status()["unknown"] == 0)
            return early, none_yet, still
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await manager.stop()
            await db.close()

    assert go(tmp_path, scenario) == (2, 2, 2)


def test_a_failing_log_does_not_stop_the_reconcile_loop(tmp_path):
    async def scenario(path):
        manager, db, clock, _executor = await with_unknown(path, Value(50), reconcile_seconds=10)
        calls = []

        async def flaky():
            calls.append(len(calls))
            if len(calls) == 1:
                raise sqlite3.OperationalError("disk I/O error")
            return 0

        manager.reconcile = flaky
        task = asyncio.create_task(manager.run())
        try:
            await clock.advance(0)
            await clock.advance(15)
            await asyncio.sleep(0.05)
            await clock.advance(10)
            await until(lambda: len(calls) >= 2)
            return task.done()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await manager.stop()
            await db.close()

    assert go(tmp_path, scenario) is False


# --- buttons: nothing to read back --------------------------------------------------------


def a_button(entity_id):
    return EntityType.BUTTON


def closed_button(tmp_path, value, **options):
    """Reconcile one command on `button.pulse`: (done, row, events, unknown, sent)."""

    async def scenario(path):
        manager, db, _clock, executor = await with_unknown(
            path, value, entity_id="button.pulse", **options
        )
        try:
            done = await manager.reconcile()
            row = (await all_rows(db))[0]
            events = await events_of(db, row.id)
            return done, row, events, manager.status()["unknown"], executor.calls
        finally:
            await manager.stop()
            await db.close()

    return go(tmp_path, scenario)


def test_an_unknown_button_command_is_closed_as_not_checkable(tmp_path):
    # a state source that knows no value, and a write point that is not blocked
    targets = Targets(number("button.pulse", "pulse", minimum=1, maximum=1))
    done, row, events, unknown, sent = closed_button(
        tmp_path, Value(None), targets=targets, entity_type=a_button
    )

    assert (done, unknown, sent) == (1, 0, 0)
    assert (row.state, row.reconciled) == ("unknown", 1)
    assert events[-1] == ("unknown", "not_checkable")


def test_that_works_with_control_off_and_the_instance_gone(tmp_path):
    registry = Registry(default_catalog())
    device = registry.add_device(
        "shelly", "abc", name="d", manufacturer="m", model="x", firmware="1"
    )
    button = EntityDescription(
        point="pulse",
        name="entity.pulse",
        entity_type=EntityType.BUTTON,
        measurement_class="other",
        unit=None,
    )
    registry.sync_entities(device.uid, [button])
    entity_id = registry.entities(device.uid)[0].entity_id
    registry.orphan_device(device.uid)  # its instance was removed
    off = Targets(reasons={entity_id: "control_off"})  # no write target

    async def scenario(path):
        manager, db, _clock, _executor = await with_unknown(
            path,
            None,  # no source of current values either
            targets=off,
            entity_id=entity_id,
            entity_type=lambda eid: registry.entity_by_id(eid).description.entity_type,
        )
        try:
            done = await manager.reconcile()
            rows = await all_rows(db)
            return done, await events_of(db, rows[0].id), manager.status()["unknown"]
        finally:
            await manager.stop()
            await db.close()

    done, events, unknown = go(tmp_path, scenario)

    assert (done, unknown) == (1, 0)
    assert events[-1] == ("unknown", "not_checkable")


def test_an_unconfirmed_button_becomes_unknown_at_start_and_is_closed(tmp_path):
    done, row, events, unknown, _sent = closed_button(
        tmp_path, Value(None), steps=(S.SENT, S.UNCONFIRMED), entity_type=a_button
    )

    assert (done, unknown) == (1, 0)
    assert (row.state, row.reconciled) == ("unknown", 1)
    assert events[-3:] == [
        ("unconfirmed", None),
        ("unknown", "restart"),
        ("unknown", "not_checkable"),
    ]


def test_only_what_the_registry_calls_a_button_is_closed_without_a_value(tmp_path):
    # a number the platform still knows, with no value to compare: it stays open
    targets = Targets(number("button.pulse", "pulse", minimum=1, maximum=1))
    done, row, _events, unknown, _sent = closed_button(
        tmp_path, None, targets=targets, entity_type=lambda _entity_id: EntityType.NUMBER
    )

    assert (done, row.reconciled, unknown) == (0, 0, 1)


def test_an_entity_the_registry_does_not_know_any_more_is_closed_as_gone(tmp_path):
    done, row, events, unknown, _sent = closed_button(
        tmp_path, None, entity_type=lambda _entity_id: None
    )

    assert (done, row.reconciled, unknown) == (1, 1, 0)
    assert events[-1] == ("unknown", "entity_gone")


# --- the value the reconciliation compares with -------------------------------------------


def reader(since_offset=0):
    clock = new_clock()
    bus = EventBus()
    registry = Registry(default_catalog())
    states = StateManager(clock, bus)
    device = registry.add_device(
        "shelly", "abc", name="d", manufacturer="m", model="x", firmware="1"
    )
    registry.sync_entities(
        device.uid,
        [
            EntityDescription(
                point="brightness",
                name="entity.brightness",
                entity_type=EntityType.NUMBER,
                measurement_class="other",
                unit=None,
            )
        ],
    )
    entity = registry.entities(device.uid)[0]
    since = clock.utc_now() + timedelta(seconds=since_offset)
    return StateReader(states, registry, since), states, entity, clock


def test_state_reader_gives_a_valid_number_received_since_the_start():
    read, states, entity, _clock = reader()
    assert read(entity.entity_id) is None  # nothing yet

    states.update(entity.uid, Decimal(40))
    assert read(entity.entity_id) == Decimal(40)


def test_state_reader_ignores_old_invalid_and_non_numeric_states():
    read, states, entity, _clock = reader(since_offset=60)  # the platform started a minute later
    states.update(entity.uid, Decimal(40))
    assert read(entity.entity_id) is None  # received before the start

    read, states, entity, _clock = reader()
    states.update(entity.uid, Decimal(40), quality=Quality.STALE)
    assert read(entity.entity_id) is None
    states.update(entity.uid, "text")
    assert read(entity.entity_id) is None
    states.update(entity.uid, True)
    assert read(entity.entity_id) == Decimal(1)
    assert read("number.nothing") is None
    assert NOW  # (the shared clock start, kept for the readers of this file)


def test_two_reconciliations_at_once_keep_the_count_right(tmp_path):
    async def scenario(path):
        manager, db, _clock, _executor = await with_unknown(path, Value(50), count=3)
        try:
            await asyncio.gather(manager.reconcile(), manager.reconcile())
            return manager.status()["unknown"], [row.reconciled for row in await all_rows(db)]
        finally:
            await manager.stop()
            await db.close()

    assert go(tmp_path, scenario) == (0, [1, 1, 1])


def test_an_entity_the_user_only_switched_off_is_not_closed_as_gone(tmp_path):
    # the platform still knows it and it will be back: the outcome stays open
    targets = Targets(
        number("button.pulse", "pulse", minimum=1, maximum=1),
        reasons={"button.pulse": "unknown_entity"},
        disabled=("button.pulse",),
    )
    done, row, _events, unknown, _sent = closed_button(
        tmp_path, None, targets=targets, entity_type=lambda _entity_id: EntityType.NUMBER
    )

    assert (done, row.reconciled, unknown) == (0, 0, 1)
