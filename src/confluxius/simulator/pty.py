"""RTU slave behind a pseudo terminal (Linux): a serial port without hardware."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import Awaitable, Callable, Sequence

from confluxius.core.clock import SystemClock
from confluxius.core.transport import byte_seconds
from confluxius.simulator.rtu import RtuSimulator, StreamTransport
from confluxius.simulator.slave import ModbusSlave

_STOP_POLL = 0.05


def serve_pty(
    slaves: Sequence[ModbusSlave],
    *,
    baudrate: int,
    bytesize: int = 8,
    parity: str = "N",
    stopbits: int = 1,
    serve: Callable[[StreamTransport], Awaitable[None]] | None = None,
) -> tuple[str, threading.Event]:
    """Open a pseudo terminal and serve RTU on it in a daemon thread with wire timing.

    `serve`, if given, answers instead of the RTU slaves (for another protocol).
    Returns the path of the slave side and an event that stops the thread."""
    import tty  # POSIX only

    master, slave_fd = os.openpty()
    try:
        tty.setraw(slave_fd)
        os.set_blocking(master, False)
        path = os.ttyname(slave_fd)
        stop = threading.Event()
        per_byte = byte_seconds(baudrate, bytesize, parity, stopbits)
        thread = threading.Thread(
            target=_run,
            args=(master, slave_fd, list(slaves), per_byte, stop, serve),
            name="confluxius-simulator-pty",
            daemon=True,
        )
        thread.start()
    except BaseException:
        os.close(master)
        os.close(slave_fd)
        raise
    return path, stop


def _run(
    master: int,
    slave_fd: int,
    slaves: list[ModbusSlave],
    per_byte: float,
    stop: threading.Event,
    serve: Callable[[StreamTransport], Awaitable[None]] | None,
) -> None:
    try:
        asyncio.run(_serve(master, slaves, per_byte, stop, serve))
    finally:
        os.close(master)
        os.close(slave_fd)


async def _serve(
    master: int,
    slaves: list[ModbusSlave],
    per_byte: float,
    stop: threading.Event,
    serve: Callable[[StreamTransport], Awaitable[None]] | None,
) -> None:
    loop = asyncio.get_running_loop()
    clock = SystemClock()
    reader = asyncio.StreamReader()

    def readable() -> None:
        try:
            data = os.read(master, 4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if data:
            reader.feed_data(data)
        else:
            loop.remove_reader(master)
            reader.feed_eof()

    async def send(data: bytes) -> None:
        view = memoryview(data)
        while view:
            try:
                view = view[os.write(master, view) :]
            except BlockingIOError:
                await asyncio.sleep(0.001)

    loop.add_reader(master, readable)
    transport = StreamTransport(clock, reader, send, per_byte)
    server = serve if serve is not None else RtuSimulator(clock, slaves).serve
    task = asyncio.create_task(server(transport))
    try:
        while not stop.is_set() and not task.done():
            await asyncio.sleep(_STOP_POLL)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        with contextlib.suppress(Exception):
            loop.remove_reader(master)
