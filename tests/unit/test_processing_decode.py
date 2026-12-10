import random
import struct
import time
from decimal import Decimal

import pytest

from confluxius.core.processing import StageFailure, decode, reverse, width

BIG = {"byte_order": "big", "word_order": "big"}


@pytest.mark.parametrize(
    ("words", "type_", "expected"),
    [
        ((0xFFFF,), "u16", Decimal(65535)),
        ((0xFFFF,), "s16", Decimal(-1)),
        ((0x0001, 0x0002), "u32", Decimal(65538)),
        ((0xFFFF, 0xFFFE), "s32", Decimal(-2)),
        ((0x41BB, 0x3333), "f32", Decimal("23.4")),
        ((0x4037, 0x6666, 0x6666, 0x6666), "f64", Decimal("23.4")),
    ],
)
def test_decode_register_types(words, type_, expected):
    assert decode(words, "register", {"type": type_}, BIG) == expected


def test_point_word_order_overrides_profile_default():
    assert decode((0x0002, 0x0001), "register", {"type": "u32", "word_order": "little"}, BIG) == (
        Decimal(65538)
    )
    assert decode((0x3333, 0x41BB), "register", {"type": "f32", "word_order": "little"}, BIG) == (
        Decimal("23.4")
    )


def test_byte_order_little_swaps_bytes_within_words():
    assert decode((0x0100,), "register", {"type": "u16", "byte_order": "little"}, BIG) == 1


def test_profile_default_word_order_applies_without_point_setting():
    defaults = {"byte_order": "big", "word_order": "little"}
    assert decode((0x0002, 0x0001), "register", {"type": "u32"}, defaults) == 65538


@pytest.mark.parametrize("words", [(0x7FC0, 0x0000), (0x7F80, 0x0000), (0xFF80, 0x0000)])
def test_decode_float_nan_and_inf_are_undecodable(words):
    with pytest.raises(StageFailure) as caught:
        decode(words, "register", {"type": "f32"}, BIG)
    assert caught.value.reason == "undecodable"


def test_decode_register_string_strips_nul_and_spaces():
    words = (0x5347, 0x4931, 0x2000)  # "SGI1 \0"
    assert decode(words, "register", {"type": "string"}, BIG) == "SGI1"


def test_decode_register_bit_and_coil():
    assert decode((0b0100,), "register", {"type": "bool", "bit": 2}, BIG) is True
    assert decode((0b0100,), "register", {"type": "bool", "bit": 1}, BIG) is False
    assert decode((True,), "register", {"type": "bool"}, BIG) is True


def test_decode_offset_bytes():
    assert decode(bytes.fromhex("0102"), "offset", {"type": "u16"}, BIG) == 258
    assert (
        decode(bytes.fromhex("0102"), "offset", {"type": "u16", "byte_order": "little"}, BIG) == 513
    )


def test_decode_field_text():
    assert decode("0230.1", "field", {"type": "f32"}, BIG) == Decimal("230.1")
    assert decode("-12", "field", {"type": "s16"}, BIG) == -12
    assert decode("1", "field", {"type": "bool"}, BIG) is True


@pytest.mark.parametrize(("text", "type_"), [("abc", "f32"), ("70000", "u16"), ("2", "bool")])
def test_decode_bad_field_text_is_undecodable(text, type_):
    with pytest.raises(StageFailure) as caught:
        decode(text, "field", {"type": type_}, BIG)
    assert caught.value.reason == "undecodable"


def test_decode_path_scalars():
    assert decode(1234.5, "path", {"type": "f64"}, BIG) == Decimal("1234.5")
    assert decode(7, "path", {"type": "u16"}, BIG) == 7
    assert decode(True, "path", {"type": "bool"}, BIG) is True
    assert decode("on", "path", {"type": "string"}, BIG) == "on"


def test_path_bool_reads_on_and_off_texts():
    assert decode("ON", "path", {"type": "bool"}, BIG) is True
    assert decode("on", "path", {"type": "bool"}, BIG) is True
    assert decode("OFF", "path", {"type": "bool"}, BIG) is False
    for text in ("TOGGLE", "", "1", " ON"):
        with pytest.raises(StageFailure) as caught:
            decode(text, "path", {"type": "bool"}, BIG)
        assert caught.value.reason == "undecodable"
    assert decode(0, "path", {"type": "bool"}, BIG) is False
    with pytest.raises(StageFailure):
        decode(2, "path", {"type": "bool"}, BIG)


def test_decode_wrong_raw_length_is_undecodable():
    with pytest.raises(StageFailure):
        decode((1,), "register", {"type": "u32"}, BIG)


