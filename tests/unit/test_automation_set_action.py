"""The automation action `set`: a number for an output of the kind value."""

from decimal import Decimal

import pytest

from confluxius.automation_adapters import OutputResolver
from confluxius.core.automation_rules import OutputAction, parse_rules
from confluxius.plugin_api import EntityType, OutputKind
from confluxius.plugin_api import OutputAction as Action


def rule(**body):
    action = {"device": "dev:SN1", "output": "charge_limit", "do": "set", **body}
    return [
        {
            "id": "setze",
            "name": "Setzen",
            "trigger": [{"time": {"at": "10:00"}}],
            "action": [{"output": action}],
        }
    ]


def reasons(raw):
    _, issues = parse_rules(raw)
    return [(issue.path, issue.params["reason"]) for issue in issues]


@pytest.mark.parametrize(("given", "wanted"), [(30, "30"), (0.1, "0.1"), (-2.5, "-2.5")])
def test_set_takes_a_number_and_keeps_its_digits(given, wanted):
    rules, issues = parse_rules(rule(value=given))

    assert issues == []
    assert rules[0].actions == (OutputAction("dev:SN1", "charge_limit", "set", Decimal(wanted)),)


@pytest.mark.parametrize(
    "extra",
    [{}, {"value": "x"}, {"value": True}, {"value": None}, {"value": [1]}, {"value": float("nan")}]
    + [{"value": float("inf")}],
)
def test_set_without_a_usable_number_is_invalid(extra):
    assert reasons(rule(**extra)) == [((0, "action", 0), "action_invalid")]


def test_position_still_takes_a_whole_number_only():
    raw = rule(do="position", value=0.5)

    assert reasons(raw) == [((0, "action", 0), "action_invalid")]
    assert parse_rules(rule(do="position", value=40))[0][0].actions[0].value == 40


def test_on_does_not_take_a_value():
    assert reasons(rule(do="on", value=1)) == [((0, "action", 0), "action_invalid")]


def setpoint(entity_type, kind, value=Decimal(30), do="set", action=None):
    return OutputResolver._setpoint(entity_type, action, kind, do, value)


def test_setpoint_of_set_is_the_number_on_a_number_of_a_value_output():
    assert setpoint(EntityType.NUMBER, OutputKind.VALUE) == Decimal(30)


@pytest.mark.parametrize(
    ("entity_type", "kind"),
    [
        (EntityType.SWITCH, OutputKind.SWITCH),
        (EntityType.SWITCH, OutputKind.VALUE),
        (EntityType.NUMBER, OutputKind.LIGHT),
        (EntityType.NUMBER, OutputKind.ROLLER),
        (EntityType.BUTTON, OutputKind.VALUE),
    ],
)
def test_set_gives_no_setpoint_elsewhere(entity_type, kind):
    assert setpoint(entity_type, kind, action=Action.STATE) is None


def test_position_and_level_behave_as_before():
    assert setpoint(EntityType.NUMBER, OutputKind.ROLLER, 40, "position") == Decimal(40)
    assert setpoint(EntityType.NUMBER, OutputKind.LIGHT, 40, "level") == Decimal(40)
    assert setpoint(EntityType.NUMBER, OutputKind.VALUE, 40, "position") is None
