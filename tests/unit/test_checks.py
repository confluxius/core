import asyncio

import pytest

from confluxius.plugin_api import (
    CRC16_KERMIT,
    CRC16_MODBUS,
    CRC16_X25,
    CRC16_XMODEM,
    CommunicationError,
    from_bcd,
    from_hex_text,
    read_until,
    sum8,
    to_hex_text,
)

CHECK = b"123456789"


@pytest.mark.parametrize(
    ("crc", "expected"),
    [(CRC16_MODBUS, 0x4B37), (CRC16_XMODEM, 0x31C3), (CRC16_X25, 0x906E), (CRC16_KERMIT, 0x2189)],
)
def test_crc16_check_values(crc, expected):
    assert crc.compute(CHECK) == expected


def test_crc16_of_empty_data_is_init_after_output_steps():
    assert CRC16_MODBUS.compute(b"") == 0xFFFF
    assert CRC16_XMODEM.compute(b"") == 0x0000


def test_modbus_framing_uses_the_shared_crc():
    from confluxius.integrations.modbus.framing import crc16

    assert crc16(CHECK) == bytes((0x37, 0x4B))


def test_sum8():
    assert sum8(CHECK) == 221
    assert sum8(b"\xff\x02") == 1


def test_hex_text_round_trip():
    assert to_hex_text(b"\x0a\x1b\xff") == b"0A1BFF"
    assert from_hex_text("0a1bFF") == b"\x0a\x1b\xff"


@pytest.mark.parametrize("bad", ["0A1", "0G", " 0A"])
def test_from_hex_text_rejects_bad_text(bad):
    with pytest.raises(ValueError):
        from_hex_text(bad)


def test_from_bcd():
    assert from_bcd(b"\x12\x34") == 1234
    with pytest.raises(ValueError):
        from_bcd(b"\x1a")


class FakeLink:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    async def receive_some(self):
        if not self.chunks:
            raise CommunicationError("response_timeout")
        return self.chunks.pop(0)


def test_read_until_collects_chunks_up_to_the_terminator():
    link = FakeLink([b"(23", b"0.1 ", b"50\r"])
    assert asyncio.run(read_until(link, b"\r", limit=64)) == b"(230.1 50\r"


def test_read_until_bytes_after_the_terminator_are_a_frame_error():
    link = FakeLink([b"ok\rx"])
    with pytest.raises(CommunicationError) as caught:
        asyncio.run(read_until(link, b"\r", limit=64))
    assert caught.value.code == "frame_error"


def test_read_until_limit():
    link = FakeLink([b"a" * 40, b"b" * 40])
    with pytest.raises(CommunicationError) as caught:
        asyncio.run(read_until(link, b"\r", limit=64))
    assert caught.value.code == "response_too_large"


def test_read_until_timeout_passes_through():
    with pytest.raises(CommunicationError) as caught:
        asyncio.run(read_until(FakeLink([b"abc"]), b"\r", limit=64))
    assert caught.value.code == "response_timeout"


def test_read_until_rejects_empty_terminator():
    link = FakeLink([b"abc\r"])
    with pytest.raises(ValueError):
        asyncio.run(read_until(link, b"", limit=64))
    assert link.chunks == [b"abc\r"]


def test_read_until_limit_counts_bytes_before_terminator():
    link = FakeLink([b"x" * 20 + b"\n"])
    with pytest.raises(CommunicationError) as caught:
        asyncio.run(read_until(link, b"\n", limit=10))
    assert caught.value.code == "response_too_large"


def test_read_until_limit_exact():
    link = FakeLink([b"x" * 10 + b"\n"])
    assert asyncio.run(read_until(link, b"\n", limit=10)) == b"x" * 10 + b"\n"
