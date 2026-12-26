"""The model of an automation and its check (Automationen 2a)."""

from datetime import time
from decimal import Decimal

import pytest

from confluxius.core.automation_rules import (
    All,
    AnyOf,
    Not,
    OutputAction,
    Rule,
    SunIs,
    SunTrigger,
    TimeBetween,
    TimeTrigger,
    ValueCond,
    ValueTrigger,
    parse_rules,
)


def rule(**over):
    base = {
        "id": "rollladen_abends",
        "name": "Rollladen abends schließen",
        "trigger": [{"sun": {"event": "sunset", "offset_minutes": 15}}],
        "action": [
            {"output": {"device": "shelly:abc", "output": "roller_0", "do": "position", "value": 0}}
        ],
    }
    base.update(over)
    return base


def reasons(raw):
    _, issues = parse_rules(raw)
    return [(issue.path, issue.params["reason"]) for issue in issues]


def test_a_full_rule_becomes_a_rule():
    raw = rule(
        enabled=True,
        min_interval_seconds=120,
        trigger=[
            {"sun": {"event": "sunset", "offset_minutes": 15}},
            {"time": {"at": "22:00", "days": ["mo", "di"]}},
            {"value": {"entity": "batterie_soc", "below": 20, "for_minutes": 5}},
        ],
        condition={
            "all": [
                {"value": {"entity": "bewoelkung", "above": 60}},
                {"time_between": {"from": "16:00", "to": "23:00"}},
                {"not": {"sun": {"is": "night"}}},
                {"any": [{"value": {"entity": "modus", "equals": "auto"}}]},
            ]
        },
    )

    rules, issues = parse_rules([raw])

    assert issues == []
    assert rules == [
        Rule(
            id="rollladen_abends",
            name="Rollladen abends schließen",
            enabled=True,
            min_interval_seconds=120,
            triggers=(
                SunTrigger("sunset", 15),
                TimeTrigger(time(22, 0), frozenset({0, 1})),
                ValueTrigger("batterie_soc", None, Decimal(20), None, 5),
            ),
            condition=All(
                (
                    ValueCond("bewoelkung", Decimal(60), None, None),
                    TimeBetween(time(16, 0), time(23, 0)),
                    Not(SunIs(True)),
                    AnyOf((ValueCond("modus", None, None, "auto"),)),
                )
            ),
            actions=(OutputAction("shelly:abc", "roller_0", "position", 0),),
        )
    ]


def test_defaults():
    rules, issues = parse_rules([rule()])
    assert issues == []
    assert (rules[0].enabled, rules[0].min_interval_seconds, rules[0].condition) == (True, 60, None)
    assert rules[0].triggers == (SunTrigger("sunset", 15),)


def test_empty_and_missing_sections_are_valid():
    assert parse_rules([]) == ([], [])
    assert parse_rules(None) == ([], [])


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("text", "not_a_list"),
        ([42], "not_a_mapping"),
        ([rule(extra=1)], "unknown_key"),
        ([rule(id="Gross")], "id_invalid"),
        ([rule(id="")], "id_invalid"),
        ([rule(id="a" * 65)], "id_invalid"),
        ([rule(name="")], "name_invalid"),
        ([rule(name="x" * 81)], "name_invalid"),
        ([rule(min_interval_seconds=9)], "min_interval_invalid"),
        ([rule(min_interval_seconds=86401)], "min_interval_invalid"),
        ([rule(min_interval_seconds=True)], "min_interval_invalid"),
        ([rule(trigger=[])], "no_trigger"),
        ([rule(trigger=[{"time": {"at": "22:00"}}] * 11)], "too_many_triggers"),
        ([rule(action=[])], "no_action"),
        (
            [rule(action=[{"output": {"device": "d", "output": "o", "do": "on"}}] * 11)],
            "too_many_actions",
        ),
    ],
)
def test_the_form_of_a_rule(raw, reason):
    assert reason in [r for _, r in reasons(raw)]


def test_duplicate_ids_name_the_second_one():
    assert reasons([rule(), rule()]) == [((1, "id"), "id_duplicate")]


def test_more_than_a_hundred_rules():
    many = [rule(id=f"r{i}") for i in range(101)]
    assert "too_many_rules" in [r for _, r in reasons(many)]
    assert reasons(many[:100]) == []


