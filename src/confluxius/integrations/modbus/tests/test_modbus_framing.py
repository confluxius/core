# src/confluxius/integrations/modbus/tests/test_modbus_framing.py
import pytest

from confluxius.integrations.modbus import framing as f

H = bytes.fromhex


@pytest.mark.parametrize(
    ("frame", "crc"),
    [
        ("01 03 00 00 00 0A", "C5 CD"),
        ("11 03 00 6B 00 03", "76 87"),
        ("11 03 06 AE 41 56 52 43 40", "49 AD"),
    ],
)
def test_crc_of_known_frames(frame, crc):
    assert f.crc16(H(frame)) == H(crc)


def test_rtu_frame_and_back():
    frame = f.rtu_frame(0x11, H("03 00 6B 00 03"))
    assert frame == H("11 03 00 6B 00 03 76 87")
    assert f.rtu_pdu(H("11 03 06 AE 41 56 52 43 40 49 AD"), 0x11) == H("03 06 AE 41 56 52 43 40")


def test_rtu_errors():
    with pytest.raises(f.FrameError) as raised:
        f.rtu_pdu(H("11 03 06 AE 41 56 52 43 40 49 AE"), 0x11)
    assert raised.value.reason == "crc"
    with pytest.raises(f.FrameError) as raised:
        f.rtu_pdu(H("11 03 06 AE 41 56 52 43 40 49 AD"), 0x12)
    assert raised.value.reason == "unit"


@pytest.mark.parametrize(
    ("request_pdu", "built"),
    [
        ("01 00 13 00 13", lambda: f.read_request(1, 0x13, 0x13)),
        ("02 00 C4 00 16", lambda: f.read_request(2, 0xC4, 0x16)),
        ("03 00 6B 00 03", lambda: f.read_request(3, 0x6B, 3)),
        ("04 00 08 00 01", lambda: f.read_request(4, 0x08, 1)),
        ("05 00 AC FF 00", lambda: f.write_coil_request(0xAC, True)),
        ("06 00 01 00 03", lambda: f.write_register_request(1, 3)),
        (
            "0F 00 13 00 0A 02 CD 01",
            lambda: f.write_coils_request(
                0x13, [True, False, True, True, False, False, True, True, True, False]
            ),
        ),
        ("10 00 01 00 02 04 00 0A 01 02", lambda: f.write_registers_request(1, [0x000A, 0x0102])),
    ],
)
def test_request_pdus_match_the_specification(request_pdu, built):
    assert built() == H(request_pdu)


def test_responses_of_the_specification():
    assert f.registers(H("03 06 02 2B 00 00 00 64"), 3) == (555, 0, 100)
    assert f.registers(H("04 02 00 0A"), 1) == (10,)
    coils = f.bits(H("01 03 CD 6B 05"), 19)
    assert coils[:8] == (True, False, True, True, False, False, True, True)
    assert coils[16:] == (True, False, True)
    assert f.exception_code(H("81 02")) == 2 and f.exception_code(H("03 02 00 01")) is None


def test_mbap():
    assert f.mbap_frame(1, 0x11, H("03 00 6B 00 03")) == H("00 01 00 00 00 06 11 03 00 6B 00 03")
    assert f.mbap_header(H("00 01 00 00 00 09 11")) == (1, 9, 0x11)
    with pytest.raises(f.FrameError):
        f.mbap_header(H("00 01 00 01 00 09 11"))


def test_limits():
    with pytest.raises(ValueError):
        f.read_request(3, 0, 126)
    with pytest.raises(ValueError):
        f.write_registers_request(0, [0] * 124)
    with pytest.raises(ValueError):
        f.write_register_request(0, 65536)
