"""The executor and the state bridge over the simulated device (phase 8b1)."""

import asyncio
import dataclasses
import json
import logging
from decimal import Decimal
from pathlib import Path

import pytest
from command_fixtures import Targets, all_rows, running, switch, until
from control_fixtures import SimDevice, control_env, released_limit, version

from confluxius.commands import CommandManager, NoWritePoints
from confluxius.control import HostExecutor, HostWritePoints, as_decimal
from confluxius.core.commands import Caller, CommandView, Failed, Origin, Written
from confluxius.core.commands import CommandState as S
from confluxius.core.credentials import Role
from confluxius.core.state import Quality
from confluxius.i18n import CORE_LOCALES
from confluxius.plugins.instances import InstanceState


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def submit(env, value=1000, key="SN1", **extra):
    extra.setdefault("origin", Origin.USER)
    return env.manager.submit(entity_id=env.entity_ids[key], setpoint=Decimal(value), **extra)


def test_a_released_command_reaches_the_plugin_and_is_confirmed(tmp_path):
    async def scenario(path):
        async with control_env(path) as env:
            sub = await submit(env)
            return await env.manager.wait(sub.id, 5)

    record = go(tmp_path, scenario)
    assert (record.state, record.readback) == (S.CONFIRMED, Decimal(1000))
    assert SimDevice.calls == [("SN1", "charge_limit", Decimal(1000))]


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"active": False}, "control_off"),
        ({"released": ()}, "output_not_released"),
    ],
)
def test_each_closed_layer_alone_blocks_and_the_plugin_is_never_called(tmp_path, kwargs, reason):
    async def scenario(path):
        async with control_env(path, **kwargs) as env:
            return await submit(env)

    sub = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.REJECTED, reason)
    assert SimDevice.calls == []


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


async def behind_a_blocked_write(env):
    """One command hangs in the plugin; a second one waits behind it, queued."""
    first = await submit(env)
    await until(lambda: len(SimDevice.calls) == 1)
    await env.clock.advance(61)  # past the interval of the write point
    second = await submit(env, value=2000)
    assert (second.state, second.reason) == (S.QUEUED, None)
    return first, second


def closed_while_queued(tmp_path, change, reason):
    """Close a layer while a command waits: no `sent`, no write, and the interval is not
    taken."""

    async def scenario(path):
        async with control_env(path, ("SN1", "hang"), execute_timeout_seconds=300) as env:
            _first, second = await behind_a_blocked_write(env)
            env.control.apply_version(version(**change))
            await env.clock.advance(301)  # the blocked write times out
            record = await asyncio.wait_for(env.manager.wait(second.id, 5), 3)
            events = await events_of(env.db, second.id)
            calls = list(SimDevice.calls)
            env.control.apply_version(version(releases=released_limit("SN1")))
            # 301 s after the first write; had the second taken the interval, 0 s after it
            again = await submit(env, value=3000)
            return record, events, calls, again

    record, events, calls, again = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, reason)
    assert [state for state, _ in events] == ["requested", "validated", "queued", "failed"]
    assert calls == [("SN1", "charge_limit", Decimal(1000))]
    assert (again.state, again.reason) == (S.QUEUED, None)


def test_switching_off_stops_a_queued_command_before_sent(tmp_path):
    off = {"active": False, "releases": released_limit("SN1")}
    closed_while_queued(tmp_path, off, "control_off")


def test_revoking_stops_a_queued_command(tmp_path):
    closed_while_queued(tmp_path, {"active": True, "releases": {}}, "output_not_released")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"active": False, "releases": released_limit("SN1")}, "control_off"),
        ({"active": True, "releases": {}}, "output_not_released"),
    ],
    ids=["switched_off", "revoked"],
)
def test_the_executor_checks_the_switch_right_before_writing(tmp_path, change, reason):
    async def scenario(path):
        async with control_env(path) as env:
            entity = env.entity_ids["SN1"]
            target = HostWritePoints(env.registry, env.host.facts, env.control).write_target(entity)
            command = CommandView(1, entity, Decimal(1000), target, Origin.USER)
            executor = HostExecutor(env.registry, env.host.facts, env.control)
            env.control.apply_version(version(**change))
            blocked = await executor.execute(command)
            calls = list(SimDevice.calls)
            env.control.apply_version(version(releases=released_limit("SN1")))
            return blocked, calls, await executor.execute(command)

    blocked, calls, open_again = go(tmp_path, scenario)
    assert blocked == Failed(reason)
    assert calls == []
    assert open_again == Written(Decimal(1000))


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"active": False, "releases": released_limit("SN1")}, "control_off"),
        ({"active": True, "releases": {}}, "output_not_released"),
    ],
    ids=["switched_off", "revoked"],
)
def test_switching_off_while_sent_is_being_stored_prevents_the_write(tmp_path, change, reason):
    async def scenario(path):
        async with control_env(path) as env:
            persist = env.manager._persist

            async def then_close(command_id, state, **kwargs):
                stored = await persist(command_id, state, **kwargs)
                if state is S.SENT:
                    env.control.apply_version(version(**change))
                return stored

            env.manager._persist = then_close
            sub = await submit(env)
            record = await asyncio.wait_for(env.manager.wait(sub.id, 5), 3)
            return record, await events_of(env.db, sub.id)

    record, events = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, reason)
    assert [state for state, _ in events][-2:] == ["sent", "failed"]
    assert SimDevice.calls == []


