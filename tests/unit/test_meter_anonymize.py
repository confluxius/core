"""The strict mode of the meter anonymizer: what a report may show of a telegram."""

import re
from decimal import Decimal
from pathlib import Path

import pytest

from confluxius.integrations.meter.anonymize import (
    anonymize_d0_frame,
    anonymize_sml_frame,
    hides_all,
)
from confluxius.integrations.meter.d0 import D0Framer, parse_d0
from confluxius.integrations.meter.sml import SmlFramer, parse_sml

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "meter"
FIRMWARE = "1-0:0.2.0*0"


def _frames(name):
    return SmlFramer().feed((FIXTURES / name).read_bytes())


def _values(frame):
    return {entry.code: entry.value for entry in parse_sml(frame).values}


def _strict(frame):
    (again,) = SmlFramer().feed(anonymize_sml_frame(frame, strict=True))  # checksums hold
    return again


def _says_nothing(value: bytes) -> bool:
    """Only the marks of the masks: zeros, X and the replacement id."""
    if all(32 <= byte < 127 for byte in value):
        return all(not c.isalnum() or c in "0X" for c in value.decode("ascii"))
    return value == (b"\x0a\x01XXX" + bytes(len(value)))[: len(value)]


@pytest.mark.parametrize("name", ["sml_basic.bin", "sml_full.bin"])
def test_strict_sml_leaves_no_text_but_the_firmware(name):
    for frame in _frames(name):
        before, after = _values(frame), _values(_strict(frame))
        assert before.keys() == after.keys()
        for code, value in after.items():
            if isinstance(value, Decimal) or code == FIRMWARE:
                assert value == before[code]
                continue
            assert len(value) == len(before[code]), code
            assert _says_nothing(bytes.fromhex(value)), code


def test_strict_sml_hides_what_the_lenient_mode_keeps():
    frame = _frames("sml_full.bin")[0]
    (lenient,) = SmlFramer().feed(anonymize_sml_frame(frame))
    assert _values(lenient)["1-0:96.90.2*1"] == _values(frame)["1-0:96.90.2*1"]
    assert _values(_strict(frame))["1-0:96.90.2*1"] == b"00X0".hex()


def test_strict_d0_masks_text_values_and_keeps_numbers():
    telegram = D0Framer().feed((FIXTURES / "d0_basic.txt").read_bytes())[0]
    extra = b"1-0:96.5.0*255(001C0104)\r\n1-0:0.2.0*255(V1.07)\r\n1.6.0(00.5*kW)(FRITZ)\r\n!"
    telegram = telegram.replace(b"!", extra, 1)
    clean = anonymize_d0_frame(telegram, strict=True)
    assert len(clean) == len(telegram)
    for kept in (b"(012345.678*kWh)", b"(00420*W)", b"(V1.07)", b"(00.5*kW)"):
        assert kept in clean
    for gone in (b"001C0104", b"TEST0001", b"FRITZ"):
        assert gone not in clean
    assert parse_d0(clean).values
    assert b"001C0104" in anonymize_d0_frame(telegram)


def test_capture_stays_lenient():
    from confluxius.submission.capture_serial import _anonymized

    frame = _frames("sml_full.bin")[0]
    assert _anonymized("sml", frame) == anonymize_sml_frame(frame)


# --- distinctive values, where the layout of a telegram could hide them ---------------------------

FLAG_CODE = b"\x01\x00\x60\x32\x01\x01"
PUBLIC_KEY_CODE = b"\x81\x81\xc7\x82\x05\xff"  # 129-129:199.130.5*255


def _rewired(frame: bytes) -> bytes:
    """`frame` after a change of its payload, with the checksums set anew."""
    return SmlFramer().feed(anonymize_sml_frame(frame, keep=True))[0]


def _long_transaction_ids(frame: bytes) -> bytes:
    return re.sub(
        rb"\x76\x05(.{4})", lambda m: b"\x76\x07" + m[1] + b"\x01\x02", frame, flags=re.DOTALL
    )


def _with_public_key(frame: bytes) -> bytes:
    changed = frame.replace(FLAG_CODE, PUBLIC_KEY_CODE).replace(b"\x04XXX", b"\x04KEY")
    assert b"KEY" in changed
    return changed


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("sml_basic.bin", lambda frame: frame),  # a client id of six bytes, like an OBIS code
        ("sml_full.bin", lambda frame: frame),
        ("sml_full.bin", _long_transaction_ids),  # six bytes where an entry has its code
    ],
)
def test_strict_sml_hides_a_public_key_whatever_the_layout(name, change):
    frame = _rewired(change(_with_public_key(_frames(name)[0])))
    assert b"KEY" in frame
    strict = _strict(frame)
    assert b"KEY" not in strict
    assert _values(strict)["129-129:199.130.5*255"] == b"XXX".hex()


def test_strict_output_is_recognised_as_hidden():
    frame = _frames("sml_full.bin")[0]
    assert hides_all(anonymize_sml_frame(frame, strict=True))
    assert not hides_all(anonymize_sml_frame(frame))  # 96.90.2 is still readable


def test_a_meter_number_sent_as_integer_is_not_recognised_as_hidden():
    frame = _frames("sml_full.bin")[0]
    energy, number = b"\x01\x00\x01\x08\x00\xff", b"\x01\x00\x60\x01\x05\xff"
    assert energy in frame
    changed = _rewired(frame.replace(energy, number))
    assert not hides_all(anonymize_sml_frame(changed, strict=True))


@pytest.mark.parametrize(
    "line",
    [
        b"1ESY1160123456",  # no brackets at all
        b"0.0.5 ESY1160123456",
        b"96.5.0(ESY1160123456",  # not closed
        b"ESY1160123456(00001*kWh)",  # where the code should be
    ],
)
def test_strict_d0_masks_a_line_that_is_no_data_line(line):
    telegram = D0Framer().feed((FIXTURES / "d0_basic.txt").read_bytes())[0]
    telegram = telegram.replace(b"!", line + b"\r\n!", 1)
    clean = anonymize_d0_frame(telegram, strict=True)
    assert len(clean) == len(telegram)
    assert b"ESY" not in clean and b"1160123456" not in clean
    assert b"(012345.678*kWh)" in clean and clean.endswith(telegram[telegram.index(b"!") :])


@pytest.mark.parametrize("name", ["sml_basic.bin", "sml_full.bin"])
def test_strict_sml_hides_the_ids_of_the_messages(name):
    frame = _frames(name)[0]
    transaction = re.search(rb"\x76\x05(.{4})", frame, flags=re.DOTALL)[1]
    strict = _strict(frame)
    assert transaction not in strict
    assert b"\xff" * 6 not in strict  # the client id of sml_basic
    assert _values(strict).keys() == _values(frame).keys()
