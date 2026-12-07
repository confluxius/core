from __future__ import annotations

import importlib.util
import time
from decimal import Decimal
from pathlib import Path

import pytest

from confluxius.integrations.meter import sml
from confluxius.integrations.meter.sml import SmlError, SmlFramer, parse_sml
from confluxius.plugin_api import CRC16_X25

ROOT = Path(__file__).resolve().parents[5]
FIXTURES = ROOT / "tests" / "fixtures" / "meter"
ESC = b"\x1b\x1b\x1b\x1b"
START = ESC + b"\x01\x01\x01\x01"


def _crc(data: bytes) -> bytes:
    return CRC16_X25.compute(data).to_bytes(2, "little")


def _octet(data: bytes) -> bytes:
    return bytes([len(data) + 1]) + data


def _uint(value: int, size: int) -> bytes:
    return bytes([0x60 | (size + 1)]) + value.to_bytes(size, "big")


def _int(value: int, size: int) -> bytes:
    return bytes([0x50 | (size + 1)]) + value.to_bytes(size, "big", signed=True)


def _list(*items: bytes) -> bytes:
    return bytes([0x70 | len(items)]) + b"".join(items)


NONE = b"\x01"


def _entry(obis: bytes, unit: int | None, scaler: int, value: bytes) -> bytes:
    return _list(
        _octet(obis),
        NONE,
        NONE,
        _uint(unit, 1) if unit is not None else NONE,
        _int(scaler, 1),
        value,
        NONE,
    )


def _message(tag: int, body: bytes) -> bytes:
    inner = b"\x76" + _octet(b"\x01") + _uint(0, 1) + _uint(0, 1) + _list(_uint(tag, 2), body)
    return inner + b"\x63" + _crc(inner) + b"\x00"


def _get_list(server_id: bytes, entries: list[bytes]) -> bytes:
    body = _list(NONE, _octet(server_id), NONE, NONE, _list(*entries), NONE, NONE)
    return _message(0x0701, body)


def _frame(payload: bytes, escape: bool = False, crc_over_unescaped: bool = False) -> bytes:
    """Build a transport frame; the CRC covers the transmitted bytes unless told otherwise."""
    padding = (-len(payload)) % 4
    body = payload + bytes(padding)
    if escape:
        body = body.replace(ESC, ESC + ESC)
    wire = START + body + ESC + bytes([0x1A, padding])
    if crc_over_unescaped:
        plain = START + payload + bytes(padding) + ESC + bytes([0x1A, padding])
        return wire + _crc(plain)
    return wire + _crc(wire)


def _wire(path: str) -> bytes:
    return (FIXTURES / path).read_bytes()


def test_basic_values() -> None:
    frame = SmlFramer().feed(_wire("sml_basic.bin"))[0]
    telegram = parse_sml(frame)
    by_code = {v.code: v for v in telegram.values}
    assert {"1-0:1.8.0*255", "1-0:2.8.0*255", "1-0:96.1.0*255"} <= set(by_code)
    assert by_code["1-0:1.8.0*255"].unit == 30
    assert by_code["1-0:1.8.0*255"].scaler == 3
    assert telegram.format == "sml"


def test_full_values() -> None:
    frame = SmlFramer().feed(_wire("sml_full.bin"))[0]
    by_code = {v.code: v for v in parse_sml(frame).values}
    assert by_code["1-0:16.7.0*255"].unit == 27
    assert by_code["1-0:32.7.0*255"].unit == 35
    assert by_code["1-0:32.7.0*255"].scaler == -1
    assert by_code["1-0:14.7.0*255"].unit == 44
    assert by_code["1-0:81.7.1*255"].unit == 8
    assert by_code["1-0:1.8.0*255"].scaler == -1
    assert isinstance(by_code["1-0:1.8.0*255"].value, Decimal)


def test_fixtures_are_anonymised() -> None:
    for name in ("sml_basic.bin", "sml_full.bin"):
        data = _wire(name)
        assert b"LGZ" not in data
        assert b"ISK" not in data
        for frame in SmlFramer().feed(data):
            assert parse_sml(frame).server_id == "0a015858580000000000"


def test_framer_split_chunks() -> None:
    framer = SmlFramer()
    frames: list[bytes] = []
    for byte in _wire("sml_basic.bin"):
        frames += framer.feed(bytes([byte]))
    assert len(frames) == 3
    assert framer.dropped == 0


def test_framer_two_in_one_chunk() -> None:
    framer = SmlFramer()
    assert len(framer.feed(_wire("sml_full.bin"))) == 3
    assert framer.dropped == 0