def test_switching_on_without_a_restart_reaches_the_plugin(tmp_path):
    async def scenario(path):
        async with control_env(path, active=False, released=()) as env:
            closed = await submit(env)
            env.control.apply_version(version(releases=released_limit("SN1")))
            opened = await submit(env)
            record = await asyncio.wait_for(env.manager.wait(opened.id, 5), 3)
            env.control.apply_version(version(active=False, releases=released_limit("SN1")))
            after = await submit(env)
            return closed, record, after, env.manager.status()["control"]

    closed, record, after, status = go(tmp_path, scenario)
    assert closed.reason == "control_off"
    assert record.state is S.CONFIRMED
    assert (after.state, after.reason) == (S.REJECTED, "control_off")
    assert SimDevice.calls == [("SN1", "charge_limit", Decimal(1000))]
    assert status == {
        "active": False,
        "allowed_outputs": 1,
        "locked_outputs": 0,
        "legacy_devices": 0,
        "executor": True,
    }


@pytest.mark.parametrize(
    ("kwargs", "setpoint", "reason"),
    [
        ({"caller": Caller(1, Role.VIEWER)}, 1, "role_forbidden"),
        ({}, 7, "out_of_range"),
        ({}, 1, "on_not_allowed"),
    ],
)
def test_at_submit_the_send_block_comes_after_role_and_setpoint(tmp_path, kwargs, setpoint, reason):
    async def scenario(path):
        targets = Targets(switch(), blocked={"switch.relay": "on_not_allowed"})
        async with running(path, targets) as (manager, _db, _clock):
            return await manager.submit(
                entity_id="switch.relay",
                setpoint=Decimal(setpoint),
                origin=Origin.USER,
                **kwargs,
            )

    sub = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.REJECTED, reason)


def test_a_blocked_setpoint_is_refused_before_it_can_count_as_a_duplicate(tmp_path):
    async def scenario(path):
        targets = Targets(switch())
        async with running(path, targets) as (manager, _db, _clock):

            async def send():
                return await manager.submit(
                    entity_id="switch.relay", setpoint=Decimal(1), origin=Origin.USER, key="k"
                )

            first = await send()
            targets.blocked["switch.relay"] = "on_not_allowed"
            return first, await send()

    first, second = go(tmp_path, scenario)
    assert first.state is S.QUEUED
    assert (second.state, second.reason, second.duplicate_of) == (
        S.REJECTED,
        "on_not_allowed",
        None,
    )


def test_without_a_connection_the_status_says_that_everything_is_off(tmp_path):
    async def scenario(path):
        async with running(path, Targets(), devices=frozenset({"a:b", "c:d"})) as (manager, *_):
            return manager.status()["control"]

    assert go(tmp_path, scenario) == {
        "active": False,
        "allowed_outputs": 0,
        "locked_outputs": 0,
        "legacy_devices": 2,
        "executor": False,
    }


@pytest.mark.parametrize("reason", ["output_not_released", "on_not_allowed"])
def test_the_reasons_have_a_german_and_an_english_text(reason):
    for language in ("de", "en"):
        data = json.loads((Path(CORE_LOCALES) / f"{language}.json").read_text(encoding="utf-8"))
        assert data[f"api.error.{reason}"]


def test_a_delayed_takeover_goes_pending_then_confirmed_by_the_bridge(tmp_path):
    async def scenario(path):
        async with control_env(path, ("SN1", "delayed")) as env:
            sub = await submit(env)
            await until(lambda: env.manager.status()["states"].get("pending_confirmation") == 1)
            pending = (await env.manager.get(sub.id)).state
            await env.clock.advance(3)  # the device takes the value over and publishes it
            record = await asyncio.wait_for(_finished(env, sub.id), 3)
            return pending, record

    pending, record = go(tmp_path, scenario)
    assert pending is S.PENDING_CONFIRMATION
    assert (record.state, record.readback) == (S.CONFIRMED, Decimal(1000))


