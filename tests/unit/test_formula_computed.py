"""The formula language of computed values: sum, comparisons, if and missing inputs."""

from decimal import Decimal as D

import pytest

from confluxius.plugin_api.formula import FormulaError, parse_formula


def run(text, values, **kw):
    result = parse_formula(text, computed=True).evaluate_computed(
        {k: None if v is None else D(v) for k, v in values.items()},
        replacements={k: D(v) for k, v in kw.pop("repl", {}).items()},
        **kw,
    )
    return (None if result.value is None else str(result.value)), result.incomplete


@pytest.mark.parametrize(
    ("text", "values", "expected"),
    [
        ("(a + b) / 1000", {"a": "1250", "b": "980"}, "2.23"),
        ("sum(a)", {"a": "5"}, "5"),
        ("sum(a, b, c, d)", {"a": "1", "b": "2", "c": "3", "d": "4"}, "10"),
        ("max(a, 0)", {"a": "-300"}, "0"),
        ("max(-a, 0)", {"a": "-300"}, "300"),
        ("if(a > 50, a, 0)", {"a": "51"}, "51"),
        ("if(a > 50, a, 0)", {"a": "50"}, "0"),
        ("if(a >= 50, 1, 2)", {"a": "50"}, "1"),
        ("if(a <= 50, 1, 2)", {"a": "51"}, "2"),
        ("if(a < 50, 1, 2)", {"a": "49"}, "1"),
        ("if(a != 0, 1, 2)", {"a": "0"}, "2"),
        ("if(a == 0.0, 1, 2)", {"a": "0"}, "1"),
        ("if(a + 1 > b * 2, 1, 2)", {"a": "4", "b": "2"}, "1"),
        ("if(b != 0, a / b, 0)", {"a": "1", "b": "0"}, "0"),  # untaken branch not evaluated
    ],
)
def test_values(text, values, expected):
    value, incomplete = run(text, values)
    assert D(value) == D(expected) and not incomplete


@pytest.mark.parametrize(
    ("text", "values", "kw", "expected"),
    [
        ("a + b", {"a": "1", "b": None}, {}, (None, False)),
        ("a + b", {"a": "1"}, {}, (None, False)),  # a name without an entry is missing too
        ("a + b", {"a": "1", "b": None}, {"repl": {"b": "0"}}, ("1", True)),
        ("a + b", {"a": "1", "b": "2"}, {"repl": {"b": "9"}}, ("3", False)),
        ("a + b", {"a": None, "b": None}, {"repl": {"a": "0", "b": "0"}}, (None, False)),
        ("sum(a, b)", {"a": "7", "b": None}, {}, ("7", True)),
        ("sum(a, b * 1000)", {"a": "7", "b": None}, {}, ("7", True)),
        ("sum(a, b)", {"a": None, "b": None}, {}, (None, False)),
        ("sum(a, b) + c", {"a": None, "b": None, "c": "1"}, {}, (None, False)),
        ("sum(sum(a, b), c)", {"a": None, "b": None, "c": "1"}, {}, ("1", True)),
        ("sum(sum(a, b), c)", {"a": "2", "b": None, "c": "1"}, {}, ("3", True)),
        ("sum(a, b) + b", {"a": "1", "b": None}, {}, (None, False)),
        ("if(a > 0, a, b)", {"a": "1", "b": None}, {}, (None, False)),
        ("sum(a, b)", {"a": "7", "b": None}, {"strict": True}, (None, False)),
        ("sum(a, b)", {"a": "7", "b": "1"}, {"strict": True}, ("8", False)),
        ("a + b", {"a": "1", "b": None}, {"strict": True, "repl": {"b": "0"}}, (None, False)),
        ("a / b", {"a": "1", "b": "0"}, {}, (None, False)),
        ("sum(a / b, a)", {"a": "1", "b": "0"}, {}, (None, False)),  # an error is no 0
        ("if(a / b > 1, 1, 2)", {"a": "1", "b": "0"}, {}, (None, False)),
    ],
)
def test_missing_and_errors(text, values, kw, expected):
    value, incomplete = run(text, values, **kw)
    assert value == expected[0]
    if value is not None:
        assert incomplete is expected[1]


@pytest.mark.parametrize(
    "text",
    [
        "sum()",
        "a > 1",
        "if(a, 1, 2)",
        "if(a > 1, 2)",
        "if(a > 1, 2, 3, 4)",
        "1 + (a > 1)",
        "if(a > 1 > 0, 1, 2)",
        "a = 1",
        "if(a > 1, b < 2, 3)",
        "if((a > 1), 1, 2)",
        "Sum(a)",
        "a" + " + a" * 80,
        "if(" * 30 + "a > 1" + ", 1, 2)" * 30,
    ],
)
def test_invalid_computed_formulas(text):
    with pytest.raises(FormulaError):
        parse_formula(text, computed=True)


def test_the_names_of_all_branches_are_known():
    formula = parse_formula("if(a > b, sum(c, d), e)", computed=True)

    assert formula.names == frozenset("abcde")


@pytest.mark.parametrize("text", ["sum(a, b)", "if(a > 1, 1, 2)", "a < b"])
def test_profile_formulas_do_not_get_the_new_language(text):
    parse_formula("a + b")
    with pytest.raises(FormulaError):
        parse_formula(text)


@pytest.mark.parametrize("name", ["sum", "if"])
def test_a_profile_point_may_still_be_called_like_a_new_function(name):
    assert parse_formula(f"{name} * 2").evaluate({name: D(3)}) == D(6)


@pytest.mark.parametrize(
    "text",
    [
        "a * 1e100 * 1e100",
        "a / 1e100 / 1e100",
        "sum(a * 1e100 * 1e100, a)",
    ],
)
def test_a_result_of_absurd_size_is_no_result(text):
    assert run(text, {"a": "50000"}) == (None, False)


@pytest.mark.parametrize("text", ["a * 1e90", "a / 1e90", "a - a"])
def test_large_small_and_zero_results_remain(text):
    assert run(text, {"a": "5"})[0] is not None


def test_a_zero_with_an_absurd_exponent_is_a_plain_zero():
    assert run("a * 1e-100 * 1e-100", {"a": "0"}) == ("0", False)