@pytest.mark.parametrize(
    ("addressing", "spec", "address", "expected"),
    [
        ("register", {"type": "u16"}, {"address": 1}, 1),
        ("register", {"type": "f64"}, {"address": 1}, 4),
        ("register", {"type": "string"}, {"address": 1, "length": 5}, 5),
        ("offset", {"type": "u32"}, {"command": "x", "offset": 0}, 4),
        ("offset", {"type": "string"}, {"command": "x", "offset": 0, "length": 9}, 9),
        ("field", {"type": "f32"}, {"command": "x", "field": 2}, 1),
        ("path", {"type": "string"}, {"path": "a.b"}, 1),
        ("field", {"type": "string"}, {"command": "x", "field": 2}, 1),
    ],
)
def test_width(addressing, spec, address, expected):
    assert width(addressing, spec, address) == expected


@pytest.mark.parametrize("text", ["1e1000000", "1e29", "9" * 40])
def test_decode_field_number_out_of_digit_bounds_is_undecodable(text):
    with pytest.raises(StageFailure) as caught:
        decode(text, "field", {"type": "f32"}, BIG)
    assert caught.value.reason == "undecodable"


def test_decode_path_huge_number_is_undecodable():
    with pytest.raises(StageFailure):
        decode(Decimal("1E+400"), "path", {"type": "f64"}, BIG)
    with pytest.raises(StageFailure):
        decode(10**5000, "path", {"type": "f64"}, BIG)


def test_decode_overlong_integer_text_is_undecodable():
    with pytest.raises(StageFailure) as caught:
        decode("1" * 5000, "field", {"type": "s64"}, BIG)
    assert caught.value.reason == "undecodable"


def test_profile_word_order_does_not_scramble_strings():
    defaults = {"byte_order": "big", "word_order": "little"}
    assert decode((0x5347, 0x4931), "register", {"type": "string"}, defaults) == "SGI1"
    own = {"type": "string", "word_order": "little"}
    assert decode((0x4931, 0x5347), "register", own, BIG) == "SGI1"


def test_offset_bool_is_one_byte():
    assert width("offset", {"type": "bool"}, {"command": "x", "offset": 0}) == 1
    assert decode(b"\x01", "offset", {"type": "bool"}, BIG) is True
    assert decode(b"\x00", "offset", {"type": "bool"}, BIG) is False
    assert decode(b"\x7f", "offset", {"type": "bool"}, BIG) is True
    assert decode(b"\x04", "offset", {"type": "bool", "bit": 2}, BIG) is True
    assert decode(b"\x04", "offset", {"type": "bool", "bit": 1}, BIG) is False
    with pytest.raises(StageFailure):
        decode(b"\x01\x00", "offset", {"type": "bool"}, BIG)


def test_f32_decode_is_shortest_text_and_round_trips():
    spec = {"type": "f32"}
    value = decode((0x2265, 0xB1F5), "register", spec, BIG)
    assert value != Decimal("3.11295E-18")  # the old 7 digit text maps to another pattern
    assert reverse(value, {"decode": spec}, "register", BIG, None) == (0x2265, 0xB1F5)
    rng = random.Random(1234)
    checked = 0
    while checked < 300:
        bits = rng.getrandbits(32)
        words = (bits >> 16, bits & 0xFFFF)
        try:
            value = decode(words, "register", spec, BIG)
        except StageFailure:
            continue  # NaN, Inf or above the 28 digit bound
        if value == 0:
            assert abs(struct.unpack(">f", struct.pack(">HH", *words))[0]) < 1e-28
            continue  # tiny values decode to zero, no round trip
        assert reverse(value, {"decode": spec}, "register", BIG, None) == words
        checked += 1


def test_offset_byte_order_little_reverses_the_whole_value():
    data = bytes.fromhex("01020304")
    little = {"type": "u32", "byte_order": "little", "word_order": "big"}
    assert decode(data, "offset", little, BIG) == 0x04030201
    assert decode(data, "offset", {"type": "u32", "word_order": "little"}, BIG) == 0x01020304
    f32 = {"type": "f32", "byte_order": "little"}
    assert decode(bytes.fromhex("3333BB41"), "offset", f32, BIG) == Decimal("23.4")
    assert reverse(Decimal(0x04030201), {"decode": little}, "offset", BIG, None) == data
    assert reverse(Decimal("23.4"), {"decode": f32}, "offset", BIG, None) == bytes.fromhex(
        "3333BB41"
    )


