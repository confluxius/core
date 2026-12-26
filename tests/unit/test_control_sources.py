"""The write point source: three protection layers, each with its own reason."""

import asyncio
import dataclasses
import logging
from decimal import Decimal

import pytest
from control_fixtures import control_env, released_limit, version

from confluxius.control import HostWritePoints
from confluxius.plugin_api import OutputAction


def source_of(env):
    return HostWritePoints(env.registry, env.host.facts, env.control)


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def test_all_layers_open_gives_the_target(tmp_path):
    async def scenario(path):
        async with control_env(path) as env:
            source = source_of(env)
            entity = env.entity_ids["SN1"]
            return source.write_target(entity), env

    target, _env = go(tmp_path, scenario)
    assert target is not None
    assert (target.integration, target.device_key) == ("dev", "SN1")
    assert target.write_point.point == "charge_limit"
    assert target.entity_type.value == "number"


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("unknown", "unknown_entity"),
        ("off", "control_off"),
        ("read_only", "point_not_writable"),
        ("not_released", "output_not_released"),
    ],
)
def test_the_layers_are_checked_in_order_with_their_own_reason(tmp_path, case, reason):
    async def scenario(path):
        active = case != "off"
        released = () if case == "not_released" else None
        async with control_env(path, active=active, released=released) as env:
            source = source_of(env)
            entity = env.entity_ids["SN1"]
            if case == "unknown":
                entity = "number.nothing"
            if case == "read_only":
                entity = next(
                    record.entity_id
                    for record in env.registry.entities(env.uid())
                    if record.description.point == "ac_power"
                )
            return source.write_target(entity), source.block_reason(entity)

    target, why = go(tmp_path, scenario)
    assert target is None
    assert why == reason


def test_not_writable_is_said_before_a_missing_release(tmp_path):
    """Only the write point says which output a value belongs to."""

    async def scenario(path):
        async with control_env(path, released=()) as env:
            entity = next(
                record.entity_id
                for record in env.registry.entities(env.uid())
                if record.description.point == "ac_power"
            )
            return source_of(env).block_reason(entity)

    assert go(tmp_path, scenario) == "point_not_writable"


def test_global_off_wins_over_a_missing_release(tmp_path):
    async def scenario(path):
        async with control_env(path, active=False, released=()) as env:
            return source_of(env).block_reason(env.entity_ids["SN1"])

    assert go(tmp_path, scenario) == "control_off"


def test_a_disabled_entity_is_unknown(tmp_path):
    from confluxius.core.registry import EntityOverrides

    async def scenario(path):
        async with control_env(path) as env:
            entity = env.entity_ids["SN1"]
            record = env.registry.entity_by_id(entity)
            env.registry.set_overrides(record.uid, EntityOverrides(enabled=False))
            return source_of(env).block_reason(entity)

    assert go(tmp_path, scenario) == "unknown_entity"


def test_the_target_names_the_owner_and_the_points_of_its_output(tmp_path):
    async def scenario(path):
        async with control_env(path) as env:
            return source_of(env).write_target(env.entity_ids["SN1"])

    target = go(tmp_path, scenario)
    assert (target.instance, target.output) == ("inst-SN1", "charge_limit")
    assert target.output_points == ("charge_limit",)
    assert (target.stop_points, target.is_stop) == (frozenset(), False)


def test_the_target_leaves_the_stop_out_of_its_output_and_lists_every_stop(tmp_path):
    async def scenario(path):
        async with control_env(path) as env:
            inst = env.host._instances["inst-SN1"]
            base = inst.write_points[env.uid()]["charge_limit"]
            stop = dataclasses.replace(base, point="halt", action=OutputAction.STOP)
            other = dataclasses.replace(stop, point="halt_2", output="second")
            inst.write_points[env.uid()] = {"charge_limit": base, "halt": stop, "halt_2": other}
            return source_of(env).write_target(env.entity_ids["SN1"])

    target = go(tmp_path, scenario)
    assert target.output_points == ("charge_limit",)
    assert target.stop_points == frozenset({"halt", "halt_2"})


def test_send_block_asks_the_owner_and_else_the_instance_of_the_target(tmp_path):
    async def scenario(path):
        async with control_env(path) as env:
            source = source_of(env)
            target = source.write_target(env.entity_ids["SN1"])
            stale = dataclasses.replace(target, instance="somebody-else")
            owned = source.send_block(stale, Decimal(1000))  # the owner counts
            env.host.facts.device_owner = lambda uid: None  # nobody has registered it
            return (
                owned,
                source.send_block(target, Decimal(1000)),
                source.send_block(stale, Decimal(1000)),
            )

    assert go(tmp_path, scenario) == (None, None, "output_not_released")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"active": False, "releases": released_limit("SN1")}, "control_off"),
        ({"active": True, "releases": {}}, "output_not_released"),
        ({"active": False, "releases": {}}, "control_off"),
        (
            {"active": True, "releases": released_limit("SN1", attached="door")},
            "output_not_released",
        ),
    ],
)
def test_send_block_reads_the_state_as_it_is_now(tmp_path, change, reason):
    async def scenario(path):
        async with control_env(path) as env:
            source = source_of(env)
            target = source.write_target(env.entity_ids["SN1"])
            before = source.send_block(target, Decimal(1000))
            env.control.apply_version(version(**change))
            return before, source.send_block(target, Decimal(1000))

    assert go(tmp_path, scenario) == (None, reason)


def test_an_attached_that_does_not_fit_the_kind_is_warned_about_once(tmp_path, caplog):
    async def scenario(path):
        async with control_env(path) as env:
            env.control.apply_version(version(releases=released_limit("SN1", attached="door")))
            source = source_of(env)
            entity = env.entity_ids["SN1"]
            for _ in range(3):
                assert source.write_target(entity) is None
                assert source.block_reason(entity) == "output_not_released"

    with caplog.at_level(logging.WARNING, logger="confluxius.control"):
        go(tmp_path, scenario)
    messages = [r.getMessage() for r in caplog.records if r.name == "confluxius.control"]
    assert len(messages) == 1
    assert "inst-SN1" in messages[0] and "charge_limit" in messages[0]
    assert "attached_mismatch" in messages[0]


def test_a_locked_or_unnamed_output_is_no_warning(tmp_path, caplog):
    async def scenario(path):
        async with control_env(path, released=()) as env:
            source_of(env).block_reason(env.entity_ids["SN1"])

    with caplog.at_level(logging.WARNING, logger="confluxius.control"):
        go(tmp_path, scenario)
    assert [r for r in caplog.records if r.name == "confluxius.control"] == []


def test_the_target_carries_the_device_record_not_the_instance_name(tmp_path):
    async def scenario(path):
        async with control_env(path) as env:
            return source_of(env).write_target(env.entity_ids["SN1"])

    target = go(tmp_path, scenario)
    assert target.integration == "dev"  # the plugin id of the device record, not "inst-SN1"