def test_framer_garbage_before_start() -> None:
    framer = SmlFramer()
    assert len(framer.feed(b"\x00\xff" * 50 + _wire("sml_basic.bin"))) == 3
    assert framer.dropped == 0


def test_framer_bad_crc() -> None:
    data = bytearray(_wire("sml_basic.bin"))
    data[252 + 100] ^= 0x01
    framer = SmlFramer()
    assert len(framer.feed(bytes(data))) == 2
    assert framer.dropped == 1


def test_framer_too_long() -> None:
    framer = SmlFramer()
    assert framer.feed(START + b"\x42" * 9000) == []
    assert framer.dropped == 1
    assert len(framer._buf) <= 8192


def test_framer_recovers_after_too_long() -> None:
    framer = SmlFramer()
    framer.feed(START + b"\x42" * 9000)
    assert len(framer.feed(_wire("sml_basic.bin"))) == 3


def test_escaped_escape() -> None:
    payload = _get_list(b"\x0a\x01" + ESC + b"\x00", [])
    wire = _frame(payload, escape=True)
    assert ESC + ESC in wire[len(START) : -8]
    frames = SmlFramer().feed(wire)
    assert frames == [_frame(payload, escape=False)[:-2] + wire[-2:]]
    assert parse_sml(frames[0]).server_id == "0a01" + "1b" * 4 + "00"


def test_parse_limits() -> None:
    with pytest.raises(SmlError) as deep:
        parse_sml(_frame(b"\x71" * 9 + NONE))
    assert deep.value.code == "too_deep"
    parse_sml_ok = _frame(_get_list(b"\x01", []))
    assert parse_sml(parse_sml_ok).values == ()
    with pytest.raises(SmlError) as short:
        parse_sml(_frame(b"\x0f\x01\x02"))
    assert short.value.code == "truncated"
    with pytest.raises(SmlError) as long_int:
        parse_sml(_frame(b"\x6a" + bytes(9)))
    assert long_int.value.code == "integer_too_long"


def test_parse_scaler_out_of_range_skips_entry() -> None:
    good = _entry(bytes([1, 0, 1, 8, 0, 255]), 30, 3, _uint(5, 2))
    bad_high = _entry(bytes([1, 0, 2, 8, 0, 255]), 30, 29, _uint(5, 2))
    bad_low = _entry(bytes([1, 0, 3, 8, 0, 255]), 30, -29, _uint(5, 2))
    edge = _entry(bytes([1, 0, 4, 8, 0, 255]), 30, 28, _uint(5, 2))
    telegram = parse_sml(_frame(_get_list(b"\x01", [good, bad_high, bad_low, edge])))
    assert [v.code for v in telegram.values] == ["1-0:1.8.0*255", "1-0:4.8.0*255"]
    assert telegram.values[0].value == Decimal(5000)


def test_signed_value_and_text() -> None:
    neg = _entry(bytes([1, 0, 16, 7, 0, 255]), 27, -1, _int(-1234, 2))
    text = _entry(bytes([1, 0, 96, 1, 0, 255]), None, 0, _octet(b"\x0a\x01"))
    telegram = parse_sml(_frame(_get_list(b"\x0a\x01", [neg, text])))
    assert telegram.values[0].value == Decimal("-123.4")
    assert telegram.values[1].value == "0a01"
    assert telegram.values[1].unit is None


def test_no_get_list_is_an_error() -> None:
    other = _message(0x0101, _list(NONE, NONE, NONE, NONE))
    with pytest.raises(SmlError) as err:
        parse_sml(_frame(other))
    assert err.value.code == "no_get_list"


