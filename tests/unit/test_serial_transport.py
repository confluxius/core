import asyncio
import os
import sys
import threading
import time

import pytest

from confluxius.transports.serial import SerialTransport


class FakePort:
    """Thread-safe stand-in for serial.Serial; bytes written to `incoming` can be read."""

    def __init__(self, seconds_per_byte=0.0):
        self.timeout = None
        self.incoming = bytearray()
        self.written = bytearray()
        self.lock = threading.Condition()
        self.cancelled = False
        self.cancel_calls = 0
        self.vanished = False
        self.closed = False
        self.seconds_per_byte = seconds_per_byte

    def open(self):
        pass

    def close(self):
        self.closed = True

    def write(self, data):
        if self.vanished:
            raise OSError(5, "secret path /dev/ttyUSB0")
        self.written += data

    def read(self, size):
        deadline = time.monotonic() + (self.timeout or 0)
        out = bytearray()
        while len(out) < size:
            with self.lock:
                if self.vanished:
                    raise OSError(5, "secret path /dev/ttyUSB0")
                if self.cancelled:
                    self.cancelled = False
                    break
                if self.incoming:
                    out.append(self.incoming.pop(0))
                    time.sleep(self.seconds_per_byte)
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.lock.wait(min(remaining, 0.01))
        return bytes(out)

    @property
    def in_waiting(self):
        with self.lock:
            return len(self.incoming)

    def reset_input_buffer(self):
        with self.lock:
            self.incoming.clear()

    def cancel_read(self):
        with self.lock:
            self.cancel_calls += 1
            self.cancelled = True
            self.lock.notify_all()

    def feed(self, data):
        with self.lock:
            self.incoming += data
            self.lock.notify_all()


class HangingPort(FakePort):
    """A port whose read ignores cancel_read until the test releases it."""

    def __init__(self):
        super().__init__()
        self.release = threading.Event()
        self.entered = threading.Event()

    def read(self, size):
        self.entered.set()
        self.release.wait(10.0)
        return b""

    def cancel_read(self):
        self.cancel_calls += 1


def serial_threads():
    return [t for t in threading.enumerate() if t.name.startswith("confluxius-serial")]


def test_write_read_and_close_end_the_thread():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        await transport.write(b"\x01\x03")
        port.feed(b"\x01\x03\x02")
        assert await transport.read(3, timeout=1.0) == b"\x01\x03\x02"
        assert bytes(port.written) == b"\x01\x03"
        assert await transport.close(timeout=2.0) is True
        assert port.closed

    asyncio.run(scenario())
    assert serial_threads() == []


def test_read_with_too_few_bytes_is_a_timeout():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        port.feed(b"\x01")
        with pytest.raises(TimeoutError):
            await transport.read(2, timeout=0.05)
        await transport.close(timeout=2.0)

    asyncio.run(scenario())
    assert serial_threads() == []


def test_close_interrupts_a_long_read():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        reader = asyncio.create_task(transport.read(10, timeout=60.0))
        await asyncio.sleep(0.05)
        started = time.monotonic()
        assert await transport.close(timeout=2.0) is True
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        assert time.monotonic() - started < 1.0

    asyncio.run(scenario())
    assert serial_threads() == []


def test_close_right_after_starting_a_read_does_not_wait_for_its_timeout():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        reader = asyncio.create_task(transport.read(10, timeout=60.0))
        await asyncio.sleep(0)  # the read job is queued; the worker may not have started it
        started = time.monotonic()
        assert await transport.close(timeout=2.0) is True
        await asyncio.gather(reader, return_exceptions=True)
        assert time.monotonic() - started < 1.0

    asyncio.run(scenario())
    assert serial_threads() == []


def test_vanished_port_raises_oserror_and_reopen_gets_a_fresh_thread():
    async def scenario():
        ports = [FakePort(), FakePort()]
        transport = SerialTransport("COM9", port_factory=lambda: ports.pop(0))
        await transport.open()
        first = serial_threads()
        assert len(first) == 1
        transport._run.port.vanished = True  # the test reaches into the run on purpose
        with pytest.raises(OSError) as raised:
            await transport.write(b"x")
        assert "secret" not in str(raised.value)
        await transport.close(timeout=2.0)
        await transport.open()
        assert len(serial_threads()) == 1 and serial_threads() != first
        await transport.close(timeout=2.0)

    asyncio.run(scenario())
    assert serial_threads() == []


def test_long_read_at_2400_baud_keeps_the_loop_responsive():
    async def scenario():
        per_byte = 10 / 2400
        port = FakePort(seconds_per_byte=per_byte)
        transport = SerialTransport("COM9", baudrate=2400, port_factory=lambda: port)
        await transport.open()
        port.feed(bytes(120))  # about 0.5 s on the wire
        lags = []

        async def ticker():
            while True:
                before = time.monotonic()
                await asyncio.sleep(0.01)
                lags.append(time.monotonic() - before - 0.01)

        tick = asyncio.create_task(ticker())
        assert len(await transport.read(120, timeout=5.0)) == 120
        tick.cancel()
        await asyncio.gather(tick, return_exceptions=True)
        await transport.close(timeout=2.0)
        assert max(lags) < 0.05

    asyncio.run(scenario())


