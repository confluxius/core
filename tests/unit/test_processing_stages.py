import time
from decimal import Decimal

import pytest

from confluxius.core.processing import (
    StageFailure,
    apply_invalid,
    apply_map,
    apply_normalize,
    apply_plausible,
    apply_scale,
    plain,
    reverse,
)


def test_invalid_hit_means_no_value():
    with pytest.raises(StageFailure) as caught:
        apply_invalid(Decimal(-32768), [-32768])
    assert caught.value.reason == "no_value"
    apply_invalid(Decimal(5), [-32768])  # no exception


def test_scale():
    assert apply_scale(Decimal(2345), {"divisor": 10}) == Decimal("234.5")
    assert apply_scale(Decimal(3), {"factor": 100, "offset": -1}) == 299


def test_scale_division_by_zero_is_arithmetic():
    with pytest.raises(StageFailure) as caught:
        apply_scale(Decimal(1), {"divisor": 0})
    assert caught.value.reason == "arithmetic"


def test_map():
    spec = {"values": {0: "off", 1: "on", "E": "error"}}
    assert apply_map(Decimal(1), spec) == "on"
    assert apply_map("E", spec) == "error"
    with pytest.raises(StageFailure) as caught:
        apply_map(Decimal(7), spec)
    assert caught.value.reason == "unmapped"


def test_plausible_limits_step_and_monotonic():
    apply_plausible(Decimal(10), {"min": 0, "max": 100}, None)
    with pytest.raises(StageFailure) as caught:
        apply_plausible(Decimal(101), {"min": 0, "max": 100}, None)
    assert caught.value.reason == "out_of_range"
    with pytest.raises(StageFailure) as caught:
        apply_plausible(Decimal(60), {"max_step": 50}, Decimal(5))
    assert caught.value.reason == "step_too_large"
    apply_plausible(Decimal(60), {"max_step": 50}, None)  # no comparison after a restart
    with pytest.raises(StageFailure) as caught:
        apply_plausible(Decimal(99), {"monotonic": True}, Decimal(100))
    assert caught.value.reason == "decreasing"


def test_normalize_units_sign_and_digits():
    assert apply_normalize(Decimal("1.5"), {"from_unit": "kW"}, "W") == 1500
    assert apply_normalize(Decimal(250), {"from_unit": "ct/kWh"}, "EUR/kWh") == Decimal("2.5")
    assert apply_normalize(Decimal(5), {"invert": True}, "W") == -5
    assert apply_normalize(Decimal("1.23456"), {"digits": 2}, "W") == Decimal("1.23")
    assert apply_normalize(Decimal("0.125"), {"digits": 2}, "W") == Decimal("0.12")


def test_plain_has_no_exponent_and_no_trailing_zeros():
    assert str(plain(Decimal("5E+3"))) == "5000"
    assert str(plain(Decimal("23.400"))) == "23.4"
    assert str(plain(Decimal("0.0"))) == "0"


def test_reverse_of_scale_and_normalize():
    stages = {"decode": {"type": "s16"}, "scale": {"divisor": 10}, "normalize": {"from_unit": "kW"}}
    # 1234.5 W -> 1.2345 kW -> raw 12.345 -> half even -> 12
    assert reverse(Decimal("1234.5"), stages, "register", {}, "W") == (12,)
    assert reverse(Decimal(-1), {"decode": {"type": "s16"}}, "register", {}, None) == (0xFFFF,)


def test_reverse_out_of_type_range():
    with pytest.raises(StageFailure) as caught:
        reverse(Decimal(70000), {"decode": {"type": "u16"}}, "register", {}, None)
    assert caught.value.reason == "out_of_range"


def test_huge_exponents_do_not_stall_or_escape():
    started = time.monotonic()
    assert str(plain(Decimal("1E+1000000"))) == "1E+1000000"
    assert plain(Decimal("-0E+500000")) == 0
    assert apply_normalize(Decimal("1E+100000"), {}, "W") == Decimal("1E+100000")
    with pytest.raises(StageFailure) as caught:
        apply_map(Decimal("1E+1000000"), {"values": {0: "off"}})
    assert caught.value.reason == "unmapped"
    assert time.monotonic() - started < 2


def test_reverse_nonfinite_and_overflow_are_out_of_range():
    for value in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(StageFailure) as caught:
            reverse(value, {"decode": {"type": "s16"}}, "register", {}, None)
        assert caught.value.reason == "out_of_range"
    for type_ in ("f32", "f64"):
        with pytest.raises(StageFailure) as caught:
            reverse(Decimal("1E+400"), {"decode": {"type": type_}}, "register", {}, None)
        assert caught.value.reason == "out_of_range"
    with pytest.raises(StageFailure) as caught:
        reverse(Decimal("1E+40"), {"decode": {"type": "u64"}}, "register", {}, None)
    assert caught.value.reason == "out_of_range"


def test_unit_factors_both_directions():
    assert apply_normalize(Decimal(1500), {"from_unit": "W"}, "kW") == Decimal("1.5")
    assert apply_normalize(Decimal("1.5"), {"from_unit": "kW"}, "W") == 1500
    assert apply_normalize(Decimal(2), {"from_unit": "kWh"}, "Wh") == 2000
    assert apply_normalize(Decimal(2000), {"from_unit": "Wh"}, "kWh") == 2
    assert apply_normalize(Decimal("0.25"), {"from_unit": "EUR/kWh"}, "ct/kWh") == 25
    assert apply_normalize(Decimal(25), {"from_unit": "ct/kWh"}, "EUR/kWh") == Decimal("0.25")
    assert apply_normalize(Decimal(7), {"from_unit": "W"}, "W") == 7


def test_map_string_key_and_decimal_value():
    spec = {"values": {"1": "on", "2.5": "half"}}
    assert apply_map(Decimal(1), spec) == "on"
    assert apply_map(Decimal("2.50"), spec) == "half"
    assert apply_map(True, {"values": {1: "yes"}}) == "yes"
