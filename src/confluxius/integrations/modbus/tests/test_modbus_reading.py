import asyncio
import struct

import pytest

from confluxius.integrations.modbus.client import ModbusClient
from confluxius.integrations.modbus.plugin import ModbusAdapter
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.plugin_api import CommunicationError, PointAddress, ReadSplit
from confluxius.simulator.slave import ModbusSlave


def addr(point, address, width=1, table="holding", decode_type="u16"):
    return PointAddress(
        point=point,
        address={"table": table, "address": address},
        width=width,
        decode_type=decode_type,
    )


def plan(points, **options):
    return [
        (r.data["table"], r.data["start"], r.data["count"], r.points)
        for r in ModbusReader().plan(points, options)
    ]


def test_close_points_share_a_block():
    assert plan([addr("a", 10), addr("b", 12, 2)]) == [("holding", 10, 4, ("a", "b"))]


def test_gap_larger_than_max_gap_splits():
    assert plan([addr("a", 10), addr("b", 30)], max_gap=8) == [
        ("holding", 10, 1, ("a",)),
        ("holding", 30, 1, ("b",)),
    ]


def test_block_limit_125_registers():
    points = [addr(f"p{i}", i * 2, 2) for i in range(70)]  # 140 registers
    blocks = plan(points)
    assert [b[2] for b in blocks] == [124, 16]


def test_tables_never_mix():
    assert plan([addr("a", 1), addr("b", 2, table="input")]) == [
        ("holding", 1, 1, ("a",)),
        ("input", 2, 1, ("b",)),
    ]


def test_no_read_together_splits():
    blocks = plan([addr("a", 1), addr("b", 2)], no_read_together=[["a", "b"]])
    assert len(blocks) == 2


def test_coils_use_bit_limits():
    points = [addr(f"c{i}", i, table="coil", decode_type="bool") for i in range(2100)]
    assert [b[2] for b in plan(points, max_gap=0)] == [2000, 100]


def test_read_together_forces_one_block_beyond_the_gap():
    points = [addr("a", 10), addr("b", 40)]
    assert plan(points, read_together=[["a", "b"]]) == [("holding", 10, 31, ("a", "b"))]


def test_read_together_too_far_raises():
    points = [addr("a", 0), addr("b", 200)]
    with pytest.raises(ValueError, match="read_together_too_far"):
        ModbusReader().plan(points, {"read_together": [["a", "b"]]})


def test_read_together_against_no_read_together_raises():
    points = [addr("a", 0), addr("b", 1)]
    with pytest.raises(ValueError, match="read_together_too_far"):
        ModbusReader().plan(
            points, {"read_together": [["a", "b"]], "no_read_together": [["a", "b"]]}
        )


def test_read_together_across_tables_raises():
    points = [addr("a", 1), addr("b", 2, table="input")]
    with pytest.raises(ValueError, match="read_together_too_far"):
        ModbusReader().plan(points, {"read_together": [["a", "b"]]})


def test_members_carry_offset_and_width():
    request = ModbusReader().plan([addr("a", 10), addr("b", 12, 2)], {})[0]
    assert request.key == "holding:10"
    assert request.data["members"] == (("a", 0, 1), ("b", 2, 2))


# --- reading against an in-memory unit ---------------------------------------------------


class SlaveLink:
    """Modbus TCP link answering from an in-memory unit; optionally never answers."""

    def __init__(self, slave, *, silent=False):
        self.address = str(slave.unit)
        self.slave = slave
        self.silent = silent
        self.buffer = b""

    async def send(self, data):
        txid, _, _, unit = struct.unpack(">HHHB", data[:7])
        pdu = self.slave.handle(bytes(data[7:]))
        self.buffer += struct.pack(">HHHB", txid, 0, len(pdu) + 1, unit) + pdu

    async def receive(self, size):
        if self.silent or len(self.buffer) < size:
            raise CommunicationError("response_timeout")
        out, self.buffer = self.buffer[:size], self.buffer[size:]
        return out


async def read_all_async(slave, points, *, silent=False, **options):
    adapter = ModbusAdapter()
    reader = adapter.reader("modbus_tcp")
    client = adapter.client("modbus_tcp", SlaveLink(slave, silent=silent))
    result = {}
    for request in reader.plan(points, options):
        result.update(await reader.read(client, request))
    return result


