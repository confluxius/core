# src/confluxius/integrations/modbus/tests/test_modbus_client.py
import asyncio

import pytest

from confluxius.integrations.modbus.client import ModbusClient
from confluxius.integrations.modbus.plugin import ModbusAdapter
from confluxius.plugin_api import CommunicationError

H = bytes.fromhex


class ScriptedLink:
    """Link that returns prepared answer bytes and records what was sent."""

    def __init__(self, address, answer):
        self.address = address
        self.answer = bytearray(answer)
        self.sent = []

    async def send(self, data):
        self.sent.append(bytes(data))

    async def receive(self, size):
        if len(self.answer) < size:
            raise CommunicationError("response_timeout")
        out, self.answer = bytes(self.answer[:size]), self.answer[size:]
        return out


def run(coro):
    return asyncio.run(coro)


def test_rtu_read_holding_registers():
    link = ScriptedLink("17", H("11 03 06 AE 41 56 52 43 40 49 AD"))
    values = run(ModbusClient(link, tcp=False).read_holding_registers(0x6B, 3))
    assert link.sent == [H("11 03 00 6B 00 03 76 87")]
    assert values == (0xAE41, 0x5652, 0x4340)


def test_rtu_exception_answer():
    from confluxius.integrations.modbus.framing import crc16

    answer = H("11 83 02") + crc16(H("11 83 02"))
    with pytest.raises(CommunicationError) as raised:
        run(ModbusClient(ScriptedLink("17", answer), tcp=False).read_holding_registers(0, 1))
    assert raised.value.code == "device_exception"
    assert raised.value.params == {"function": 3, "exception": 2}


def test_rtu_answer_from_another_unit_is_a_frame_error():
    with pytest.raises(CommunicationError) as raised:
        run(
            ModbusClient(
                ScriptedLink("18", H("11 03 06 AE 41 56 52 43 40 49 AD")), tcp=False
            ).read_holding_registers(0x6B, 3)
        )
    assert raised.value.code == "frame_error"


def test_invalid_unit_address():
    for address in ("0", "248", "x"):
        with pytest.raises(CommunicationError) as raised:
            ModbusClient(ScriptedLink(address, b""), tcp=False)
        assert raised.value.code == "invalid_address"


def test_tcp_skips_a_frame_with_a_foreign_transaction_id():
    stale = H("00 07 00 00 00 05 11 03 02 00 01")
    fresh = H("00 01 00 00 00 05 11 03 02 00 2A")
    link = ScriptedLink("17", stale + fresh)
    values = run(
        ModbusClient(link, tcp=True, transaction_ids=iter([1])).read_holding_registers(0, 1)
    )
    assert values == (42,)
    assert link.sent == [H("00 01 00 00 00 06 11 03 00 00 00 01")]


def test_tcp_answer_with_a_foreign_unit_is_a_frame_error():
    link = ScriptedLink("17", H("00 01 00 00 00 05 12 03 02 00 2A"))  # unit 0x12, we talk to 0x11
    with pytest.raises(CommunicationError) as raised:
        run(ModbusClient(link, tcp=True, transaction_ids=iter([1])).read_holding_registers(0, 1))
    assert raised.value.code == "frame_error"
    assert raised.value.params == {"reason": "unit"}


def test_tcp_transaction_numbers_wrap_to_one_after_0xffff():
    answers = H("FF FF 00 00 00 05 11 03 02 00 2A") + H("00 01 00 00 00 05 11 03 02 00 2B")
    link = ScriptedLink("17", answers)
    client = ModbusClient(link, tcp=True, transaction_ids=iter([65535, 65536]))
    assert run(client.read_holding_registers(0, 1)) == (42,)
    assert run(client.read_holding_registers(0, 1)) == (43,)
    assert [frame[:2] for frame in link.sent] == [H("FF FF"), H("00 01")]


def test_adapter_hands_out_clients_for_both_framings():
    adapter = ModbusAdapter()
    assert isinstance(adapter.client("modbus_rtu", ScriptedLink("1", b"")), ModbusClient)
    assert isinstance(adapter.client("modbus_tcp", ScriptedLink("1", b"")), ModbusClient)
    with pytest.raises(ValueError):
        adapter.client("other", ScriptedLink("1", b""))


def test_tcp_gives_up_after_three_foreign_frames():
    stale = [H(f"00 0{n} 00 00 00 05 11 03 02 00 01") for n in (5, 6, 7, 8)]
    link = ScriptedLink("17", b"".join(stale) + H("00 01 00 00 00 05 11 03 02 00 2A"))
    with pytest.raises(CommunicationError) as raised:
        run(ModbusClient(link, tcp=True, transaction_ids=iter([1])).read_holding_registers(0, 1))
    assert raised.value.params == {"reason": "transaction"}


def test_rtu_answer_with_wrong_function_is_a_frame_error():
    from confluxius.integrations.modbus.framing import crc16

    answer = H("11 04 02 00 2A")
    answer += crc16(answer)
    with pytest.raises(CommunicationError) as raised:
        run(ModbusClient(ScriptedLink("17", answer), tcp=False).read_holding_registers(0, 1))
    assert raised.value.params == {"reason": "function"}


def test_rtu_answer_with_wrong_checksum_is_a_frame_error():
    with pytest.raises(CommunicationError) as raised:
        run(
            ModbusClient(
                ScriptedLink("17", H("11 03 06 AE 41 56 52 43 40 49 AE")), tcp=False
            ).read_holding_registers(0x6B, 3)
        )
    assert raised.value.params == {"reason": "crc"}


def test_write_answer_must_echo_the_request():
    from confluxius.integrations.modbus.framing import crc16

    good = H("11 06 00 01 00 03")
    other = H("11 06 00 02 00 03")
    link = ScriptedLink("17", good + crc16(good))
    run(ModbusClient(link, tcp=False).write_register(1, 3))
    link = ScriptedLink("17", other + crc16(other))
    with pytest.raises(CommunicationError) as raised:
        run(ModbusClient(link, tcp=False).write_register(1, 3))
    assert raised.value.code == "frame_error"


def test_request_beyond_limits_is_a_caller_error_and_no_device_failure():
    from confluxius.core.clock import FakeClock
    from confluxius.core.request_queue import RequestQueue
    from confluxius.core.session import Session, SessionLimits
    from confluxius.plugin_api import Priority
    from confluxius.transports.memory import MemoryTransport

    class Health:
        def __init__(self):
            self.records = []

        def record(self, device, success):
            self.records.append((device, success))

        def blocked_for(self, device):
            return 0.0

    async def scenario():
        clock = FakeClock()
        ours, peer = MemoryTransport.pair(clock)
        limits = SessionLimits(
            response_timeout=1.0, frame_gap=0.0, max_requests=2, contiguous_max_requests=5
        )
        health = Health()
        session = Session(clock, ours, RequestQueue(clock), limits, health=health)
        for call in (
            lambda c: c.read_holding_registers(0, 126),
            lambda c: c.write_registers(0, [0] * 124),
            lambda c: c.write_register(0, 1.5),
            lambda c: c.write_register(0, "1"),
            lambda c: c.read_coils("0", 1),
        ):
            with pytest.raises(ValueError):
                async with session.transaction("17", Priority.SCHEDULED) as link:
                    await call(ModbusClient(link, tcp=False))
        assert health.records == []
        with pytest.raises(TimeoutError):  # nothing was sent
            await peer.read(1, timeout=0.0)
        assert session.transactions == 5

    run(scenario())