def _tool():
    spec = importlib.util.spec_from_file_location(
        "anonymize_sml", ROOT / "tools" / "anonymize_sml.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_anonymizer_keep_reproduces_crc() -> None:
    entry = _entry(bytes([1, 0, 1, 8, 0, 255]), 30, 3, _uint(5, 2))
    flag = _entry(bytes([1, 0, 96, 50, 1, 1]), None, 0, _octet(b"ABC"))
    payload = _get_list(b"\x0a\x01ABC\x00\x00\x00\x00\x00", [flag, entry])
    wire = _frame(payload) + _frame(payload, escape=True)
    assert _tool().anonymize(wire, keep=True) == wire


def test_anonymizer_replaces_id_and_flag(tmp_path: Path) -> None:
    server_id = b"\x0a\x01ABC\x01\x02\x03\x04\x05"
    flag = _entry(bytes([1, 0, 96, 50, 1, 1]), None, 0, _octet(b"ABC"))
    ident = _entry(bytes([1, 0, 96, 1, 0, 255]), None, 0, _octet(server_id))
    wire = _frame(_get_list(server_id, [flag, ident]))
    source = tmp_path / "in.bin"
    target = tmp_path / "out.bin"
    source.write_bytes(wire)
    assert _tool().main([str(source), str(target)]) == 0
    out = target.read_bytes()
    assert len(out) == len(wire)
    assert b"ABC" not in out
    assert server_id not in out
    frames = SmlFramer().feed(out)
    assert len(frames) == 1
    telegram = parse_sml(frames[0])
    assert telegram.server_id == "0a015858580000000000"
    assert {v.code: v.value for v in telegram.values}["1-0:96.50.1*1"] == "585858"


def test_framer_escaped_frame_bytewise_and_crc_variant() -> None:
    payload = _get_list(bytes([0x0A, 0x01]) + ESC + bytes([0]), [])
    good = _frame(payload, escape=True)
    bad = _frame(payload, escape=True, crc_over_unescaped=True)
    assert good != bad
    framer = SmlFramer()
    frames: list[bytes] = []
    for byte in good:
        frames += framer.feed(bytes([byte]))
    assert len(frames) == 1
    assert framer.dropped == 0
    framer = SmlFramer()
    for byte in bad:
        assert framer.feed(bytes([byte])) == []
    assert framer.dropped == 1


def test_framer_mid_telegram_start_is_not_a_drop() -> None:
    data = _wire("sml_basic.bin")
    framer = SmlFramer()
    frames = framer.feed(data[100:252] + data[252:504])
    assert len(frames) == 1
    assert framer.dropped == 0


def test_framer_wire_buffer_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    # Without the frame limit of the unescaped bytes only the wire cap stops the buffer.
    monkeypatch.setattr(sml, "MAX_FRAME", 1 << 30)
    framer = SmlFramer()
    for _ in range(40):
        framer.feed(START + bytes([0x42]) * 1000)
        assert len(framer._buf) <= sml.MAX_WIRE
    assert framer.dropped >= 1
    one_by_one = SmlFramer()
    for byte in START + bytes(3 * sml.MAX_WIRE):
        one_by_one.feed(bytes([byte]))
        assert len(one_by_one._buf) <= sml.MAX_WIRE
    assert one_by_one.dropped >= 1


def _bytewise(data: bytes) -> tuple[list[bytes], SmlFramer]:
    framer = SmlFramer()
    frames: list[bytes] = []
    for byte in data:
        frames += framer.feed(bytes([byte]))
    return frames, framer


def test_framer_bytewise_gives_the_frames_of_one_shot_feeding() -> None:
    for name in ("sml_basic.bin", "sml_full.bin"):
        data = _wire(name)
        frames, framer = _bytewise(data)
        assert frames == SmlFramer().feed(data)
        assert framer.dropped == 0


def test_framer_hostile_input_in_single_bytes_is_cheap(monkeypatch: pytest.MonkeyPatch) -> None:
    # Hostile: a start sequence and then bytes that never end the frame. The scan must not
    # begin again at the start on every chunk (that was quadratic).
    steps = 0
    real_find = bytearray.find

    class Counting(bytearray):
        def find(self, *args):  # type: ignore[override]
            nonlocal steps
            steps += 1
            return real_find(self, *args)

    framer = SmlFramer()
    framer._buf = Counting()
    hostile = START + bytes(8200)
    started = time.perf_counter()
    for byte in hostile:
        framer.feed(bytes([byte]))
    elapsed = time.perf_counter() - started
    assert framer.dropped == 1
    assert steps < 4 * len(hostile)  # a constant number of searches per chunk
    assert elapsed < 0.5
    # the same for a real telegram sent in single bytes, preceded by the hostile run
    frames, _ = _bytewise(hostile + _wire("sml_full.bin"))
    assert len(frames) == 3


def _long_octet(data: bytes) -> bytes:
    length = len(data) + 2  # two TL bytes
    return bytes([0x80 | (length >> 4), length & 0x0F]) + data


def test_server_id_is_capped_at_64_bytes() -> None:
    def telegram(size: int) -> bytes:
        body = _list(NONE, _long_octet(bytes(range(size))), NONE, NONE, _list(), NONE, NONE)
        return _frame(_message(0x0701, body))

    assert parse_sml(telegram(64)).server_id == bytes(range(64)).hex()
    with pytest.raises(SmlError) as error:
        parse_sml(telegram(65))
    assert error.value.code == "server_id_too_long"
