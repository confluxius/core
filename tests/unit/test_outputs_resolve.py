"""What a profile says about outputs is checked before the platform uses it (API 0.24)."""

from decimal import Decimal

import pytest

from confluxius.core.outputs import resolve_outputs
from confluxius.plugin_api import EntityType, OutputAction, OutputKind, WritePoint


def write(point, **extra):
    limits = {"minimum": Decimal(0), "maximum": Decimal(1)}
    return WritePoint(point=point, **{**limits, **extra})


def button(point, **extra):
    return write(point, minimum=Decimal(1), maximum=Decimal(1), **extra)


def resolve(*points, **types):
    return resolve_outputs({p.point: p for p in points}, types)


def test_a_point_without_output_is_its_own_output():
    points, findings = resolve(
        write("relay"), write("limit"), relay=EntityType.SWITCH, limit=EntityType.NUMBER
    )

    assert (points["relay"].output, points["relay"].kind) == ("relay", OutputKind.SWITCH)
    assert (points["limit"].output, points["limit"].kind) == ("limit", OutputKind.VALUE)
    assert findings == []


def test_only_the_output_fields_are_changed():
    given = write("limit", maximum=Decimal(100), step=Decimal(5), min_interval_seconds=7.0)

    points, _ = resolve(given, limit=EntityType.NUMBER)

    assert points == {
        "limit": write(
            "limit",
            maximum=Decimal(100),
            step=Decimal(5),
            min_interval_seconds=7.0,
            output="limit",
            kind=OutputKind.VALUE,
        )
    }


@pytest.mark.parametrize(("minimum", "maximum"), [(0, 1), (1, 2), (0, 0)])
def test_a_button_write_point_that_is_not_one_to_one_is_dropped(minimum, maximum):
    wrong = write("pulse", minimum=Decimal(minimum), maximum=Decimal(maximum))

    points, findings = resolve(wrong, button("up"), pulse=EntityType.BUTTON, up=EntityType.BUTTON)

    assert list(points) == ["up"]
    assert findings == ["button_limits"]


def test_a_dropped_button_does_not_count_for_its_output():
    wrong = write("a_stop", output="roller", kind=OutputKind.LIGHT, action=OutputAction.STOP)
    good = button("b_stop", output="roller", kind=OutputKind.ROLLER, action=OutputAction.STOP)

    points, findings = resolve(wrong, good, a_stop=EntityType.BUTTON, b_stop=EntityType.BUTTON)

    assert points == {"b_stop": good}
    assert findings == ["button_limits"]


def test_stop_is_only_taken_on_a_button():
    number = write("position", output="roller", action=OutputAction.STOP)
    stop = button("halt", output="roller", action=OutputAction.STOP)

    points, findings = resolve(number, stop, position=EntityType.NUMBER, halt=EntityType.BUTTON)

    assert points["position"].action is None
    assert points["halt"].action is OutputAction.STOP
    assert findings == ["stop_not_button"]


def test_a_second_stop_of_an_output_loses_the_action():
    # given in reverse order: the point name decides, not the order of the mapping
    stops = [button(name, output="roller", action=OutputAction.STOP) for name in ("c", "b", "a")]
    other = button("d", output="other", action=OutputAction.STOP)

    points, findings = resolve(*stops, other, **dict.fromkeys("abcd", EntityType.BUTTON))

    assert {name: p.action for name, p in points.items()} == {
        "a": OutputAction.STOP,
        "b": None,
        "c": None,
        "d": OutputAction.STOP,
    }
    assert findings == ["stop_twice"]


def test_points_of_one_output_with_different_kinds_are_split():
    points, findings = resolve(
        write("on", output="x", kind=OutputKind.LIGHT),
        write("position", output="x", kind=OutputKind.ROLLER),
        write("spare", output="x"),
        on=EntityType.SWITCH,
        position=EntityType.NUMBER,
        spare=EntityType.SWITCH,
    )

    assert {name: (p.output, p.kind) for name, p in points.items()} == {
        "on": ("on", OutputKind.LIGHT),
        "position": ("position", OutputKind.ROLLER),
        "spare": ("spare", OutputKind.SWITCH),
    }
    assert findings == ["output_kind_mixed"]


def test_a_split_off_point_whose_name_is_another_output_is_dropped():
    # on its own, "a" would share a key, and with it a release, with the output "a" of "c"
    points, findings = resolve(
        write("a", output="x", kind=OutputKind.LIGHT),
        write("b", output="x", kind=OutputKind.ROLLER),
        write("c", output="a", kind=OutputKind.SWITCH),
        a=EntityType.SWITCH,
        b=EntityType.NUMBER,
        c=EntityType.SWITCH,
    )

    assert {name: (p.output, p.kind) for name, p in points.items()} == {
        "b": ("b", OutputKind.ROLLER),
        "c": ("a", OutputKind.SWITCH),
    }
    assert findings == ["output_kind_mixed"]


def test_a_kind_named_by_one_point_holds_for_the_whole_output():
    points, findings = resolve(
        write("on", output="lamp"),
        write("level", output="lamp", kind=OutputKind.LIGHT, action=OutputAction.LEVEL),
        on=EntityType.SWITCH,
        level=EntityType.NUMBER,
    )

    assert {(p.output, p.kind) for p in points.values()} == {("lamp", OutputKind.LIGHT)}
    assert points["level"].action is OutputAction.LEVEL
    assert findings == []


@pytest.mark.parametrize(
    ("types", "kind"),
    [
        ((EntityType.NUMBER, EntityType.SWITCH), OutputKind.SWITCH),
        ((EntityType.NUMBER, EntityType.BUTTON), OutputKind.VALUE),
    ],
)
def test_an_output_without_a_kind_gets_the_default_of_its_points(types, kind):
    points, findings = resolve(
        button("a", output="x"), button("b", output="x"), a=types[0], b=types[1]
    )

    assert {(p.output, p.kind) for p in points.values()} == {("x", kind)}
    assert findings == []
