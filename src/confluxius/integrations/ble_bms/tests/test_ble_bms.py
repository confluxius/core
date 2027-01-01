"""The status requests of the two batteries: what is sent, what an answer must look like, and one
request for all points."""

import asyncio
import struct

import pytest

from confluxius.integrations.ble_bms import framing
from confluxius.integrations.ble_bms.client import BleBmsClient
from confluxius.integrations.ble_bms.plugin import BleBmsAdapter
from confluxius.integrations.ble_bms.reading import BleBmsReader
from confluxius.plugin_api import CRC16_MODBUS, CommunicationError, PointAddress

# recorded at a P-24100BNN160 (feedback of 2026-12-28)
POWER_QUEEN = bytes.fromhex(
    "000065019355aa0094650000de660000dc0cdb0cdc0cdc0cdc0cdc0cdb0cdc0c"
    "00000000000000000000000000000000000000000d000d000e00000000005e0e"
    "9828000000000000000000000000000000000000000000000000230067000000"
    "e90000009d5c000033"
)


def hysincere(**changes):
    """An answer built from the description: 62 registers with a check sum."""
    registers = [0] * 62
    registers[:8] = [3286] * 8
    registers[32:34] = [54, 55]
    registers[40:43] = [263, 29893, 381]
    registers[49:51] = [8, 2]
    for name, value in changes.items():
        registers[int(name[1:])] = value
    body = bytes.fromhex("d2037c") + struct.pack(">62H", *registers)
    return body + CRC16_MODBUS.compute(body).to_bytes(2, "little")


class FakeLink:
    address = "AA:BB:CC:DD:EE:01"

    def __init__(self, answer=b"", size=20):
        self.calls = []
        self.pieces = [answer[i : i + size] for i in range(0, len(answer), size)]

    async def subscribe(self, *characteristics, settle=0.0):
        self.calls.append(("subscribe", characteristics, settle))

    async def write(self, characteristic, data, *, response):
        self.calls.append(("write", characteristic, data, response))

    async def receive_some(self):
        if not self.pieces:
            raise CommunicationError("response_timeout")
        return self.pieces.pop(0)


def query(status, answer, size=20):
    link = FakeLink(answer, size)
    return asyncio.run(BleBmsClient(link).query(status)), link


def error_of(status, answer):
    with pytest.raises(CommunicationError) as caught:
        query(status, answer)
    return caught.value.code, caught.value.params.get("reason")


def test_the_requests_are_exactly_these():
    assert {name: status.request.hex() for name, status in framing.STATUS.items()} == {
        "power_queen": "000004011355aa17",
        "hysincere": "d2030000003ed7b9",
    }


def test_recorded_power_queen_answer():
    data, link = query("power_queen", POWER_QUEEN)
    assert data == POWER_QUEEN and len(data) == 105
    assert int.from_bytes(data[90:92], "little") == 35
    assert int.from_bytes(data[12:16], "little") == 26334
    assert link.calls == [
        ("subscribe", ("ffe1",), 0.0),
        ("write", "ffe1", bytes.fromhex("000004011355aa17"), False),
    ]


def test_built_hysincere_answer():
    data, link = query("hysincere", hysincere())
    assert len(data) == 124
    assert int.from_bytes(data[84:86], "big") == 381
    assert link.calls == [
        ("subscribe", ("fff1", "fff4"), 1.0),
        ("write", "fff2", bytes.fromhex("d2030000003ed7b9"), True),
    ]


@pytest.mark.parametrize("size", [1, 20, 200])
def test_the_size_of_the_pieces_does_not_matter(size):
    assert query("power_queen", POWER_QUEEN, size)[0] == POWER_QUEEN


@pytest.mark.parametrize(("status", "frame"), [("power_queen", POWER_QUEEN), ("hysincere", None)])
def test_broken_frames_are_errors(status, frame):
    frame = frame or hysincere()
    assert error_of(status, b"\x01" + frame[1:]) == ("frame_error", "head")
    wrong = bytes((frame[-1] ^ 1,))
    assert error_of(status, frame[:-1] + wrong) == ("frame_error", "checksum")
    changed = frame[:40] + bytes((frame[40] ^ 1,)) + frame[41:]
    assert error_of(status, changed) == ("frame_error", "checksum")
    assert error_of(status, frame + b"\x00") == ("frame_error", "size")
    assert error_of(status, frame[:-1]) == ("response_timeout", None)


def test_other_cell_count_is_refused():
    assert error_of("hysincere", hysincere(r49=4)) == ("frame_error", "cells")


def address(point, status="power_queen", offset=0, width=2):
    return PointAddress(point, {"command": status, "offset": offset}, width, "u16")


def test_one_request_for_all_points():
    reader = BleBmsReader()
    assert reader.addressing == "offset"
    points = [address("soc", offset=90), address("voltage", offset=12, width=4)]
    [request] = reader.plan(points, {})
    assert request.points == ("soc", "voltage")
    link = FakeLink(POWER_QUEEN)
    raw = asyncio.run(reader.read(BleBmsClient(link), request))
    assert raw == {"soc": b"\x23\x00", "voltage": POWER_QUEEN[12:16]}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"status": "other"}, "command_invalid"),
        ({"status": 7}, "command_invalid"),
        ({"status": ["power_queen"]}, "command_invalid"),
        ({"offset": -1}, "offset_invalid"),
        ({"offset": "3"}, "offset_invalid"),
        ({"offset": 104}, "offset_invalid"),
        ({"status": "hysincere", "offset": 123}, "offset_invalid"),
    ],
)
def test_wrong_addresses(change, code):
    with pytest.raises(ValueError, match=code):
        BleBmsReader().plan([address("x", **change)], {})


def test_the_adapter():
    adapter = BleBmsAdapter()
    link = FakeLink()
    assert isinstance(adapter.client("ble_bms", link), BleBmsClient)
    assert isinstance(adapter.reader("ble_bms"), BleBmsReader)
    assert adapter.reader("daly") is None
    with pytest.raises(ValueError):
        adapter.client("daly", link)


class FailingLink(FakeLink):
    """`codes`: how the first attempts end, after a part of the answer."""

    def __init__(self, codes):
        super().__init__(POWER_QUEEN)
        self.codes = list(codes)
        self.count = 0

    async def receive_some(self):
        self.count += 1
        if self.codes and self.count % 2 == 0:
            raise CommunicationError(self.codes.pop(0))
        if self.codes:
            return b"\x00\x00"
        return POWER_QUEEN


def test_asks_again_after_a_failed_connection():
    link = FailingLink(["connect_failed"])
    assert asyncio.run(BleBmsClient(link).query("power_queen")) == POWER_QUEEN
    assert [call[0] for call in link.calls] == ["subscribe", "write"] * 2


@pytest.mark.parametrize(
    ("codes", "attempts"),
    [
        (["connect_failed", "connect_failed", "connect_failed"], 2),
        (["device_not_found"], 1),
        (["response_timeout"], 1),
        (["connect_failed", "device_not_found"], 2),
    ],
)
def test_asks_twice_at_most(codes, attempts):
    link = FailingLink(codes)
    with pytest.raises(CommunicationError) as caught:
        asyncio.run(BleBmsClient(link).query("power_queen"))
    assert caught.value.code == codes[attempts - 1]
    assert len(link.calls) == 2 * attempts
