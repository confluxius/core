# tests/sim/test_simulator.py
import asyncio
import itertools
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from confluxius.core.clock import FakeClock, SystemClock
from confluxius.core.request_queue import RequestQueue
from confluxius.core.session import Session, SessionLimits
from confluxius.core.transport import byte_seconds
from confluxius.integrations.modbus.client import ModbusClient
from confluxius.integrations.modbus.framing import read_request
from confluxius.plugin_api import CommunicationError, Priority
from confluxius.simulator.rtu import RtuSimulator, StreamTransport
from confluxius.simulator.slave import Faults, ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from confluxius.transports.memory import MemoryTransport
from confluxius.transports.tcp import TcpTransport

LIMITS = SessionLimits(
    response_timeout=0.5, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


def test_slave_answers_and_raises_modbus_exceptions():
    slave = ModbusSlave(1, holding={0: 7, 1: 8})
    assert slave.handle(read_request(3, 0, 2)) == bytes.fromhex("03 04 00 07 00 08")
    assert slave.handle(read_request(3, 5, 1)) == bytes.fromhex("83 02")
    assert slave.handle(bytes.fromhex("2B 0E 01 00")) == bytes.fromhex("AB 01")


async def rtu_bench(clock, slaves, seconds_per_byte=0.0):
    ours, theirs = MemoryTransport.pair(clock, seconds_per_byte=seconds_per_byte)
    server = asyncio.create_task(RtuSimulator(clock, slaves).serve(theirs))
    session = Session(clock, ours, RequestQueue(clock), LIMITS)
    return session, server


async def read(session, unit, address, count):
    async with session.transaction(str(unit), Priority.SCHEDULED) as link:
        return await ModbusClient(link, tcp=False).read_holding_registers(address, count)


def test_rtu_round_trip_over_memory():
    async def scenario():
        clock = SystemClock()
        session, server = await rtu_bench(clock, [ModbusSlave(1, holding={0: 42})])
        assert await read(session, 1, 0, 1) == (42,)
        server.cancel()
        await asyncio.gather(server, return_exceptions=True)

    asyncio.run(scenario())


def test_slow_device_takes_its_wire_time():
    async def scenario():
        clock = FakeClock()
        per_byte = byte_seconds(2400, 8, "E", 1)
        holding = {i: i for i in range(125)}
        session, server = await rtu_bench(clock, [ModbusSlave(1, holding=holding)], per_byte)
        try:
            start = clock.monotonic()
            task = asyncio.create_task(read(session, 1, 0, 125))
            await clock.advance(5.0)
            assert len(await task) == 125
            # request 8 bytes plus answer 255 bytes at 11 bits and 2400 baud: about 1.2 s
            assert 1.1 < (clock.monotonic() - start) <= 5.0
        finally:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)

    asyncio.run(scenario())


class _Bridge:
    """The far end of a client's memory transport: its bytes go to a stream reader."""

    def __init__(self, reader):
        self._reader = reader

    def _feed(self, data):
        self._reader.feed_data(data)


def test_a_slow_wire_delivers_the_first_bytes_of_an_answer_before_the_whole_frame_is_out():
    async def scenario():
        clock = FakeClock()
        per_byte = byte_seconds(2400, 8, "N", 1)
        ours, _unused = MemoryTransport.pair(clock, seconds_per_byte=per_byte)
        reader = asyncio.StreamReader()
        ours._peer = _Bridge(reader)

        async def send(data):
            ours._feed(data)

        wire = StreamTransport(clock, reader, send, per_byte)
        slave = ModbusSlave(1, holding={i: i for i in range(125)})
        server = asyncio.create_task(RtuSimulator(clock, [slave]).serve(wire))
        limits = SessionLimits(
            response_timeout=1.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
        )
        session = Session(clock, ours, RequestQueue(clock), limits)
        try:
            start = clock.monotonic()
            task = asyncio.create_task(read(session, 1, 0, 120))  # 245 bytes: 1.02 s on the wire
            await clock.advance(5.0)
            assert len(await task) == 120  # the first two bytes arrived long before 1.0 s
            wire_time = clock.monotonic() - start
            assert 1.0 < wire_time <= 5.0  # the total wire time is unchanged
        finally:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("faults", "code"),
    [(Faults(silent=True), "response_timeout"), (Faults(corrupt=True), "frame_error")],
)
def test_faults_become_communication_errors(faults, code):
    async def scenario():
        clock = SystemClock()
        session, server = await rtu_bench(clock, [ModbusSlave(1, holding={0: 1}, faults=faults)])
        try:
            with pytest.raises(CommunicationError) as raised:
                await read(session, 1, 0, 1)
            assert raised.value.code == code
        finally:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)

    asyncio.run(scenario())


