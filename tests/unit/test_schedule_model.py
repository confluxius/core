from datetime import time
from decimal import Decimal

import pytest

from confluxius.core.schedule import (
    At,
    EntityIs,
    Every,
    Schedule,
    SunEvent,
    SunUp,
    Window,
    parse_duration,
    parse_schedules,
)


def test_every_text_and_number_are_the_same_schedule():
    a, issues_a = parse_schedules([{"every": "1h"}], ())
    b, issues_b = parse_schedules([{"every": 3600}], ())
    assert issues_a == issues_b == []
    assert a == b == frozenset({Schedule(Every(3600.0))})


def test_condition_order_does_not_matter():
    w = {"window": {"from": "06:00", "to": "22:00"}}
    s = {"sun": "up"}
    assert (
        parse_schedules([{"every": 60, "when": [w, s]}], ())[0]
        == parse_schedules([{"every": 60, "when": [s, w]}], ())[0]
    )


@pytest.mark.parametrize(
    ("raw", "code", "where"),
    [
        ({"every": 0}, "duration_invalid", ("every",)),
        ({"every": "5x"}, "duration_invalid", ("every",)),
        ({"every": 86401}, "duration_invalid", ("every",)),
        ({"every": True}, "duration_invalid", ("every",)),
        ({"at": "25:00"}, "time_invalid", ("at",)),
        ({"at": ["06:00", "7"]}, "time_invalid", ("at", 1)),
        ({"at": []}, "time_invalid", ("at",)),
        ({"sun": "sunrise", "offset_minutes": 1e9}, "offset_invalid", ("offset_minutes",)),
        ({"sun": "sunrise", "fallback_at": "x"}, "time_invalid", ("fallback_at",)),
        ({"sun": "noon"}, "condition_invalid", ("sun",)),
        ({"every": 60, "at": "06:00"}, "schedule_trigger", ()),
        ({}, "schedule_trigger", ()),
        (
            {"every": 60, "when": [{"window": {"from": "06:00", "to": "06:00"}}]},
            "window_empty",
            ("when", 0, "window"),
        ),
        ({"every": 60, "when": [{"moon": "up"}]}, "condition_invalid", ("when", 0)),
        (
            {"every": 60, "when": [{"entity": "x:y:z", "above": "a"}]},
            "condition_invalid",
            ("when", 0, "above"),
        ),
        ({"every": 60, "when": "sun"}, "wrong_type", ("when",)),
        ({"every": 60, "colour": "red"}, "condition_invalid", ("colour",)),
        ({"every": 60, "catch_up": True}, "condition_invalid", ("catch_up",)),
        ({"at": 360}, "time_invalid", ("at",)),  # what YAML makes of an unquoted 6:00
        ({"at": "06:00", "catch_up": "yes"}, "wrong_type", ("catch_up",)),
        ({"sun": "sunrise", "offset_minutes": "10"}, "offset_invalid", ("offset_minutes",)),
        ({"every": 60, "when": ["sun"]}, "condition_invalid", ("when", 0)),
        ({"every": 60, "when": [{"sun": "noon"}]}, "condition_invalid", ("when", 0, "sun")),
        (
            {"every": 60, "when": [{"window": "06:00-22:00"}]},
            "condition_invalid",
            ("when", 0, "window"),
        ),
        (
            {"every": 60, "when": [{"window": {"from": "06:00"}}]},
            "condition_invalid",
            ("when", 0, "window"),
        ),
        (
            {"every": 60, "when": [{"window": {"from": 360, "to": "22:00"}}]},
            "time_invalid",
            ("when", 0, "window", "from"),
        ),
        (
            {"every": 60, "when": [{"window": {"from": "06:00", "to": "24:00"}}]},
            "time_invalid",
            ("when", 0, "window", "to"),
        ),
        (
            {"every": 60, "when": [{"entity": "x:y", "is": 1}]},
            "condition_invalid",
            ("when", 0, "entity"),
        ),
        ({"every": 60, "when": [{"entity": "x:y:z"}]}, "condition_invalid", ("when", 0)),
        (
            {"every": 60, "when": [{"entity": "x:y:z", "is": 1, "in": [1]}]},
            "condition_invalid",
            ("when", 0),
        ),
        ({"every": 60, "when": [{"entity": "x:y:z", "like": 1}]}, "condition_invalid", ("when", 0)),
        (
            {"every": 60, "when": [{"entity": "x:y:z", "above": True}]},
            "condition_invalid",
            ("when", 0, "above"),
        ),
        (
            {"every": 60, "when": [{"entity": "x:y:z", "is": None}]},
            "condition_invalid",
            ("when", 0, "is"),
        ),
        (
            {"every": 60, "when": [{"entity": "x:y:z", "in": "on"}]},
            "condition_invalid",
            ("when", 0, "in"),
        ),
        (
            {"every": 60, "when": [{"entity": "x:y:z", "in": []}]},
            "condition_invalid",
            ("when", 0, "in"),
        ),
        (
            {"every": 60, "when": [{"entity": "x:y:z", "in": ["on", None]}]},
            "condition_invalid",
            ("when", 0, "in"),
        ),
    ],
)
def test_hostile_schedules_give_issues_not_exceptions(raw, code, where):
    _, issues = parse_schedules([raw], ("integrations", 0, "schedules"))
    assert [(i.path, i.code) for i in issues] == [
        (("integrations", 0, "schedules", 0, *where), code)
    ]


