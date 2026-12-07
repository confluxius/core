"""Conditions are evaluated with three values (Automationen 2a)."""

from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from confluxius.core.automation_eval import evaluate
from confluxius.core.automation_rules import (
    All,
    AnyOf,
    Not,
    SunIs,
    TimeBetween,
    ValueCond,
)

ZONE = ZoneInfo("Europe/Berlin")


class Ctx:
    def __init__(self, values=None, now=None, night=None):
        self.values = values or {}
        self.now = now or datetime(2026, 11, 29, 12, 0, tzinfo=ZONE)
        self.night = night

    def value(self, entity_id):
        return self.values.get(entity_id)

    def local_now(self):
        return self.now

    def is_night(self):
        return self.night


def above(entity, limit):
    return ValueCond(entity, Decimal(limit), None, None)


T = above("a", 1)  # true with a = 5
F = above("b", 100)  # false with b = 5
U = above("missing", 1)  # unknown
CTX = Ctx({"a": Decimal(5), "b": Decimal(5)})


def test_no_condition_is_true():
    assert evaluate(None, CTX) is True


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ((T, T), True),
        ((T, F), False),
        ((F, U), False),
        ((T, U), None),
        ((U, U), None),
        ((F, F), False),
    ],
)
def test_all(items, expected):
    assert evaluate(All(items), CTX) is expected


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ((T, F), True),
        ((T, U), True),
        ((F, U), None),
        ((F, F), False),
        ((U, U), None),
    ],
)
def test_any(items, expected):
    assert evaluate(AnyOf(items), CTX) is expected


@pytest.mark.parametrize(("item", "expected"), [(T, False), (F, True), (U, None)])
def test_not(item, expected):
    assert evaluate(Not(item), CTX) is expected


def test_value_comparisons():
    ctx = Ctx({"a": Decimal(5), "text": "auto"})
    assert evaluate(ValueCond("a", Decimal(4), None, None), ctx) is True
    assert evaluate(ValueCond("a", Decimal(5), None, None), ctx) is False  # above is strict
    assert evaluate(ValueCond("a", None, Decimal(6), None), ctx) is True
    assert evaluate(ValueCond("a", None, Decimal(5), None), ctx) is False  # below is strict
    assert evaluate(ValueCond("a", None, None, Decimal(5)), ctx) is True
    assert evaluate(ValueCond("a", None, None, Decimal(6)), ctx) is False
    assert evaluate(ValueCond("text", None, None, "auto"), ctx) is True
    assert evaluate(ValueCond("text", None, None, "hand"), ctx) is False


def test_a_number_against_a_text_threshold_and_back_is_false_not_an_error():
    ctx = Ctx({"a": Decimal(5), "text": "auto"})
    assert evaluate(ValueCond("a", None, None, "5"), ctx) is None
    assert evaluate(ValueCond("text", Decimal(1), None, None), ctx) is None


def test_a_missing_value_is_unknown():
    assert evaluate(above("missing", 1), CTX) is None


def at(hour, minute=0):
    return Ctx(now=datetime(2026, 11, 29, hour, minute, tzinfo=ZONE))


def test_time_between_within_a_day():
    window = TimeBetween(time(8, 0), time(18, 0))
    assert evaluate(window, at(8, 0)) is True
    assert evaluate(window, at(12)) is True
    assert evaluate(window, at(18, 0)) is False  # the end is not part of it
    assert evaluate(window, at(7, 59)) is False


def test_time_between_over_midnight():
    window = TimeBetween(time(22, 0), time(6, 0))
    assert evaluate(window, at(23, 30)) is True
    assert evaluate(window, at(2)) is True
    assert evaluate(window, at(12)) is False
    assert evaluate(window, at(6, 0)) is False
    assert evaluate(window, at(22, 0)) is True


def test_time_between_equal_bounds_is_all_day():
    window = TimeBetween(time(7, 0), time(7, 0))
    assert evaluate(window, at(3)) is True
    assert evaluate(window, at(7)) is True


def test_sun_is():
    assert evaluate(SunIs(True), Ctx(night=True)) is True
    assert evaluate(SunIs(True), Ctx(night=False)) is False
    assert evaluate(SunIs(False), Ctx(night=False)) is True
    assert evaluate(SunIs(False), Ctx(night=True)) is False


def test_sun_is_unknown_without_a_location():
    assert evaluate(SunIs(True), Ctx(night=None)) is None
    assert evaluate(All((SunIs(True), F)), Ctx(night=None, values={"b": Decimal(5)})) is False


def test_a_nested_tree():
    tree = All((T, AnyOf((F, Not(U))), Not(F)))
    assert evaluate(tree, CTX) is None  # AnyOf(False, Not(unknown)) is unknown
    tree = All((T, AnyOf((F, Not(F))), Not(F)))
    assert evaluate(tree, CTX) is True


def test_a_text_threshold_against_a_number_is_unknown_so_not_cannot_run_an_action():
    ctx = Ctx({"a": Decimal(5)})
    assert evaluate(ValueCond("a", None, None, "auto"), ctx) is None
    assert evaluate(Not(ValueCond("a", None, None, "auto")), ctx) is None