def test_u64_s64_word_order_little():
    little = {"word_order": "little"}
    u64 = {"type": "u64", **little}
    s64 = {"type": "s64", **little}
    assert decode((4, 3, 2, 1), "register", u64, BIG) == (1 << 48) + (2 << 32) + (3 << 16) + 4
    assert decode((0xFFFF,) * 4, "register", s64, BIG) == -1
    assert decode((0xFFFE, 0xFFFF, 0xFFFF, 0xFFFF), "register", s64, BIG) == -2


@pytest.mark.parametrize(
    ("text", "type_", "expected"),
    [("+5", "f32", 5), ("+5", "s16", 5), (" 5 ", "f32", 5), (" 5 ", "u16", 5)],
)
def test_decode_field_edge_texts_accepted(text, type_, expected):
    assert decode(text, "field", {"type": type_}, BIG) == expected


@pytest.mark.parametrize(("text", "type_"), [("1_000", "f32"), ("1_000", "u16"), ("nan", "f32")])
def test_decode_field_edge_texts_rejected(text, type_):
    with pytest.raises(StageFailure) as caught:
        decode(text, "field", {"type": type_}, BIG)
    assert caught.value.reason == "undecodable"


def test_tiny_numbers_decode_to_zero():
    assert decode((0x0000, 0x0001), "register", {"type": "f32"}, BIG) == 0
    assert decode("1e-40", "field", {"type": "f32"}, BIG) == 0
    assert decode("1e-1000000", "field", {"type": "f64"}, BIG) == 0
    assert decode(1e-300, "path", {"type": "f64"}, BIG) == 0


@pytest.mark.parametrize("kind", ["f32", "f64"])
def test_huge_exponent_text_is_decided_without_building_a_decimal(kind):
    # Decimal("1E+999999999") raises InvalidOperation on 32-bit platforms (MAX_EMAX 425000000)
    with pytest.raises(StageFailure) as caught:
        decode("1E+999999999", "field", {"type": kind}, BIG)
    assert caught.value.reason == "undecodable"
    assert decode("1e-999999999", "field", {"type": kind}, BIG) == 0
    assert decode("0e+999999999", "field", {"type": kind}, BIG) == 0
    assert decode("0.0E-999999999", "field", {"type": kind}, BIG) == 0
    with pytest.raises(StageFailure):
        decode("-1E+2000", "field", {"type": kind}, BIG)


@pytest.mark.parametrize("kind", ["f32", "f64", "u32"])
def test_decoding_hostile_text_is_linear_and_bounded(kind):
    started = time.monotonic()
    for text in ("1" * 32000 + "x", "1" * 32000 + "." + "1" * 32000 + "e", "1" * 65):
        with pytest.raises(StageFailure) as caught:
            decode(text, "field", {"type": kind}, BIG)
        assert caught.value.reason == "undecodable"
    assert time.monotonic() - started < 0.5  # the quadratic pattern needed seconds


def test_decoding_text_numbers_up_to_the_bound():
    assert decode("0" * 60 + "12.5", "field", {"type": "f64"}, BIG) == Decimal("12.5")
    assert decode("-12.5e3", "field", {"type": "f32"}, BIG) == Decimal(-12500)


def test_a_byte_type_is_one_byte_at_an_offset():
    # a device that sends single bytes (counts, states, temperatures with an offset)
    assert width("offset", {"type": "u8"}, {"command": "x", "offset": 0}) == 1
    assert width("offset", {"type": "s8"}, {"command": "x", "offset": 0}) == 1
    assert decode(b"\x07", "offset", {"type": "u8"}, BIG) == 7
    assert decode(b"\xff", "offset", {"type": "u8"}, BIG) == 255
    assert decode(b"\xff", "offset", {"type": "s8"}, BIG) == -1
    assert decode(b"\x80", "offset", {"type": "s8"}, BIG) == -128


@pytest.mark.parametrize("raw", [b"", b"\x00\x07"])
def test_a_byte_type_refuses_any_other_length(raw):
    with pytest.raises(StageFailure):
        decode(raw, "offset", {"type": "u8"}, BIG)


def test_a_byte_type_has_no_register_and_cannot_be_written_back():
    with pytest.raises(StageFailure):
        decode((7,), "register", {"type": "u8"}, BIG)
    with pytest.raises(StageFailure):
        reverse(Decimal(7), {"decode": {"type": "u8"}}, "offset", BIG, None)


def test_field_text_has_the_same_bound_as_a_path_text():
    assert decode("x" * 256, "field", {"type": "string"}, BIG) == "x" * 256
    with pytest.raises(StageFailure) as caught:
        decode("x" * 257, "field", {"type": "string"}, BIG)
    assert caught.value.reason == "undecodable"