def test_keys_for_the_windows_and_the_posix_style_on_every_system():
    async def scenario():
        windows = SerialTransport(
            r"\\.\com3", hardware_id="FTDI-1", port_factory=FakePort, windows=True
        )
        posix = SerialTransport(
            "/dev/ttyS9", hardware_id="FTDI-1", port_factory=FakePort, windows=False
        )
        try:
            assert windows.keys == {"serial:COM3", "hwid:ftdi-1"}
            assert posix.keys == {f"serial:{os.path.realpath('/dev/ttyS9')}", "hwid:ftdi-1"}
        finally:
            await windows.close(timeout=1.0)  # never opened: nothing to end
            await posix.close(timeout=1.0)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX paths")
def test_symlinked_device_has_the_same_key(tmp_path):
    target = tmp_path / "ttyS9"
    target.write_text("")
    link = tmp_path / "by-id-link"
    link.symlink_to(target)
    assert SerialTransport(str(link)).keys == SerialTransport(str(target)).keys


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals and flock are POSIX")
def test_real_pty_is_locked_against_a_second_opener():
    async def scenario():
        master, slave = os.openpty()
        path = os.ttyname(slave)
        first = SerialTransport(path, baudrate=9600)
        second = SerialTransport(path, baudrate=9600)
        try:
            await first.open()
            with pytest.raises(OSError):
                await second.open()
            os.write(master, b"\x55\xaa")
            assert await first.read(2, timeout=1.0) == b"\x55\xaa"
            if os.geteuid() != 0:  # root ignores TIOCEXCL
                with pytest.raises(OSError):
                    os.close(os.open(path, os.O_RDWR | os.O_NOCTTY))
        finally:
            await first.close(timeout=2.0)
            await second.close(timeout=2.0)
            os.close(slave)
            os.close(master)

    asyncio.run(scenario())
    assert serial_threads() == []


# --- beyond the plan ------------------------------------------------------------------


def test_open_of_a_missing_port_is_an_oserror_without_text_and_ends_the_thread():
    async def scenario():
        device = "COM250" if sys.platform == "win32" else "/dev/confluxius-no-such-port"
        transport = SerialTransport(device)
        with pytest.raises(OSError) as raised:
            await transport.open()
        assert "COM250" not in str(raised.value) and "confluxius-no-such" not in str(raised.value)
        assert await transport.close(timeout=2.0) is True

    asyncio.run(scenario())
    assert serial_threads() == []


def test_failing_open_closes_the_port_and_ends_the_thread():
    class FailingPort(FakePort):
        def open(self):
            raise OSError(2, "secret path")

    async def scenario():
        port = FailingPort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        with pytest.raises(OSError) as raised:
            await transport.open()
        assert "secret" not in str(raised.value) and raised.value.__cause__ is None
        assert port.closed
        assert await transport.close(timeout=2.0) is True

    asyncio.run(scenario())
    assert serial_threads() == []


def test_concurrent_and_repeated_close_are_idempotent():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        results = await asyncio.gather(
            transport.close(timeout=2.0), transport.close(timeout=2.0), transport.close(timeout=2.0)
        )
        assert results == [True, True, True]
        assert await transport.close(timeout=2.0) is True

    asyncio.run(scenario())
    assert serial_threads() == []


def test_close_during_open_leaves_no_thread_and_open_fails():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        opening = asyncio.create_task(transport.open())
        await asyncio.sleep(0)
        await transport.close(timeout=2.0)
        await asyncio.gather(opening, return_exceptions=True)
        assert await transport.close(timeout=2.0) is True

    asyncio.run(scenario())
    assert serial_threads() == []


def test_calls_after_close_fail_at_once_instead_of_waiting():
    async def scenario():
        transport = SerialTransport("COM9", port_factory=FakePort)
        await transport.open()
        await transport.close(timeout=2.0)
        for call in (
            transport.write(b"x"),
            transport.read(1, timeout=60.0),
            transport.read_some(60.0),
            transport.discard_input(),
        ):
            with pytest.raises(OSError):
                await asyncio.wait_for(call, 1.0)

    asyncio.run(scenario())


def test_cancelled_read_interrupts_the_port_and_does_not_break_the_next_read():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        reader = asyncio.create_task(transport.read(5, timeout=60.0))
        await asyncio.sleep(0.1)
        started = time.monotonic()
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        await transport.discard_input()  # runs only after the interrupted read has ended
        assert time.monotonic() - started < 1.0
        assert port.cancel_calls == 1
        port.feed(b"ab")
        assert await transport.read(2, timeout=1.0) == b"ab"
        await transport.close(timeout=2.0)

    asyncio.run(scenario())
    assert serial_threads() == []


