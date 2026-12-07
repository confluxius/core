from decimal import Decimal
from itertools import product

import pytest

from confluxius.core.commands import (
    RECOVERY_TRANSITIONS,
    TRANSITIONS,
    CommandState,
    Failed,
    InvalidTransition,
    WriteTarget,
    Written,
    judge,
    transition,
    validate_setpoint,
    within_tolerance,
)
from confluxius.plugin_api import EntityType, WritePoint

S = CommandState

ALLOWED = {
    (S.REQUESTED, S.VALIDATED),
    (S.REQUESTED, S.REJECTED),
    (S.VALIDATED, S.QUEUED),
    (S.QUEUED, S.SENT),
    (S.QUEUED, S.FAILED),
    (S.SENT, S.CONFIRMED),
    (S.SENT, S.PENDING_CONFIRMATION),
    (S.SENT, S.UNCONFIRMED),
    (S.SENT, S.FAILED),
    (S.PENDING_CONFIRMATION, S.CONFIRMED),
    (S.PENDING_CONFIRMATION, S.UNCONFIRMED),
    (S.PENDING_CONFIRMATION, S.FAILED),
}


def target(
    *, minimum=0, maximum=100, step=None, tolerance=0, entity_type=EntityType.NUMBER
) -> WriteTarget:
    return WriteTarget(
        entity_id="number.shelly_dimmer",
        integration="shelly",
        device_key="abc",
        entity_type=entity_type,
        write_point=WritePoint(
            point="brightness",
            minimum=Decimal(minimum),
            maximum=Decimal(maximum),
            step=None if step is None else Decimal(step),
            tolerance=Decimal(tolerance),
        ),
    )


@pytest.mark.parametrize(("old", "new"), list(product(CommandState, CommandState)))
def test_every_allowed_transition_passes_and_every_other_raises(old, new):
    if (old, new) in ALLOWED:
        assert transition(old, new) is new
    else:
        with pytest.raises(InvalidTransition):
            transition(old, new)


def test_table_matches_the_allowed_set():
    assert {(old, new) for old, news in TRANSITIONS.items() for new in news} == ALLOWED


def test_recovery_transitions_exist_only_with_the_flag():
    for old in (S.REQUESTED, S.VALIDATED, S.QUEUED):
        assert RECOVERY_TRANSITIONS[old] is S.FAILED
    for old in (S.SENT, S.PENDING_CONFIRMATION, S.UNCONFIRMED):
        assert RECOVERY_TRANSITIONS[old] is S.UNKNOWN
    with pytest.raises(InvalidTransition):
        transition(S.SENT, S.UNKNOWN)
    assert transition(S.SENT, S.UNKNOWN, recovery=True) is S.UNKNOWN
    assert transition(S.QUEUED, S.FAILED, recovery=True) is S.FAILED
    assert transition(S.UNCONFIRMED, S.UNKNOWN, recovery=True) is S.UNKNOWN
    with pytest.raises(InvalidTransition):
        transition(S.CONFIRMED, S.UNKNOWN, recovery=True)
    with pytest.raises(InvalidTransition):
        transition(S.SENT, S.FAILED, recovery=True)  # recovery knows only its own pairs


def test_validate_setpoint_codes():
    plain = target(step=1)
    assert validate_setpoint(Decimal("NaN"), plain) == "invalid_setpoint"
    assert validate_setpoint(Decimal("Infinity"), plain) == "invalid_setpoint"
    assert validate_setpoint(Decimal(101), plain) == "out_of_range"
    assert validate_setpoint(Decimal(-1), plain) == "out_of_range"
    assert validate_setpoint(Decimal("0.5"), plain) == "bad_step"
    assert validate_setpoint(Decimal(50), target(minimum=0, step=5)) is None
    assert validate_setpoint(Decimal(52), target(minimum=0, step=5)) == "bad_step"
    assert validate_setpoint(Decimal(7), target(minimum=2, step=5)) is None  # step from minimum
    assert validate_setpoint(Decimal("0.5"), target()) is None  # no step: any value in range


def test_a_switch_takes_only_zero_and_one():
    switch = target(maximum=1, entity_type=EntityType.SWITCH)  # no step
    assert validate_setpoint(Decimal("0.5"), switch) == "bad_step"
    assert validate_setpoint(Decimal(1), switch) is None
    assert validate_setpoint(Decimal(0), switch) is None
    assert validate_setpoint(Decimal(2), switch) == "out_of_range"


def test_huge_exponents_do_not_raise():
    assert validate_setpoint(Decimal("1E+999999"), target(step=1)) == "out_of_range"
    assert validate_setpoint(Decimal("1E-999999"), target(step=1)) == "bad_step"
    assert validate_setpoint(Decimal("-1E+999999"), target(step=1)) == "out_of_range"


def test_the_target_names_its_device_and_point():
    t = target()
    assert t.device == ("shelly", "abc")
    assert t.point == ("shelly", "abc", "brightness")


def test_within_tolerance_includes_the_boundary():
    assert within_tolerance(Decimal(48), Decimal(50), Decimal(2))
    assert not within_tolerance(Decimal(47), Decimal(50), Decimal(2))
    assert within_tolerance(Decimal(50), Decimal(50), Decimal(0))


def test_judge():
    wp = target(tolerance=1).write_point
    assert judge(Written(None), Decimal(50), wp) == (S.UNCONFIRMED, "no_readback", None)
    assert judge(Written(Decimal(50)), Decimal(50), wp) == (S.CONFIRMED, None, Decimal(50))
    assert judge(Written(Decimal(48)), Decimal(50), wp) == (
        S.PENDING_CONFIRMATION,
        None,
        Decimal(48),
    )
    assert judge(Failed("offline"), Decimal(50), wp) == (S.FAILED, "offline", None)
    exact = target(tolerance=2).write_point
    assert judge(Written(Decimal(48)), Decimal(50), exact)[0] is S.CONFIRMED


@pytest.mark.parametrize("readback", [None, Decimal(1), Decimal(0)])
def test_a_written_button_is_confirmed_without_a_readback(readback):
    wp = target(minimum=1, maximum=1, entity_type=EntityType.BUTTON).write_point
    verdict = judge(Written(readback), Decimal(1), wp, button=True)
    assert verdict == (S.CONFIRMED, None, None)


def test_a_refused_button_fails_with_its_reason():
    wp = target(minimum=1, maximum=1, entity_type=EntityType.BUTTON).write_point
    verdict = judge(Failed("value_rejected"), Decimal(1), wp, button=True)
    assert verdict == (S.FAILED, "value_rejected", None)


def test_more_digits_than_the_arithmetic_precision_are_not_rounded_into_a_step():
    assert (
        validate_setpoint(Decimal("50.0000000000000000000000000001"), target(step=1)) == "bad_step"
    )
    assert (
        validate_setpoint(Decimal("50.00000000000000000000000000000000001"), target(step=1))
        == "bad_step"
    )
    assert validate_setpoint(Decimal("50.000"), target(step=1)) is None
