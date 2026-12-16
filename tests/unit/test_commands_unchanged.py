from decimal import Decimal

from confluxius.core.commands import CommandState, WriteTarget, Written, judge, validate_setpoint
from confluxius.plugin_api import EntityType, WritePoint, WriteResult


def target(values=()):
    return WriteTarget(
        entity_id="number.x",
        integration="modbus",
        device_key="abc",
        entity_type=EntityType.NUMBER,
        write_point=WritePoint(
            point="mode", minimum=Decimal(0), maximum=Decimal(3), step=Decimal(1), values=values
        ),
    )


def test_unchanged_is_confirmed_with_reason():
    point = target().write_point
    result = Written(Decimal(2), unchanged=True)
    assert judge(result, Decimal(2), point) == (CommandState.CONFIRMED, "unchanged", Decimal(2))
    assert judge(Written(None, unchanged=True), Decimal(2), point) == (
        CommandState.CONFIRMED,
        "unchanged",
        None,
    )


def test_written_is_not_unchanged_by_default():
    assert Written(Decimal(1)).unchanged is False
    assert WriteResult().unchanged is False
    assert WriteResult(Decimal(1), unchanged=True).unchanged is True


def test_value_outside_values_is_refused():
    allowed = target(values=(Decimal(0), Decimal(1), Decimal(3)))
    assert validate_setpoint(Decimal(2), allowed) == "bad_value"
    assert validate_setpoint(Decimal(3), allowed) is None


def test_no_values_means_every_step():
    assert validate_setpoint(Decimal(2), target()) is None
