from decimal import Decimal

import pytest

from confluxius.core.processing import StageFailure, decode

BIG = {"byte_order": "big", "word_order": "big"}


def test_path_decimal_too_many_digits():
    with pytest.raises(StageFailure) as caught:
        decode(Decimal("0." + "1" * 29), "path", {"type": "f64"}, BIG)
    assert caught.value.reason == "undecodable"


def test_path_decimal_at_digit_bound_is_accepted():
    value = Decimal("0." + "1" * 28)
    assert decode(value, "path", {"type": "f64"}, BIG) == value


def test_path_integer_with_trailing_zeros_is_not_counted_as_digits():
    assert decode(1000, "path", {"type": "u16"}, BIG) == 1000
    assert decode(Decimal("1E+27"), "path", {"type": "f64"}, BIG) == Decimal("1E+27")


def test_path_integer_with_29_significant_digits_is_undecodable():
    # a plain Decimal context would round this to 28 digits before the check
    with pytest.raises(StageFailure) as caught:
        decode(12345678901234567890123456789, "path", {"type": "f64"}, BIG)
    assert caught.value.reason == "undecodable"


def test_path_text_too_long():
    with pytest.raises(StageFailure) as caught:
        decode("x" * 257, "path", {"type": "string"}, BIG)
    assert caught.value.reason == "undecodable"


def test_path_text_at_length_bound_is_accepted():
    assert decode("x" * 256, "path", {"type": "string"}, BIG) == "x" * 256