def test_cancelling_a_read_that_never_started_does_not_interrupt_the_next_one():
    async def scenario():
        port = HangingPort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        first = asyncio.create_task(transport.read(1, timeout=60.0))
        while not port.entered.is_set():
            await asyncio.sleep(0.01)
        second = asyncio.create_task(transport.read(1, timeout=60.0))  # waits behind the first
        await asyncio.sleep(0.05)
        second.cancel()
        await asyncio.gather(second, return_exceptions=True)
        assert port.cancel_calls == 0  # nothing was running for the second
        port.release.set()
        with pytest.raises(TimeoutError):
            await first
        await transport.close(timeout=2.0)

    asyncio.run(scenario())
    assert serial_threads() == []


def test_read_some_returns_what_is_buffered_or_empty():
    async def scenario():
        port = FakePort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        assert await transport.read_some(0.0) == b""
        assert await transport.read_some(0.05) == b""
        port.feed(b"abcd")
        assert await transport.read_some(1.0) == b"abcd"
        port.feed(b"x")
        assert await transport.read_some(0.0) == b"x"
        port.feed(b"zz")
        await transport.discard_input()
        assert port.in_waiting == 0
        port.feed(b"yy")
        await transport.drain_input()
        assert port.in_waiting == 0
        await transport.close(timeout=2.0)

    asyncio.run(scenario())


def test_hanging_worker_makes_close_false_fails_waiters_and_never_touches_the_successor():
    async def scenario():
        old, new = HangingPort(), FakePort()
        ports = [old, new]
        transport = SerialTransport("COM9", port_factory=lambda: ports.pop(0))
        await transport.open()
        stuck = asyncio.create_task(transport.read(1, timeout=60.0))
        queued = asyncio.create_task(transport.write(b"x"))
        while not old.entered.is_set():
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert await transport.close(timeout=0.2) is False
        for task in (stuck, queued):
            with pytest.raises(OSError):
                await asyncio.wait_for(task, 1.0)
        await transport.open()  # a new run with a new thread
        new.feed(b"ok")
        assert await transport.read(2, timeout=1.0) == b"ok"
        old.release.set()  # the old thread wakes up and finishes its own run
        await asyncio.sleep(0.2)
        assert old.closed and not new.closed
        assert await transport.close(timeout=2.0) is True
        assert new.closed

    asyncio.run(scenario())
    assert serial_threads() == []


def test_the_default_port_has_a_finite_write_timeout():
    from confluxius.transports.serial import _default_port_factory

    port = _default_port_factory("COM1", 2400, 8, "N", 1)
    assert port.write_timeout is not None
    assert 256 * (10 / 2400) < port.write_timeout < 30.0  # a full frame fits, a hang is bounded


def test_same_timeout_is_assigned_to_the_port_only_once():
    class CountingPort(FakePort):
        sets = 0

        @property
        def timeout(self):
            return self._timeout

        @timeout.setter
        def timeout(self, value):
            type(self).sets += 1
            self._timeout = value

    async def scenario():
        port = CountingPort()
        transport = SerialTransport("COM9", port_factory=lambda: port)
        await transport.open()
        baseline = CountingPort.sets
        await transport.read_some(0.05)
        await transport.read_some(0.05)
        assert CountingPort.sets - baseline == 1
        port.feed(b"ab")
        assert await transport.read(2, timeout=0.05) == b"ab"
        assert CountingPort.sets - baseline == 1
        await transport.close(timeout=2.0)

    asyncio.run(scenario())


def test_line_errors_come_from_the_counters_of_the_driver(monkeypatch):
    import struct

    from confluxius.transports import serial as module

    class Port:
        def fileno(self):
            return 7

    fields = [0] * 20
    fields[6], fields[8], fields[9] = 12, 3, 1  # frame, parity, break

    class Fcntl:
        @staticmethod
        def ioctl(fd, request, buffer):
            assert (fd, request, len(buffer)) == (7, 0x545D, 80)
            return struct.pack("20i", *fields)

    monkeypatch.setattr(module.sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "fcntl", Fcntl)
    assert module._line_counts(Port()) == {"frame": 12, "parity": 3, "break": 1}


def test_line_errors_are_unknown_where_the_driver_has_no_counters(monkeypatch):
    from confluxius.transports import serial as module

    class Port:
        def fileno(self):
            raise OSError(25)

    monkeypatch.setattr(module.sys, "platform", "linux")
    assert module._line_counts(Port()) is None
    monkeypatch.setattr(module.sys, "platform", "win32")
    assert module._line_counts(Port()) is None