def test_late_rtu_answer_is_not_assigned_to_the_next_unit():
    async def scenario():
        clock = SystemClock()
        slaves = [
            ModbusSlave(1, holding={0: 111}, faults=Faults(late=0.7)),
            ModbusSlave(2, holding={0: 222}),
        ]
        session, server = await rtu_bench(clock, slaves)
        try:
            with pytest.raises(CommunicationError):
                await read(session, 1, 0, 1)
            results = []
            for _ in range(3):
                try:
                    results.append(await read(session, 2, 0, 1))
                except CommunicationError as error:
                    results.append(error.code)
                await asyncio.sleep(0.1)
            assert (111,) not in results and (222,) in results
        finally:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)

    asyncio.run(scenario())


def test_late_tcp_answer_is_discarded_by_the_flush():
    async def scenario():
        slaves = [ModbusSlave(1, holding={0: 5, 1: 6}, faults=Faults(late=0.6))]
        server = await serve_tcp(slaves, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        clock = SystemClock()
        transport = TcpTransport(clock, "127.0.0.1", port)
        await transport.open()
        session = Session(clock, transport, RequestQueue(clock), LIMITS)
        ids = itertools.repeat(1)  # same transaction id: only the flush can tell the answers apart

        async def tcp_read(address):
            async with session.transaction("1", Priority.SCHEDULED) as link:
                return await ModbusClient(
                    link, tcp=True, transaction_ids=ids
                ).read_holding_registers(address, 1)

        try:
            with pytest.raises(CommunicationError):
                await tcp_read(0)
            await asyncio.sleep(1.0)  # the late answer (0.6 s) is in the buffer by now
            assert await tcp_read(1) == (6,)
        finally:
            await transport.close(timeout=1.0)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_meter_sender_writes_telegrams_in_its_interval():
    async def scenario():
        from confluxius.simulator.meter import MeterSender

        clock = FakeClock()
        ours, theirs = MemoryTransport.pair(clock)
        sender = asyncio.create_task(MeterSender(clock, [b"T1", b"T2"], 2.0).run(theirs))
        await clock.advance(0)
        await clock.advance(2.0)
        assert await ours.read_some(timeout=0.0) == b"T1T2"
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX")
def test_pty_simulator_answers_through_the_serial_transport():
    async def scenario():
        from confluxius.simulator.pty import serve_pty
        from confluxius.transports.serial import SerialTransport

        path, stop = serve_pty([ModbusSlave(3, holding={0: 9})], baudrate=9600)
        transport = SerialTransport(path, baudrate=9600)
        clock = SystemClock()
        try:
            await transport.open()
            session = Session(clock, transport, RequestQueue(clock), LIMITS)
            assert await read(session, 3, 0, 1) == (9,)
        finally:
            await transport.close(timeout=2.0)
            stop.set()

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX")
def test_pty_simulator_paces_a_long_answer_at_2400_baud():
    async def scenario():
        from confluxius.simulator.pty import serve_pty
        from confluxius.transports.serial import SerialTransport

        holding = {i: i for i in range(125)}
        path, stop = serve_pty([ModbusSlave(3, holding=holding)], baudrate=2400)
        transport = SerialTransport(path, baudrate=2400)
        clock = SystemClock()
        limits = SessionLimits(
            response_timeout=1.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
        )
        try:
            await transport.open()
            session = Session(clock, transport, RequestQueue(clock), limits)
            assert len(await read(session, 3, 0, 120)) == 120  # 245 bytes: about 1.0 s
        finally:
            await transport.close(timeout=2.0)
            stop.set()

    asyncio.run(scenario())


def test_slave_writes_and_rejects_bad_requests():
    slave = ModbusSlave(1, holding={0: 0, 1: 0}, coils={0: False})
    assert slave.handle(bytes.fromhex("06 00 01 12 34")) == bytes.fromhex("06 00 01 12 34")
    assert slave.handle(read_request(3, 1, 1)) == bytes.fromhex("03 02 12 34")
    assert slave.handle(bytes.fromhex("10 00 00 00 02 04 00 01 00 02")) == bytes.fromhex(
        "10 00 00 00 02"
    )
    assert slave.handle(read_request(3, 0, 2)) == bytes.fromhex("03 04 00 01 00 02")
    assert slave.handle(bytes.fromhex("05 00 00 FF 00")) == bytes.fromhex("05 00 00 FF 00")
    assert slave.handle(read_request(1, 0, 1)) == bytes.fromhex("01 01 01")
    assert slave.handle(bytes.fromhex("06 00 09 00 01")) == bytes.fromhex("86 02")
    assert slave.handle(bytes.fromhex("03 00 00 00 00")) == bytes.fromhex("83 03")
    assert slave.handle(bytes.fromhex("03 00")) == bytes.fromhex("83 03")
    assert slave.requests == 9


def test_unknown_unit_and_bad_crc_get_no_answer():
    async def scenario():
        clock = SystemClock()
        ours, theirs = MemoryTransport.pair(clock)
        server = asyncio.create_task(
            RtuSimulator(clock, [ModbusSlave(1, holding={0: 1})]).serve(theirs)
        )
        try:
            from confluxius.integrations.modbus.framing import rtu_frame

            await ours.write(rtu_frame(2, read_request(3, 0, 1)))
            broken = rtu_frame(1, read_request(3, 0, 1))[:-1] + b"\x00"
            await ours.write(broken)
            assert await ours.read_some(timeout=0.2) == b""
            await ours.write(rtu_frame(1, read_request(3, 0, 1)))
            assert len(await ours.read(7, timeout=1.0)) == 7
        finally:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)

    asyncio.run(scenario())


