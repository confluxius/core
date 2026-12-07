"""The role as the fourth protection layer and the caller recorded with a command (8c-2)."""

import asyncio
from decimal import Decimal

from command_fixtures import BlockingExecutor, Targets, all_rows, number, running, switch

from confluxius.core.commands import Caller, Origin
from confluxius.core.commands import CommandState as S
from confluxius.core.credentials import Role

DIMMER = number()
TARGETS = Targets(DIMMER, switch())


def submit(manager, value=50, entity="number.dimmer", **extra):
    extra.setdefault("origin", Origin.USER)
    return manager.submit(entity_id=entity, setpoint=Decimal(str(value)), **extra)


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def test_operator_caller_is_accepted_and_stored_with_actor(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, _, _):
            sub = await submit(manager, caller=Caller(7, Role.OPERATOR))
            return sub, await manager.get(sub.id)

    sub, record = go(tmp_path, scenario)
    assert sub.state is S.QUEUED
    assert record.actor == 7
    assert record.origin is Origin.USER


def test_viewer_is_role_forbidden_only_when_every_other_layer_is_open(tmp_path):
    async def scenario(path):
        executor = BlockingExecutor()
        async with running(path, TARGETS, executor=executor) as (manager, db, _):
            refused = await submit(manager, caller=Caller(9, Role.VIEWER))
            rows = await all_rows(db)
            return refused, rows, executor.calls

    refused, rows, calls = go(tmp_path, scenario)
    assert refused.state is S.REJECTED and refused.reason == "role_forbidden"
    assert [(row.state, row.reason, row.actor) for row in rows] == [
        ("rejected", "role_forbidden", 9)
    ]
    assert calls == []


def test_a_closed_layer_shows_its_own_reason_to_a_viewer(tmp_path):
    async def scenario(path):
        targets = Targets(DIMMER, reasons={"number.dimmer": "control_off"})
        async with running(path, targets, executor=BlockingExecutor()) as (manager, _, _):
            return await submit(manager, caller=Caller(9, Role.VIEWER))

    assert go(tmp_path, scenario).reason == "control_off"


def test_role_layer_comes_before_setpoint_validation(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, _, _):
            return await submit(manager, 101, caller=Caller(9, Role.VIEWER))

    assert go(tmp_path, scenario).reason == "role_forbidden"


def test_no_caller_changes_nothing(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, _, _):
            sub = await submit(manager)
            return sub, await manager.get(sub.id)

    sub, record = go(tmp_path, scenario)
    assert sub.state is S.QUEUED and record.actor is None


def test_submitted_counters_split_api_and_internal(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, _, _):
            await submit(manager, 10, caller=Caller(1, Role.OPERATOR), key="a")
            await submit(manager, 11, caller=Caller(2, Role.VIEWER), key="b")
            await submit(manager, 12, entity="switch.relay", key="c")
            return manager.status()["submitted"]

    assert go(tmp_path, scenario) == {"api": 2, "internal": 1}


def test_list_and_events_of_the_manager(tmp_path):
    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, _, _):
            first = await submit(manager, 10, key="a")
            second = await submit(manager, 101, key="b")
            listed = await manager.list_commands(limit=10)
            only_rejected = await manager.list_commands(limit=10, state=S.REJECTED)
            by_entity = await manager.list_commands(limit=10, entity_id="switch.relay")
            events = await manager.events(second.id)
            try:
                await manager.events(999)
            except KeyError:
                missing = True
            return first, second, listed, only_rejected, by_entity, events, missing

    first, second, listed, only_rejected, by_entity, events, missing = go(tmp_path, scenario)
    assert [r.id for r in listed] == [second.id, first.id]
    assert [r.id for r in only_rejected] == [second.id]
    assert by_entity == []
    assert [(e.state, e.reason) for e in events] == [
        (S.REQUESTED, None),
        (S.REJECTED, "out_of_range"),
    ]
    assert missing


def test_read_errors_of_the_log_become_commands_unavailable(tmp_path):
    import sqlite3

    import pytest

    from confluxius.core.commands import CommandsUnavailable

    async def scenario(path):
        async with running(path, TARGETS, executor=BlockingExecutor()) as (manager, db, _):
            sub = await submit(manager)

            async def broken(work):
                raise sqlite3.OperationalError("disk I/O error")

            db.call = broken
            for read in (
                manager.get(sub.id),
                manager.list_commands(limit=5),
                manager.events(sub.id),
            ):
                with pytest.raises(CommandsUnavailable):
                    await read
            del db.call  # the real method again, for the clean shutdown

    go(tmp_path, scenario)