async def _finished(env, command_id):
    for _ in range(400):
        record = await env.manager.get(command_id)
        if record.state in (S.CONFIRMED, S.UNCONFIRMED, S.FAILED):
            return record
        await asyncio.sleep(0.005)
    raise AssertionError("never finished")


def test_without_a_takeover_the_command_becomes_unconfirmed_after_the_confirm_time(tmp_path):
    async def scenario(path):
        async with control_env(path, ("SN1", "stuck")) as env:
            sub = await submit(env)
            await until(lambda: env.manager.status()["states"].get("pending_confirmation") == 1)
            await env.clock.advance(2)  # not yet taken over, the confirm time is 30 s
            await env.clock.advance(40)
            record = await asyncio.wait_for(_finished(env, sub.id), 3)
            return record

    record = go(tmp_path, scenario)
    assert record.state is S.UNCONFIRMED


def test_write_refused_fails_and_other_exceptions_are_unconfirmed(tmp_path):
    async def scenario(path):
        out = {}
        for mode in ("refuse", "raise"):
            async with control_env(path / mode, ("SN1", mode)) as env:
                sub = await submit(env)
                out[mode] = await env.manager.wait(sub.id, 5)
        return out

    (tmp_path / "refuse").mkdir()
    (tmp_path / "raise").mkdir()
    out = go(tmp_path, scenario)
    assert (out["refuse"].state, out["refuse"].reason) == (S.FAILED, "value_rejected")
    assert (out["raise"].state, out["raise"].reason) == (S.UNCONFIRMED, "executor_error")


def test_no_plugin_text_reaches_the_log_or_the_reason(tmp_path, caplog):
    async def scenario(path):
        out = []
        for mode in ("raise", "refuse_text"):
            async with control_env(path / mode, ("SN1", mode)) as env:
                sub = await submit(env)
                record = await env.manager.wait(sub.id, 5)
                rows = await all_rows(env.db)
                events = await env.db.call(
                    lambda conn: [tuple(r) for r in conn.execute("SELECT * FROM command_events")]
                )
                out.append((record, rows, events))
        return out

    (tmp_path / "raise").mkdir()
    (tmp_path / "refuse_text").mkdir()
    with caplog.at_level(logging.DEBUG):
        out = go(tmp_path, scenario)
    everything = caplog.text + repr(out)
    for secret in ("secret", "10.0.0.7", "geheim", "token"):
        assert secret not in everything
    assert out[1][0].reason == "write_refused"


def test_a_hanging_write_times_out_without_blocking_other_devices_or_stop(tmp_path):
    async def scenario(path):
        async with control_env(
            path, ("SN1", "hang"), ("SN2", "accept"), execute_timeout_seconds=2
        ) as env:
            hung = await submit(env, key="SN1")
            other = await submit(env, key="SN2")
            done = await env.manager.wait(other.id, 5)  # not held up by the hanging device
            await until(lambda: len(SimDevice.calls) == 2)
            await env.clock.advance(3)
            record = await asyncio.wait_for(_finished(env, hung.id), 3)
            await asyncio.wait_for(env.manager.stop(), 3)
            return done, record

    done, record = go(tmp_path, scenario)
    assert done.state is S.CONFIRMED
    assert (record.state, record.reason) == (S.UNCONFIRMED, "timeout")


@pytest.mark.parametrize(
    ("how", "reason"), [("points", "point_not_writable"), ("ended", "device_unavailable")]
)
def test_a_device_that_went_away_after_acceptance_fails_without_a_write(tmp_path, how, reason):
    async def scenario(path):
        async with control_env(path) as env:
            sub = await submit(env)  # accepted; the worker has not run yet
            inst = env.host._instances["inst-SN1"]
            if how == "points":  # the device was recognised anew without a write point
                inst.write_points.clear()
            else:  # its instance ended: what the host's release does
                inst.write_points.clear()
                inst.state = InstanceState.STOPPED
            return await asyncio.wait_for(env.manager.wait(sub.id, 5), 3)

    record = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, reason)
    assert SimDevice.calls == []


def test_a_write_point_that_became_stricter_after_acceptance_is_not_written(tmp_path):
    async def scenario(path):
        async with control_env(path) as env:
            sub = await submit(env, value=4000)  # inside 0..5000
            inst = env.host._instances["inst-SN1"]
            old = inst.write_points[env.uid()]["charge_limit"]
            inst.write_points[env.uid()] = {
                "charge_limit": dataclasses.replace(old, maximum=Decimal(3000))
            }
            return await asyncio.wait_for(env.manager.wait(sub.id, 5), 3)

    record = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, "point_not_writable")
    assert SimDevice.calls == []


