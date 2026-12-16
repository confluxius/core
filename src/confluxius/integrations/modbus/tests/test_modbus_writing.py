import asyncio
import struct

import pytest

from confluxius.integrations.modbus.plugin import ModbusAdapter
from confluxius.plugin_api import CommunicationError, WriteRefused
from confluxius.simulator.slave import ModbusSlave


class SlaveLink:
    """Modbus TCP link answering from an in-memory unit; records the request PDUs."""

    def __init__(self, slave):
        self.address = str(slave.unit)
        self.slave = slave
        self.buffer = b""
        self.pdus = []

    async def send(self, data):
        txid, _, _, unit = struct.unpack(">HHHB", data[:7])
        self.pdus.append(bytes(data[7:]))
        pdu = self.slave.handle(bytes(data[7:]))
        self.buffer += struct.pack(">HHHB", txid, 0, len(pdu) + 1, unit) + pdu

    async def receive(self, size):
        if len(self.buffer) < size:
            raise CommunicationError("response_timeout")
        out, self.buffer = self.buffer[:size], self.buffer[size:]
        return out


class DeviceBusySlave(ModbusSlave):
    """Answers every request with Modbus exception 04 (device failure)."""

    def handle(self, pdu):
        return bytes((pdu[0] | 0x80, 4))


def write(slave, address, data):
    adapter = ModbusAdapter()
    link = SlaveLink(slave)
    writer = adapter.writer("modbus_tcp")
    asyncio.run(writer.write(adapter.client("modbus_tcp", link), address, data))
    return link.pdus


def test_adapter_has_a_writer_for_both_modbus_adapters_only():
    adapter = ModbusAdapter()
    assert adapter.writer("modbus_tcp") is adapter.writer("modbus_rtu")
    assert adapter.writer("modbus_tcp").addressing == "register"
    assert adapter.writer("other") is None


def test_one_word_uses_function_06_at_the_address():
    slave = ModbusSlave(1, holding={7: 0, 8: 0})
    pdus = write(slave, {"address": 7}, (1234,))
    assert [p[0] for p in pdus] == [6]
    assert slave.holding == {7: 1234, 8: 0}


def test_two_words_use_function_16():
    slave = ModbusSlave(1, holding={7: 0, 8: 0, 9: 5})
    pdus = write(slave, {"table": "holding", "address": 7}, (0x41BB, 0x3333))
    assert [p[0] for p in pdus] == [16]
    assert slave.holding == {7: 0x41BB, 8: 0x3333, 9: 5}


@pytest.mark.parametrize("value", [True, False])
def test_bit_uses_function_05(value):
    slave = ModbusSlave(1, coils={3: not value})
    pdus = write(slave, {"table": "coil", "address": 3}, value)
    assert [p[0] for p in pdus] == [5]
    assert slave.coils == {3: value}


@pytest.mark.parametrize(
    ("address", "data"),
    [
        ({"table": "input", "address": 0}, (1,)),
        ({"table": "discrete", "address": 0}, True),
        ({"table": "input", "address": 0}, True),
        ({"table": "discrete", "address": 0}, (1,)),
        ({"address": 0}, True),
        ({"table": "holding", "address": 0}, True),
        ({"table": "coil", "address": 0}, (1,)),
        ({"address": 0}, ()),
    ],
)
def test_wrong_table_or_data_shape_is_refused_before_sending(address, data):
    slave = ModbusSlave(1, holding={0: 0}, coils={0: False}, inputs={0: 0}, discrete={0: False})
    adapter = ModbusAdapter()
    link = SlaveLink(slave)
    with pytest.raises(ValueError):
        asyncio.run(
            adapter.writer("modbus_tcp").write(adapter.client("modbus_tcp", link), address, data)
        )
    assert link.pdus == []
    assert slave.requests == 0


@pytest.mark.parametrize(
    ("address", "data", "code"),
    [
        ({"address": 99}, (1,), "device_rejected_address"),
        ({"address": 99}, (1, 2), "device_rejected_address"),
        ({"table": "coil", "address": 99}, True, "device_rejected_address"),
    ],
)
def test_device_exception_becomes_a_refusal(address, data, code):
    with pytest.raises(WriteRefused) as raised:
        write(ModbusSlave(1, holding={0: 0}, coils={0: False}), address, data)
    assert raised.value.code == code


def test_exception_01_and_03_map_to_function_and_value():
    class Fixed(ModbusSlave):
        def __init__(self, code):
            super().__init__(1)
            self.code = code

        def handle(self, pdu):
            return bytes((pdu[0] | 0x80, self.code))

    for code, name in ((1, "device_rejected_function"), (3, "device_rejected_value")):
        with pytest.raises(WriteRefused) as raised:
            write(Fixed(code), {"address": 0}, (1,))
        assert raised.value.code == name


def test_exception_04_stays_a_communication_error():
    with pytest.raises(CommunicationError) as raised:
        write(DeviceBusySlave(1), {"address": 0}, (1,))
    assert raised.value.code == "device_exception"
    assert raised.value.params["exception"] == 4


def test_communication_errors_other_than_exceptions_pass_through():
    class Silent:
        address = "1"

        async def send(self, data):
            pass

        async def receive(self, size):
            raise CommunicationError("response_timeout")

    adapter = ModbusAdapter()
    with pytest.raises(CommunicationError) as raised:
        asyncio.run(
            adapter.writer("modbus_tcp").write(
                adapter.client("modbus_tcp", Silent()), {"address": 0}, (1,)
            )
        )
    assert raised.value.code == "response_timeout"
