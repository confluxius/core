from decimal import Decimal

import pytest

from confluxius.core.processing.decode import decode
from confluxius.core.processing.encode import NotRepresentable, encode, representable
from confluxius.core.processing.stages import apply_scale

REG = "register"


def test_u16_with_factor():
    stages = {"decode": {"type": "u16"}, "scale": {"factor": "0.1"}}
    assert encode(Decimal(50), stages, REG, {}) == (500,)


def test_decimal_factor_is_exact():
    stages = {"decode": {"type": "u16"}, "scale": {"factor": "0.1"}}
    assert encode(Decimal("0.3"), stages, REG, {}) == (3,)


def test_offset_is_reversed():
    stages = {"decode": {"type": "s16"}, "scale": {"factor": "1", "offset": "-40"}}
    assert encode(Decimal(20), stages, REG, {}) == (60,)


def test_divisor_is_reversed():
    stages = {"decode": {"type": "u16"}, "scale": {"divisor": "10"}}
    assert encode(Decimal(5), stages, REG, {}) == (50,)


def test_s32_negative_little_word_order():
    stages = {"decode": {"type": "s32", "word_order": "little"}}
    assert encode(Decimal(-2), stages, REG, {}) == (0xFFFE, 0xFFFF)


def test_word_order_from_defaults():
    stages = {"decode": {"type": "u32"}}
    result = encode(Decimal(1), stages, REG, {"word_order": "little"})
    assert result == (1, 0)


def test_single_bit_is_a_bool():
    stages = {"decode": {"type": "bool"}}
    assert encode(Decimal(1), stages, REG, {}) is True
    assert encode(Decimal(0), stages, REG, {}) is False


def test_single_bit_rejects_other_numbers():
    with pytest.raises(NotRepresentable):
        encode(Decimal(2), {"decode": {"type": "bool"}}, REG, {})


@pytest.mark.parametrize("value", ["0.05", "65536", "-1"])
def test_not_representable_u16(value):
    stages = {"decode": {"type": "u16"}, "scale": {"factor": "0.1"}}
    with pytest.raises(NotRepresentable):
        encode(Decimal(value), stages, REG, {})


@pytest.mark.parametrize("kind", ["f32", "f64", "string"])
def test_floats_and_texts_are_refused(kind):
    with pytest.raises(NotRepresentable):
        encode(Decimal(1), {"decode": {"type": kind}}, REG, {})


def test_representable():
    stages = {"decode": {"type": "u16"}, "scale": {"factor": "0.1"}}
    assert representable(Decimal("1.5"), stages, REG, {})
    assert not representable(Decimal("1.55"), stages, REG, {})


@pytest.mark.parametrize("kind", ["u16", "s16", "u32", "s32"])
@pytest.mark.parametrize("factor", ["0.1", "10"])
@pytest.mark.parametrize("byte_order", ["big", "little"])
@pytest.mark.parametrize("word_order", ["big", "little"])
def test_round_trip_holds_for_every_written_value(kind, factor, byte_order, word_order):
    spec = {"type": kind, "byte_order": byte_order, "word_order": word_order}
    stages = {"decode": spec, "scale": {"factor": factor}}
    candidates = [Decimal(n) * Decimal(factor) for n in (0, 1, 7, 255, 1000, -1, -300, 32767)]
    encoded = 0
    for value in candidates:
        if not representable(value, stages, REG, {}):
            continue
        words = encode(value, stages, REG, {})
        assert apply_scale(decode(words, REG, spec, {}), stages["scale"]) == value
        encoded += 1
    assert encoded >= 4


def test_normalize_that_changes_the_value_is_refused():
    stages = {"decode": {"type": "s16"}, "normalize": {"invert": True}}
    with pytest.raises(NotRepresentable):
        encode(Decimal(1), stages, REG, {})


@pytest.mark.parametrize(
    "stage",
    [
        {"normalize": {"digits": 0}},
        {"normalize": {"invert": True}},
        {"combine": {"with": "x"}},
        {"formula": {"expression": "a"}},
        {"map": {"values": {"0": "off"}}},
        {"postprocess": {"name": "p"}},
    ],
)
def test_other_value_changing_stages_are_refused(stage):
    stages = {"decode": {"type": "u16"}, "scale": {"factor": "0.1"}, **stage}
    with pytest.raises(NotRepresentable):
        encode(Decimal("0.3"), stages, REG, {})


def test_plausible_is_allowed():
    stages = {"decode": {"type": "u16"}, "plausible": {"min": 0, "max": 10}}
    assert encode(Decimal(3), stages, REG, {}) == (3,)


def test_invalid_marker_is_not_a_setpoint():
    stages = {"decode": {"type": "u16"}, "invalid": [65535]}
    assert encode(Decimal(3), stages, REG, {}) == (3,)
    with pytest.raises(NotRepresentable):
        encode(Decimal(65535), stages, REG, {})


def test_bit_inside_a_word_is_not_written():
    stages = {"decode": {"type": "bool", "bit": 2}}
    with pytest.raises(NotRepresentable):
        encode(Decimal(0), stages, REG, {})


def test_an_unknown_stage_key_is_refused():
    stages = {"decode": {"type": "u16"}, "rotate": {"by": 1}}
    with pytest.raises(NotRepresentable):
        encode(Decimal(3), stages, REG, {})
