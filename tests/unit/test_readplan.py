import dataclasses
import logging
from pathlib import Path

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.readplan import DeviceSchedules, PlannedGroup, effective_schedules, plan_groups
from confluxius.core.schedule import Every, Schedule
from confluxius.plugin_api import ReadGroup
from confluxius.plugins.profiles import load_profile

EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "plugins"
    / "example_device"
    / "profiles"
    / "ex_1000.yaml"
)


@pytest.fixture
def ex_profile():
    profile, problems = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    assert problems == []
    return profile


def test_plan_adds_helpers_and_drops_unsupported(ex_profile):
    variant = ex_profile.variants["modbus"]
    groups = plan_groups(
        ex_profile,
        variant,
        [ReadGroup(name="main", points=("ac_power", "charge_limit"))],
        default_interval=30,
    )
    assert groups == [
        PlannedGroup(
            name="main",
            points=("ac_power", "charge_limit", "power_scale"),
            publish=frozenset({"ac_power", "charge_limit"}),
            interval_seconds=30,
            contiguous=False,
            schedules=frozenset({Schedule(Every(30.0))}),
        )
    ]


def test_plan_on_http_variant_drops_unsupported_points(ex_profile):
    groups = plan_groups(
        ex_profile,
        ex_profile.variants["http"],
        [ReadGroup(name="main", points=("ac_power", "charge_limit"), interval_seconds=5)],
        default_interval=30,
    )
    assert groups[0].points == ("ac_power", "power_scale")
    assert groups[0].publish == frozenset({"ac_power"})
    assert groups[0].interval_seconds == 5


def test_empty_group_is_dropped(ex_profile, caplog):
    with caplog.at_level(logging.WARNING):
        groups = plan_groups(
            ex_profile,
            ex_profile.variants["http"],
            [ReadGroup(name="w", points=("charge_limit",))],
            default_interval=30,
            instance="inst1",
        )
    assert groups == []
    assert "read group w of inst1 has no readable points" in caplog.text


def test_contiguous_flag_is_kept(ex_profile):
    groups = plan_groups(
        ex_profile,
        ex_profile.variants["modbus"],
        [ReadGroup(name="main", points=("charge_limit",), contiguous=True)],
        default_interval=30,
    )
    assert groups[0].contiguous is True
    assert groups[0].points == ("charge_limit",)


def test_unrequested_helper_with_an_entity_is_not_published(ex_profile):
    helper = ex_profile.points["power_scale"]
    entity = ex_profile.points["ac_power"].entity
    points = {**ex_profile.points, "power_scale": dataclasses.replace(helper, entity=entity)}
    profile = dataclasses.replace(ex_profile, points=points)
    groups = plan_groups(
        profile,
        profile.variants["modbus"],
        [ReadGroup(name="main", points=("ac_power",))],
        default_interval=30,
    )
    assert groups[0].points == ("ac_power", "power_scale")  # still read for the computation
    assert groups[0].publish == frozenset({"ac_power"})
    asked = plan_groups(
        profile,
        profile.variants["modbus"],
        [ReadGroup(name="main", points=("ac_power", "power_scale"))],
        default_interval=30,
    )
    assert asked[0].publish == frozenset({"ac_power", "power_scale"})  # requested: published


def every(seconds):
    return frozenset({Schedule(Every(float(seconds)))})


def test_own_entity_schedule_makes_exactly_one_extra_group(ex_profile):
    groups = plan_groups(
        ex_profile,
        ex_profile.variants["modbus"],
        [ReadGroup(name="main", points=("ac_power", "charge_limit", "power_scale"))],
        default_interval=30,
        entities={"charge_limit": every(3600), "power_scale": every(3600)},
    )
    assert [(g.name.split("~")[0], g.points, g.schedules) for g in groups] == [
        ("main", ("ac_power", "power_scale"), every(30)),
        ("main", ("charge_limit", "power_scale"), every(3600)),
    ]
    assert groups[0].name == "main"
    assert groups[1].name.startswith("main~") and len(groups[1].name) == len("main~") + 8
    assert groups[1].interval_seconds == 3600


def test_extra_group_name_is_stable(ex_profile):
    def names():
        return [
            g.name
            for g in plan_groups(
                ex_profile,
                ex_profile.variants["modbus"],
                [ReadGroup(name="main", points=("ac_power", "charge_limit"))],
                default_interval=30,
                entities={"charge_limit": every(60)},
            )
        ]

    first = names()
    assert names() == first


def test_device_entity_beats_integration_entity_beats_device_beats_integration():
    levels = {
        "device_entity": every(1),
        "entity": every(2),
        "device": every(3),
        "integration": every(4),
    }

    def resolve(without=()):
        chosen = {k: v for k, v in levels.items() if k not in without}
        device = DeviceSchedules(
            schedules=chosen.get("device"),
            entities={"a": chosen["device_entity"]} if "device_entity" in chosen else {},
        )
        return effective_schedules(
            "a",
            device=device,
            entities={"a": chosen["entity"]} if "entity" in chosen else {},
            integration=chosen.get("integration", frozenset()),
            group_interval=5,
            default_interval=6,
        )

    assert resolve() == every(1)
    assert resolve({"device_entity"}) == every(2)
    assert resolve({"device_entity", "entity"}) == every(3)
    assert resolve({"device_entity", "entity", "device"}) == every(4)
    assert resolve(set(levels)) == every(5)
    assert effective_schedules(
        "a",
        device=None,
        entities={},
        integration=frozenset(),
        group_interval=None,
        default_interval=6,
    ) == every(6)


def test_no_schedules_behaves_as_before(ex_profile):
    variant = ex_profile.variants["modbus"]
    group = [ReadGroup(name="main", points=("ac_power",), interval_seconds=7)]
    (planned,) = plan_groups(ex_profile, variant, group, default_interval=30)
    assert planned.schedules == every(7)
    assert planned.interval_seconds == 7
    (integration_wide,) = plan_groups(
        ex_profile, variant, group, default_interval=30, integration=every(90)
    )
    assert integration_wide.name == "main"
    assert integration_wide.schedules == every(90)


def test_contiguous_group_is_not_split_and_warns(ex_profile, caplog):
    caplog.set_level(logging.WARNING)
    groups = plan_groups(
        ex_profile,
        ex_profile.variants["modbus"],
        [ReadGroup(name="main", points=("ac_power", "charge_limit"), contiguous=True)],
        default_interval=30,
        entities={"charge_limit": every(60)},
    )
    assert [(g.name, g.schedules) for g in groups] == [("main", every(30))]
    assert caplog.text.count("schedule_ignored_contiguous") == 1


def test_unknown_point_in_entities_warns(ex_profile, caplog):
    caplog.set_level(logging.WARNING)
    plan_groups(
        ex_profile,
        ex_profile.variants["modbus"],
        [ReadGroup(name="main", points=("ac_power",))],
        default_interval=30,
        entities={"nope": every(60)},
        device=DeviceSchedules(schedules=None, entities={"nada": every(60)}),
    )
    assert caplog.text.count("schedule_unknown_point") == 2