@pytest.mark.parametrize(
    "trigger",
    [
        {"sun": {"event": "noon"}},
        {"sun": {"event": "sunset", "offset_minutes": 181}},
        {"sun": {"event": "sunset", "offset_minutes": -181}},
        {"time": {"at": "25:00"}},
        {"time": {"at": "7:5"}},
        {"time": {"at": "22:00", "days": ["xx"]}},
        {"time": {"at": "22:00", "days": []}},
        {"time": {"at": "22:00", "days": "mo"}},
        {"time": {"at": "22:00", "days": [["mo", "di"]]}},
        {"time": {"at": "22:00", "days": [{"mo": True}]}},
        {"value": {"entity": "a"}},
        {"value": {"entity": "a", "above": 1, "below": 2}},
        {"value": {"entity": "a", "above": "viel"}},
        {"value": {"entity": "a", "above": 1, "for_minutes": 1441}},
        {"value": {"entity": "a", "above": 1, "for_minutes": -1}},
        {"value": {"above": 1}},
        {"unknown": {}},
        {"sun": {"event": "sunset"}, "time": {"at": "22:00"}},
    ],
)
def test_wrong_triggers(trigger):
    assert "trigger_invalid" in [r for _, r in reasons([rule(trigger=[trigger])])]


def test_a_trigger_names_its_place():
    got = reasons([rule(trigger=[{"sun": {"event": "sunset"}}, {"time": {"at": "25:00"}}])])
    assert got == [((0, "trigger", 1), "trigger_invalid")]


@pytest.mark.parametrize(
    "condition",
    [
        {"value": {"entity": "a"}},
        {"time_between": {"from": "16:00"}},
        {"sun": {"is": "dusk"}},
        {"all": "no"},
        {"all": []},
        {"not": []},
        {"all": [{"value": {"entity": "a", "above": 1}}], "any": []},
        {"value": {"entity": "a", "above": 1, "for_minutes": 2}},
    ],
)
def test_wrong_conditions(condition):
    assert "condition_invalid" in [r for _, r in reasons([rule(condition=condition)])]


def leaf():
    return {"value": {"entity": "a", "above": 1}}


def nested(depth):
    node = leaf()
    for _ in range(depth - 1):
        node = {"all": [node]}
    return node


def test_the_depth_of_a_condition_is_at_most_five():
    assert reasons([rule(condition=nested(5))]) == []
    assert "condition_too_deep" in [r for _, r in reasons([rule(condition=nested(6))])]


@pytest.mark.parametrize(
    "action",
    [
        {"output": {"device": "d", "output": "o", "do": "bounce"}},
        {"output": {"device": "d", "output": "o", "do": "position"}},
        {"output": {"device": "d", "output": "o", "do": "level", "value": 101}},
        {"output": {"device": "d", "output": "o", "do": "level", "value": -1}},
        {"output": {"device": "d", "output": "o", "do": "level", "value": 1.5}},
        {"output": {"device": "d", "output": "o", "do": "on", "value": 1}},
        {"output": {"device": "", "output": "o", "do": "on"}},
        {"output": {"device": "d", "do": "on"}},
        {"call": {"url": "http://x"}},
    ],
)
def test_wrong_actions(action):
    assert "action_invalid" in [r for _, r in reasons([rule(action=[action])])]


@pytest.mark.parametrize("do", ["on", "off", "pulse", "up", "down", "stop"])
def test_actions_without_a_value(do):
    rules, issues = parse_rules(
        [rule(action=[{"output": {"device": "d", "output": "o", "do": do}}])]
    )
    assert issues == []
    assert rules[0].actions == (OutputAction("d", "o", do, None),)


def test_value_triggers_with_text_and_for_minutes():
    rules, issues = parse_rules(
        [rule(trigger=[{"value": {"entity": "modus", "equals": "auto", "for_minutes": 0}}])]
    )
    assert issues == []
    assert rules[0].triggers == (ValueTrigger("modus", None, None, "auto", 0),)


def test_uses_local_time_tells_whether_a_rule_depends_on_the_time_zone():
    from confluxius.core.automation_rules import uses_local_time

    def rules_of(trigger, condition=None):
        raw = {
            "id": "r",
            "name": "r",
            "trigger": [trigger],
            "action": [{"output": {"device": "d", "output": "o", "do": "on"}}],
        }
        if condition:
            raw["condition"] = condition
        parsed, issues = parse_rules([raw])
        assert not issues
        return parsed

    assert uses_local_time(rules_of({"time": {"at": "22:00"}})) is True
    assert (
        uses_local_time(
            rules_of(
                {"sun": {"event": "sunset"}}, {"time_between": {"from": "20:00", "to": "06:00"}}
            )
        )
        is True
    )
    assert uses_local_time(rules_of({"sun": {"event": "sunset"}})) is False
