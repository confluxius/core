"""An automation may not switch an output that asks before switching (Automationen 2a)."""

import asyncio
from decimal import Decimal

from command_fixtures import BlockingExecutor, Targets, all_rows, button, number, running

from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin
from confluxius.plugin_api import OutputAction

DIMMER = number()
STOP = button("button.stop", "stop", device="xyz", output="roller_0", action=OutputAction.STOP)
UP = button("button.up", "open", device="xyz", output="roller_0", action=OutputAction.UP)


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def ask(manager, entity="number.dimmer", value=50, origin=Origin.AUTOMATION, key=None):
    return manager.submit(entity_id=entity, setpoint=Decimal(value), origin=origin, key=key)


def test_automation_command_on_an_output_with_confirmation_is_rejected(tmp_path):
    async def scenario(path):
        targets = Targets(DIMMER, confirming=("number.dimmer",))
        executor = BlockingExecutor()
        async with running(path, targets, executor=executor) as (manager, db, _):
            sub = await ask(manager, key="auto:rule_a:1")
            return sub, await all_rows(db), executor.calls

    sub, rows, calls = go(tmp_path, scenario)
    assert sub.state is S.REJECTED and sub.reason == "confirmation_required"
    assert [(r.state, r.reason, r.origin) for r in rows] == [
        ("rejected", "confirmation_required", Origin.AUTOMATION)
    ]
    assert calls == []


def test_stop_is_not_rejected_for_confirmation(tmp_path):
    async def scenario(path):
        targets = Targets(UP, STOP, confirming=("button.up", "button.stop"))
        async with running(path, targets, executor=BlockingExecutor()) as (manager, _, _):
            stop = await ask(manager, "button.stop", 1)
            up = await ask(manager, "button.up", 1)
            return stop, up

    stop, up = go(tmp_path, scenario)
    assert stop.state is S.QUEUED
    assert (up.state, up.reason) == (S.REJECTED, "confirmation_required")


def test_user_command_with_confirmation_is_not_affected(tmp_path):
    async def scenario(path):
        targets = Targets(DIMMER, confirming=("number.dimmer",))
        async with running(path, targets, executor=BlockingExecutor()) as (manager, _, _):
            return await ask(manager, origin=Origin.USER)

    assert go(tmp_path, scenario).state is S.QUEUED


def test_automation_command_without_confirmation_is_accepted_and_keeps_its_key(tmp_path):
    async def scenario(path):
        async with running(path, Targets(DIMMER), executor=BlockingExecutor()) as (manager, _, _):
            sub = await ask(manager, key="auto:rule_a:2")
            return sub, await manager.get(sub.id)

    sub, record = go(tmp_path, scenario)
    assert sub.state is S.QUEUED
    assert (record.origin, record.key, record.actor) == (Origin.AUTOMATION, "auto:rule_a:2", None)