def test_tcp_corrupt_answer_has_a_wrong_unit_and_rtu_mode_works():
    async def scenario():
        clock = SystemClock()
        slaves = [ModbusSlave(1, holding={0: 5}, faults=Faults(corrupt=True))]
        plain = await serve_tcp(slaves, "127.0.0.1", 0)
        gateway = await serve_tcp(
            [ModbusSlave(1, holding={0: 6})], "127.0.0.1", 0, rtu=True, seconds_per_byte=0.0005
        )
        transports = []
        try:
            for server, tcp in ((plain, True), (gateway, False)):
                port = server.sockets[0].getsockname()[1]
                transport = TcpTransport(clock, "127.0.0.1", port)
                transports.append(transport)
                await transport.open()
                session = Session(clock, transport, RequestQueue(clock), LIMITS)
                async with session.transaction("1", Priority.SCHEDULED) as link:
                    client = ModbusClient(link, tcp=tcp)
                    if tcp:
                        with pytest.raises(CommunicationError) as raised:
                            await client.read_holding_registers(0, 1)
                        assert raised.value.code == "frame_error"
                    else:
                        assert await client.read_holding_registers(0, 1) == (6,)
        finally:
            for transport in transports:
                await transport.close(timeout=1.0)
            for server in (plain, gateway):
                server.close()
                await server.wait_closed()

    asyncio.run(scenario())


def test_command_line_prints_its_endpoint():
    source = str(Path(__file__).resolve().parents[2] / "src")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "confluxius.simulator",
            "tcp",
            "--port",
            "0",
            "--units",
            "1",
            "--registers",
            "10",
        ],
        stdout=subprocess.PIPE,
        text=True,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(filter(None, [source, os.environ.get("PYTHONPATH")])),
        },
    )
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        line = json.loads(lines.get(timeout=20))  # a child that never prints fails the test
        assert line["host"] == "127.0.0.1" and line["port"] > 0
    finally:
        process.kill()
        process.communicate(timeout=10)
