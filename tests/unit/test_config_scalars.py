"""Which plain YAML scalars become numbers: the YAML 1.1 forms without base 60, ASCII
digits only. Pins the behaviour of the loader's own int and float resolvers."""

import datetime
import math

import pytest

from confluxius.config.loader import load_yaml

CASES = [
    ("0", 0),
    ("7", 7),
    ("-7", -7),
    ("+7", 7),
    ("1_000", 1000),
    ("012", 10),
    ("0o12", "0o12"),
    ("0b101", 5),
    ("-0b1_01", -5),
    ("0x1F", 31),
    ("+0x_a", 10),
    ("0b2", "0b2"),
    ("08", "08"),
    ("0x", "0x"),
    ("1:30", "1:30"),
    ("23:00", "23:00"),
    ("03:30", "03:30"),
    ("190:20:30", "190:20:30"),
    ("1.5", 1.5),
    ("-1.5", -1.5),
    ("+1.", 1.0),
    ("1e5", "1e5"),
    ("1.0e5", "1.0e5"),
    ("1.0e+5", 100000.0),
    ("1.0E-5", 1e-05),
    ("1_0.5_", 10.5),
    (".5", 0.5),
    (".5e+3", 500.0),
    ("-.5", "-.5"),
    (".inf", math.inf),
    ("-.Inf", -math.inf),
    ("+.INF", math.inf),
    ("-.nan", "-.nan"),
    ("1.2.3", "1.2.3"),
    ("٣", "٣"),
    ("３", "３"),
    ("1٣", "1٣"),
    ("٣.5", "٣.5"),
    ("1.٣", "1.٣"),
    ("0x٣", "0x٣"),
    ("_1", "_1"),
    ("1__", 1),
    ("-x", "-x"),
    ("+x", "+x"),
    (".", "."),
    ("e5", "e5"),
    ("1e", "1e"),
    ("0.", 0.0),
    ("1:2.5", "1:2.5"),
    ("true", True),
    ("null", None),
    ("~", None),
    ("2024-01-02", datetime.date(2024, 1, 2)),
]


def load_scalar(tmp_path, text):
    path = tmp_path / "x.yaml"
    path.write_text(f"v: {text}\n", encoding="utf-8")
    return load_yaml(path).data["v"]


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_plain_scalar_resolves(tmp_path, text, expected):
    value = load_scalar(tmp_path, text)
    assert type(value) is type(expected)
    assert value == expected


@pytest.mark.parametrize("text", [".nan", ".NaN", ".NAN"])
def test_nan_forms_are_floats(tmp_path, text):
    value = load_scalar(tmp_path, text)
    assert isinstance(value, float)
    assert math.isnan(value)