@pytest.mark.parametrize("raw", [None, "every", 5, {"every": 60}])
def test_schedules_must_be_a_list_of_mappings(raw):
    _, issues = parse_schedules(raw, ("s",))
    assert [i.code for i in issues] == ["wrong_type"]


def test_too_many_schedules_and_conditions():
    _, issues = parse_schedules([{"every": 60}] * 17, ("s",))
    assert [i.code for i in issues] == ["too_many"]
    _, issues = parse_schedules([{"every": 60, "when": [{"sun": "up"}] * 17}], ("s",))
    assert [i.code for i in issues] == ["too_many"]
    _, issues = parse_schedules([{"every": 60}] * 10000, ("s",))
    assert [i.code for i in issues] == ["too_many"]


def test_empty_when_is_no_condition():
    assert parse_schedules([{"every": 60, "when": []}], ())[0] == frozenset({Schedule(Every(60.0))})


def test_sun_condition_offsets_and_entity_operators_parse():
    sets, issues = parse_schedules(
        [
            {
                "at": ["14:05", "06:00"],
                "catch_up": True,
                "when": [
                    {"sun": "up", "after_sunrise_minutes": 30},
                    {"entity": "shelly:abc:power", "in": ["on", "idle"]},
                ],
            }
        ],
        (),
    )
    assert issues == []
    (schedule,) = sets
    assert schedule.trigger == At((time(6, 0), time(14, 5)), catch_up=True)
    assert SunUp(True, 30.0, 0.0) in schedule.when
    assert EntityIs("shelly:abc:power", "in", ("idle", "on")) in schedule.when


def test_sun_event_window_and_numeric_entity_parse():
    sets, issues = parse_schedules(
        [
            {
                "sun": "sunset",
                "offset_minutes": -15,
                "fallback_at": "21:00",
                "when": [
                    {"window": {"from": "22:00", "to": "06:00"}},
                    {"entity": "a:b:c", "above": 1.5},
                    {"entity": "a:b:d", "is": 3},
                    {"sun": "down"},
                ],
            }
        ],
        (),
    )
    assert issues == []
    (schedule,) = sets
    assert schedule.trigger == SunEvent("sunset", -15.0, time(21, 0))
    assert Window(time(22, 0), time(6, 0)) in schedule.when
    assert EntityIs("a:b:c", "above", Decimal("1.5")) in schedule.when
    assert EntityIs("a:b:d", "is", Decimal(3)) in schedule.when
    assert SunUp(False) in schedule.when


@pytest.mark.parametrize(
    ("raw", "seconds"),
    [(10, 10.0), (1.5, 1.5), ("10s", 10.0), ("5m", 300.0), ("1h", 3600.0), ("2.5m", 150.0)],
)
def test_parse_duration(raw, seconds):
    assert parse_duration(raw) == seconds


@pytest.mark.parametrize("raw", ["", "h", "5 m", "-5s", "1e400", float("nan"), None, [], "1d"])
def test_parse_duration_rejects(raw):
    assert parse_duration(raw) is None


@pytest.mark.parametrize(
    "raw",
    [
        {"every": 10**400},
        {"sun": "sunrise", "offset_minutes": 10**400},
        {"every": 10, "when": [{"sun": "up", "after_sunrise_minutes": -(10**400)}]},
        {"every": 10, "when": [{"sun": "up", "before_sunset_minutes": 10**400}]},
    ],
)
def test_huge_integers_are_issues_not_exceptions(raw):
    found, issues = parse_schedules([raw], ("integrations", 0, "schedules"))
    assert found == frozenset()
    assert len(issues) == 1 and issues[0].path[:3] == ("integrations", 0, "schedules")