def read_all(slave, points, **kwargs):
    return asyncio.run(read_all_async(slave, points, **kwargs))


def test_read_returns_words_per_point():
    slave = ModbusSlave(1, holding={10: 1, 11: 0, 12: 0x41BB, 13: 0x3333})
    result = read_all(slave, [addr("a", 10), addr("t", 12, 2, decode_type="f32")])
    assert result == {"a": (1,), "t": (0x41BB, 0x3333)}
    assert slave.requests == 1


def test_read_bits_from_coils_and_input_registers():
    slave = ModbusSlave(1, coils={0: True, 1: False}, inputs={5: 9})
    result = read_all(
        slave,
        [
            addr("c0", 0, table="coil", decode_type="bool"),
            addr("c1", 1, table="coil", decode_type="bool"),
            addr("i", 5, table="input"),
        ],
    )
    assert result == {"c0": (True,), "c1": (False,), "i": (9,)}


def test_exception_in_merged_block_splits_into_single_point_requests():
    slave = ModbusSlave(1, holding={10: 7, 12: 9})
    reader = ModbusReader()
    request = reader.plan([addr("a", 10), addr("gap", 11), addr("b", 12, 1)], {})[0]
    client = ModbusClient(SlaveLink(slave), tcp=True, transaction_ids=iter(range(1, 100)))
    with pytest.raises(ReadSplit) as caught:
        asyncio.run(reader.read(client, request))
    assert slave.requests == 1  # the reader reads nothing itself after the block
    parts = caught.value.requests
    assert [(p.key, p.points) for p in parts] == [
        ("holding:10", ("a",)),
        ("holding:11", ("gap",)),
        ("holding:12", ("b",)),
    ]
    # same data shape as plan produces for the point alone
    assert parts[2] == reader.plan([addr("b", 12)], {})[0]
    result = {}
    for part in parts:
        result.update(asyncio.run(reader.read(client, part)))
    assert result == {"a": (7,), "b": (9,)}


def test_a_split_keeps_a_read_together_set_in_one_request():
    # 13 is missing: the device refuses the block from 10 to 14
    slave = ModbusSlave(1, holding={10: 1, 11: 2, 12: 3, 14: 4})
    reader = ModbusReader()
    points = [addr("a", 10), addr("v", 11), addr("i", 12), addr("b", 14)]
    (request,) = reader.plan(points, {"read_together": [["v", "i"]]})
    client = ModbusClient(SlaveLink(slave), tcp=True, transaction_ids=iter(range(1, 100)))
    with pytest.raises(ReadSplit) as caught:
        asyncio.run(reader.read(client, request))
    parts = caught.value.requests
    assert [(p.key, p.points) for p in parts] == [
        ("holding:10", ("a",)),
        ("holding:11", ("v", "i")),  # one request, one moment
        ("holding:14", ("b",)),
    ]
    assert (
        parts[1] == reader.plan([addr("v", 11), addr("i", 12)], {"read_together": [["v", "i"]]})[0]
    )
    result = {}
    for part in parts:
        result.update(asyncio.run(reader.read(client, part)))
    assert result == {"a": (1,), "v": (2,), "i": (3,), "b": (4,)}


def test_a_refused_read_together_set_alone_is_not_split():
    slave = ModbusSlave(1, holding={10: 1})  # 11 is missing: the device refuses 10 to 11
    reader = ModbusReader()
    (request,) = reader.plan([addr("v", 10), addr("i", 11)], {"read_together": [["v", "i"]]})
    client = ModbusClient(SlaveLink(slave), tcp=True, transaction_ids=iter(range(1, 100)))
    assert asyncio.run(reader.read(client, request)) == {}


def test_exception_for_a_single_point_block_omits_it():
    slave = ModbusSlave(1, holding={10: 7})
    assert read_all(slave, [addr("missing", 99)]) == {}
    assert slave.requests == 1


def test_timeout_passes_through():
    slave = ModbusSlave(1, holding={10: 1})
    with pytest.raises(CommunicationError) as caught:
        read_all(slave, [addr("a", 10)], silent=True)
    assert caught.value.code == "response_timeout"


def test_adapter_has_readers_only_for_its_adapters():
    adapter = ModbusAdapter()
    assert adapter.reader("modbus_rtu").addressing == "register"
    assert adapter.reader("modbus_tcp").addressing == "register"
    assert adapter.reader("other") is None
