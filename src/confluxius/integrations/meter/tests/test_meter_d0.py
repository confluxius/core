from __future__ import annotations

import time
from decimal import Decimal

import pytest

from confluxius.integrations.meter.d0 import D0Error, D0Framer, parse_d0

EASY = (
    b"/ESY5Q3DA1004 V3.04\r\n\r\n"
    b"1-0:0.0.0*255(1ESY1234567890)\r\n"
    b"1-0:1.8.0*255(00001234.5678*kWh)\r\n"
    b"1-0:16.7.0*255(000123.45*W)\r\n"
    b"!\r\n"
)


def _bcc(data: bytes) -> bytes:
    x = 0
    for b in data:
        x ^= b
    return bytes([x])


def _frames(data: bytes) -> list[bytes]:
    return D0Framer().feed(data)


def test_easymeter_style() -> None:
    (frame,) = _frames(EASY)
    tel = parse_d0(frame)
    assert tel.format == "d0"
    assert tel.server_id == "1ESY1234567890"
    assert tel.ident == "ESY5Q3DA1004 V3.04"
    by = {v.code: v for v in tel.values}
    energy = by["1-0:1.8.0*255"]
    assert energy.value == Decimal("1234567.8")
    assert energy.unit == 30
    assert energy.scaler == -1
    assert isinstance(energy.value, Decimal)
    power = by["1-0:16.7.0*255"]
    assert (power.value, power.unit, power.scaler) == (Decimal("123.45"), 27, -2)


def test_d0_without_id_uses_ident_line() -> None:
    frame = b"/ESY5Q3DA1004 V3.04\r\n\r\n1.8.0(000123.4*kWh)\r\n!\r\n"
    assert parse_d0(_frames(frame)[0]).server_id == "ESY5Q3DA1004 V3.04"


def test_id_priority() -> None:
    frame = b"/X\r\n\r\n0.0.9(third)\r\n96.1.0(second)\r\n!\r\n"
    assert parse_d0(_frames(frame)[0]).server_id == "second"
    frame = b"/X\r\n\r\n0.0.9(third)\r\n!\r\n"
    assert parse_d0(_frames(frame)[0]).server_id == "third"


def test_short_codes() -> None:
    frame = b"/X\r\n\r\n1.8.0(000123.4*kWh)\r\n!\r\n"
    (value,) = parse_d0(_frames(frame)[0]).values
    assert value.code == "1-0:1.8.0*255"
    assert value.value == Decimal(123400)
    assert value.scaler == 0


def test_bcc_checked() -> None:
    body = b"\r\n1.8.0(1*kWh)\r\n!\r\n\x03"
    good = b"/X\r\n\x02" + body + _bcc(body)
    assert len(_frames(good)) == 1
    framer = D0Framer()
    bad = good[:-1] + bytes([good[-1] ^ 0xFF])
    assert framer.feed(bad) == []
    assert framer.dropped == 1


def test_line_too_long() -> None:
    framer = D0Framer()
    frame = b"/X\r\n\r\n1.8.0(" + b"1" * 200 + b")\r\n!\r\n"
    assert framer.feed(frame) == []
    assert framer.dropped == 1
    assert len(framer.feed(EASY)) == 1


def test_value_without_unit_skipped() -> None:
    frame = b"/X\r\n\r\n0.9.1(123456)\r\n1.8.0(1*kWh)\r\n!\r\n"
    tel = parse_d0(_frames(frame)[0])
    text = tel.values[0]
    assert text.value == "123456"
    assert text.unit is None
    assert not isinstance(text.value, Decimal)


def test_bad_number_skips_entry() -> None:
    frame = b"/X\r\n\r\n1.8.0(abc*kWh)\r\n1.7.0(" + b"1" * 70 + b"*W)\r\n!\r\n"
    assert parse_d0(_frames(frame)[0]).values == ()