def test_a_refusal_code_changed_after_construction_is_still_only_an_identifier(tmp_path):
    async def scenario(path):
        async with control_env(path, ("SN1", "refuse_late")) as env:
            sub = await submit(env)
            record = await env.manager.wait(sub.id, 5)
            events = await env.db.call(
                lambda conn: [tuple(r) for r in conn.execute("SELECT * FROM command_events")]
            )
            return record, events

    record, events = go(tmp_path, scenario)
    assert record.reason == "write_refused"
    assert "geheim" not in repr(record) + repr(events)


async def press(env, key="SN1"):
    """Release the button of a `SimDevice` (and `charge_limit` as before) and press it."""
    releases = released_limit(key) | {(f"inst-{key}", key, "pulse"): "other"}
    env.control.apply_version(version(releases=releases))
    return await env.manager.submit(
        entity_id=env.button_ids[key], setpoint=Decimal(1), origin=Origin.USER
    )


@pytest.mark.parametrize("mode", ["no_readback", "stuck"])
def test_a_pressed_button_is_confirmed_as_soon_as_the_device_took_it(tmp_path, mode):
    """`stuck` reads back 0: a readback of a button says nothing."""

    async def scenario(path):
        async with control_env(path, ("SN1", mode), button=True) as env:
            sub = await press(env)
            record = await asyncio.wait_for(env.manager.wait(sub.id, 5), 3)
            return record, await events_of(env.db, sub.id)

    record, events = go(tmp_path, scenario)
    assert (record.state, record.reason, record.readback) == (S.CONFIRMED, None, None)
    assert [state for state, _ in events][-2:] == ["sent", "confirmed"]
    assert SimDevice.calls == [("SN1", "pulse", Decimal(1))]


@pytest.mark.parametrize(
    ("mode", "state", "reason"),
    [("refuse", S.FAILED, "value_rejected"), ("raise", S.UNCONFIRMED, "executor_error")],
)
def test_a_button_the_device_did_not_take_is_not_confirmed(tmp_path, mode, state, reason):
    async def scenario(path):
        async with control_env(path, ("SN1", mode), button=True) as env:
            sub = await press(env)
            return await asyncio.wait_for(env.manager.wait(sub.id, 5), 3)

    record = go(tmp_path, scenario)
    assert (record.state, record.reason) == (state, reason)


def test_a_button_timeout_is_unconfirmed(tmp_path):
    async def scenario(path):
        async with control_env(
            path, ("SN1", "hang"), button=True, execute_timeout_seconds=2
        ) as env:
            sub = await press(env)
            await until(lambda: len(SimDevice.calls) == 1)
            await env.clock.advance(3)
            return await asyncio.wait_for(_finished(env, sub.id), 3)

    record = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.UNCONFIRMED, "timeout")


def test_the_bridge_turns_booleans_into_numbers_and_ignores_the_rest():
    assert as_decimal(True) == Decimal(1)
    assert as_decimal(False) == Decimal(0)
    assert as_decimal(Decimal("12.5")) == Decimal("12.5")
    for value in ("text", None, Decimal("NaN"), Decimal("Infinity")):
        assert as_decimal(value) is None


def test_a_crash_in_the_middle_leaves_unknown_after_restart_and_sends_nothing_again(tmp_path):
    async def scenario(path):
        async with control_env(path, ("SN1", "hang")) as env:
            sub = await submit(env)
            await until(lambda: len(SimDevice.calls) == 1)
            await env.manager.stop()  # the process ends here: the log says "sent"
            logged = (await all_rows(env.db))[0].state
            fresh = CommandManager(
                database=env.db,
                clock=env.clock,
                settings=env.settings,
                targets=NoWritePoints(),
                executor=None,
            )
            recovered = await fresh.start()
            return sub, logged, recovered, (await all_rows(env.db))[0].state

    _sub, logged, recovered, after = go(tmp_path, scenario)
    assert (logged, after) == ("sent", "unknown")
    assert recovered == {"failed": 0, "unknown": 1}
    assert len(SimDevice.calls) == 1


def test_the_bridge_reports_values_of_a_pending_command(tmp_path):
    async def scenario(path):
        async with control_env(path, ("SN1", "delayed")) as env:
            sub = await submit(env)
            await until(lambda: env.manager.status()["states"].get("pending_confirmation") == 1)
            uid = env.registry.entity_by_id(env.entity_ids["SN1"]).uid
            env.states.update(uid, "text")  # ignored
            env.states.update(uid, Decimal(10), quality=Quality.STALE)  # ignored
            await asyncio.sleep(0.05)
            still = (await env.manager.get(sub.id)).state
            env.states.update(uid, Decimal(1000))  # a value inside the tolerance
            record = await asyncio.wait_for(_finished(env, sub.id), 3)
            return still, record

    still, record = go(tmp_path, scenario)
    assert still is S.PENDING_CONFIRMATION
    assert record.state is S.CONFIRMED
