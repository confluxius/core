import time
from decimal import Decimal

import pytest

from confluxius.core.processing import FormulaError, StageFailure, parse_formula


@pytest.mark.parametrize(
    ("text", "values", "expected"),
    [
        ("a + b * 2", {"a": 1, "b": 3}, "7"),
        ("(a + b) * 2", {"a": 1, "b": 3}, "8"),
        ("-a / 4", {"a": 10}, "-2.5"),
        ("max(a, b, 0)", {"a": -1, "b": -2}, "0"),
        ("min(a, b)", {"a": -1, "b": -2}, "-2"),
        ("abs(a - b)", {"a": 1, "b": 3}, "2"),
        ("round(a / 3, 2)", {"a": 10}, "3.33"),
        ("1.5e3", {}, "1500"),
    ],
)
def test_formula_evaluates(text, values, expected):
    formula = parse_formula(text)
    result = formula.evaluate({k: Decimal(v) for k, v in values.items()})
    assert result == Decimal(expected)


def test_formula_names():
    assert parse_formula("ac_power * power_scale + 1").names == {"ac_power", "power_scale"}


@pytest.mark.parametrize(
    ("text", "position"),
    [("a +", 3), ("a + * b", 4), ("(a", 2), ("foo(a)", 0), ("a $ b", 2), ("round(a, b)", 9)],
)
def test_formula_syntax_errors_carry_the_position(text, position):
    with pytest.raises(FormulaError) as caught:
        parse_formula(text)
    assert caught.value.position == position


def test_formula_limits():
    with pytest.raises(FormulaError):
        parse_formula("a" + " + a" * 70)  # longer than 200 characters
    with pytest.raises(FormulaError):
        parse_formula("(" * 21 + "a" + ")" * 21)
    assert parse_formula("(" * 20 + "a" + ")" * 20).evaluate({"a": Decimal(1)}) == 1


@pytest.mark.parametrize(
    "text", ["min(a)", "abs(a, b)", "round(a)", "round(a, 11)", "round(a, 1.5)", "a b", "()"]
)
def test_formula_argument_errors(text):
    with pytest.raises(FormulaError):
        parse_formula(text)


def test_formula_division_by_zero_and_overflow_fail():
    for text, values in (("a / b", {"a": 1, "b": 0}), ("a * a", {"a": Decimal("1e600000")})):
        with pytest.raises(StageFailure) as caught:
            parse_formula(text).evaluate({k: Decimal(v) for k, v in values.items()})
        assert caught.value.reason == "formula_failed"


def test_formula_huge_intermediate_results_fail_fast():
    started = time.monotonic()
    for text in ("round(a, 10)", "a * a * a", "round(a * 10, 0)"):
        try:
            parse_formula(text).evaluate({"a": Decimal("1e500000")})
        except StageFailure as failure:
            assert failure.reason == "formula_failed"
    assert time.monotonic() - started < 1


def test_formula_missing_name_fails():
    with pytest.raises(StageFailure) as caught:
        parse_formula("a + b").evaluate({"a": Decimal(1)})
    assert caught.value.reason == "formula_failed"


def test_formula_never_uses_eval(monkeypatch):
    import builtins

    monkeypatch.setattr(builtins, "eval", None)
    assert parse_formula("a+1").evaluate({"a": Decimal(1)}) == 2