def test_split_and_garbage() -> None:
    framer = D0Framer()
    data = b"\x00\xffjunk" + EASY + b"more junk" + EASY
    out: list[bytes] = []
    for i in range(len(data)):
        out += framer.feed(data[i : i + 1])
    assert len(out) == 2
    assert framer.dropped == 0


def test_buffer_is_capped() -> None:
    framer = D0Framer()
    assert framer.feed(b"/" + b"a" * 100000) == []
    assert framer.dropped >= 1
    assert len(framer._buf) < 20000


def test_number_exact_up_to_28_digits() -> None:
    digits = "1234567890123456789012345678"  # 28 digits
    frame = b"/X\r\n\r\n1.8.0(" + digits.encode() + b"*kWh)\r\n!\r\n"
    (value,) = parse_d0(_frames(frame)[0]).values
    assert value.value == Decimal(digits + "000")


def test_number_over_28_digits_skipped() -> None:
    frame = b"/X\r\n\r\n1.8.0(" + b"1" * 29 + b"*kWh)\r\n!\r\n"
    assert parse_d0(_frames(frame)[0]).values == ()


def _bytewise(framer: D0Framer, data: bytes) -> list[bytes]:
    out: list[bytes] = []
    for i in range(len(data)):
        out += framer.feed(data[i : i + 1])
    return out


def test_stx_before_slash_split_input() -> None:
    body = b"/X\r\n\r\n1.8.0(1*kWh)\r\n!\r\n\x03"
    good = b"\x02" + body + _bcc(body)
    framer = D0Framer()
    assert len(_bytewise(framer, good + EASY)) == 2
    assert framer.dropped == 0
    framer = D0Framer()
    bad = good[:-1] + bytes([good[-1] ^ 0xFF])
    assert _bytewise(framer, bad) == []
    assert framer.dropped == 1


def test_hostile_input_is_linear() -> None:
    framer = D0Framer()
    data = b"/\r\n" + b"x\r\n" * 3000
    start = time.perf_counter()
    _bytewise(framer, data)
    assert time.perf_counter() - start < 1.0
    assert framer.dropped == 1


def test_telegram_over_8k_dropped() -> None:
    framer = D0Framer()
    lines = b"".join(b"1.8.0(%d*kWh)\r\n" % i for i in range(1000))
    assert framer.feed(b"/X\r\n" + lines + b"!\r\n") == []
    assert framer.dropped == 1


def test_parse_errors() -> None:
    with pytest.raises(D0Error) as exc:
        parse_d0(b"1.8.0(1*kWh)\r\n!\r\n")
    assert exc.value.code == "no_ident"
    with pytest.raises(D0Error) as exc:
        parse_d0(b"/\r\n!\r\n")
    assert exc.value.code == "no_ident"
    with pytest.raises(D0Error) as exc:
        parse_d0(b"/X\r\n1.8.0(" + b"1" * 200 + b")\r\n!\r\n")
    assert exc.value.code == "line_too_long"
    with pytest.raises(D0Error) as exc:
        parse_d0(b"/" + b"X" * 200 + b"\r\n!\r\n")
    assert exc.value.code == "line_too_long"


def test_96_1_255_is_a_meter_number_with_or_without_medium():
    for line in (b"0-0:96.1.255(ABC123)", b"96.1.255(ABC123)", b"1-0:96.1.255(ABC123)"):
        telegram = parse_d0(b"/X\r\n\r\n" + line + b"\r\n!\r\n")
        assert (telegram.server_id, telegram.real_id) == ("ABC123", True)
    first = parse_d0(b"/X\r\n\r\n96.1.255(low)\r\n0.0.0(high)\r\n!\r\n")
    assert first.server_id == "high"  # 0.0.0 and 96.1.0 come first


def test_without_a_number_the_ident_line_is_the_id_and_flagged():
    telegram = parse_d0(b"/ISK5MT174\r\n\r\n1-0:1.8.0*255(1.0*kWh)\r\n!\r\n")
    assert (telegram.server_id, telegram.real_id) == ("ISK5MT174", False)
