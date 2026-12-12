"""Serial transport: one worker thread per open port, OS-level exclusive lock.

pyserial calls block, so every call runs in a thread owned by one *run* (port, job queue,
end event, flags). A reopened transport starts a new run with a new thread; a hanging old
thread only ever touches its own run. Text of pyserial or OS exceptions never leaves this
module: failures become `OSError(errno)`.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
import queue
import re
import struct
import sys
import threading
from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError
from dataclasses import dataclass
from typing import Any, Protocol

import serial

from confluxius.core.endpoints import hardware_key, serial_key
from confluxius.core.transport import byte_seconds

log = logging.getLogger(__name__)

_CLOSED = errno.EBADF
_READ_CHUNK_TIMEOUT = 0.0
_WRITE_FRAME_BYTES = 256  # the longest frame a write has to get out
_WRITE_MARGIN = 2.0  # seconds on top of the wire time of such a frame


class SerialPortLike(Protocol):
    """The part of `serial.Serial` that the transport uses."""

    timeout: float | None
    in_waiting: int

    def open(self) -> None: ...

    def close(self) -> None: ...

    def read(self, size: int) -> bytes: ...

    def write(self, data: bytes) -> int | None: ...

    def reset_input_buffer(self) -> None: ...

    def cancel_read(self) -> None: ...

    def fileno(self) -> int: ...


@dataclass
class _Job:
    work: Callable[[], Any]
    future: Future | None  # None for the final close job, whose outcome nobody awaits
    reads: bool = False
    final: bool = False


class _Run:
    """State of one open: nothing here is shared with an earlier or later run."""

    def __init__(self, port: SerialPortLike, locking: bool) -> None:
        self.port = port
        self.locking = locking  # default factory on POSIX: TIOCEXCL / TIOCNXCL
        self.locked = False
        self.jobs: queue.SimpleQueue[_Job | None] = queue.SimpleQueue()
        self.ended = threading.Event()
        self.lock = threading.Lock()
        self.closing = False
        self.reading: Future | None = None  # the read job the worker is inside of
        self.current: Future | None = None
        self.thread: threading.Thread | None = None

    def submit(self, work: Callable[[], Any], *, reads: bool = False) -> Future:
        future: Future = Future()
        with self.lock:
            if self.closing:
                future.set_exception(OSError(_CLOSED))
            else:
                self.jobs.put(_Job(work, future, reads))
        return future

    def begin_close(self) -> bool:
        """Stop accepting jobs, interrupt a running read, queue the close. False if done before."""
        with self.lock:
            if self.closing:
                return False
            self.closing = True
            if self.reading is not None:
                self._cancel_read()
            self.jobs.put(_Job(self._close_port, None, final=True))
            self.jobs.put(None)
        return True

    def cancel_read_of(self, future: Future) -> None:
        """The caller of a read gave up: drop it if not started, else interrupt the read."""
        with self.lock:
            if future.cancel():
                return
            if self.reading is future:
                self._cancel_read()

    def abandon(self) -> None:
        """The worker did not end in time: fail what waits for it so nothing waits forever."""
        with self.lock:
            keep: list[_Job | None] = []
            items: list[_Job | None] = []
            while True:
                try:
                    items.append(self.jobs.get_nowait())
                except queue.Empty:
                    break
            for item in items:
                if item is not None and not item.final:
                    _settle(item.future, error=OSError(_CLOSED))
                else:
                    keep.append(item)
            for item in keep:
                self.jobs.put(item)
            _settle(self.current, error=OSError(_CLOSED))

    def _cancel_read(self) -> None:
        with contextlib.suppress(Exception):  # the port may be gone; nothing to interrupt then
            self.port.cancel_read()

    def _close_port(self) -> None:
        if self.locked:
            _release_exclusive(self.port)
        with contextlib.suppress(Exception):  # closing never fails the caller
            self.port.close()


def _settle(
    future: Future | None, *, value: Any = None, error: BaseException | None = None
) -> None:
    if future is None:
        return
    try:
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(value)
    except InvalidStateError:  # cancelled or already failed by abandon()
        pass


def _set_timeout(port: SerialPortLike, timeout: float) -> None:
    """pyserial reconfigures the port on every assignment, so only a changed value is set."""
    if port.timeout != timeout:
        port.timeout = timeout


def _clean(exc: BaseException) -> OSError:
    """An OSError that carries only the errno of the cause, never its text."""
    return OSError(getattr(exc, "errno", None))


def _lock_exclusive(port: SerialPortLike) -> None:
    import fcntl
    import termios

    fcntl.ioctl(port.fileno(), termios.TIOCEXCL)


# TIOCGICOUNT fills struct serial_icounter_struct: cts, dsr, rng, dcd, rx, tx, frame, overrun,
# parity, brk, buf_overrun and nine reserved ints
_TIOCGICOUNT = 0x545D
_ICOUNT_INTS = 20
_COUNTED = {"frame": 6, "parity": 8, "break": 9}


def _line_counts(port: SerialPortLike) -> dict[str, int] | None:
    """The frame, parity and break errors the Linux driver counted on this port so far; None
    elsewhere, and where the driver keeps no counters (a pseudo terminal, some USB adapters)."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import fcntl

        raw = fcntl.ioctl(port.fileno(), _TIOCGICOUNT, bytes(4 * _ICOUNT_INTS))
        fields = struct.unpack(f"{_ICOUNT_INTS}i", raw)
    except (ImportError, OSError, ValueError, struct.error):
        return None
    return {name: fields[index] for name, index in _COUNTED.items()}


def _release_exclusive(port: SerialPortLike) -> None:
    with contextlib.suppress(Exception):  # best effort
        import fcntl
        import termios

        fcntl.ioctl(port.fileno(), termios.TIOCNXCL)


def _begin(run: _Run, job: _Job) -> bool:
    """Take a job under the lock; False when it is not to run (closing, or cancelled)."""
    with run.lock:
        if run.closing and not job.final:
            _settle(job.future, error=OSError(_CLOSED))
            return False
        if job.future is not None:
            if not job.future.set_running_or_notify_cancel():
                return False
            run.current = job.future
            if job.reads:
                run.reading = job.future
    return True


def _execute(run: _Run, job: _Job) -> None:
    value: Any = None
    error: BaseException | None = None
    try:
        value = job.work()
    # converted, text dropped
    except Exception as exc:  # noqa: BLE001
        error = _clean(exc)
    finally:
        with run.lock:
            run.reading = None
            run.current = None
    _settle(job.future, value=value, error=error)


def _serve(run: _Run) -> None:
    try:
        while True:
            job = run.jobs.get()
            if job is None:
                return
            if _begin(run, job):
                _execute(run, job)
    finally:
        with run.lock:
            run.closing = True
        while True:
            try:
                job = run.jobs.get_nowait()
            except queue.Empty:
                break
            if job is not None:
                _settle(job.future, error=OSError(_CLOSED))
        run.ended.set()


def _default_port_factory(
    device: str, baudrate: int, bytesize: int, parity: str, stopbits: int
) -> SerialPortLike:
    port = serial.Serial()
    port.port = device
    port.baudrate = baudrate
    port.bytesize = bytesize
    port.parity = parity
    port.stopbits = stopbits
    # a finite bound: a write the driver never completes must end in an error, not hang
    port.write_timeout = (
        _WRITE_FRAME_BYTES * byte_seconds(baudrate, bytesize, parity, stopbits) + _WRITE_MARGIN
    )
    if sys.platform != "win32":
        port.exclusive = True  # pyserial takes flock(LOCK_EX | LOCK_NB)
    return port


class SerialTransport:
    def __init__(
        self,
        device: str,
        *,
        baudrate: int = 9600,
        bytesize: int = 8,
        parity: str = "N",
        stopbits: int = 1,
        hardware_id: str = "",
        port_factory: Callable[[], SerialPortLike] | None = None,
        windows: bool | None = None,
    ) -> None:
        if windows is None:
            windows = sys.platform == "win32"
        keys = {
            serial_key(device, windows=True)
            if windows
            else serial_key(os.path.realpath(device), windows=False)
        }
        if hardware_id:
            keys.add(hardware_key(hardware_id))
        self._keys = frozenset(keys)
        self._byte_seconds = byte_seconds(baudrate, bytesize, parity, stopbits)
        self._name = re.split(r"[\\/]", device)[-1]
        self._port_factory = port_factory
        self._serial_args = (device, baudrate, bytesize, parity, stopbits)
        self._run: _Run | None = None
        self._closing: _Run | None = None

    @property
    def keys(self) -> frozenset[str]:
        return self._keys

    @property
    def byte_seconds(self) -> float:
        return self._byte_seconds

    @property
    def connect_seconds(self) -> float:
        return 0.0

    async def open(self) -> None:
        if self._run is not None:
            await self.close(timeout=1.0)
        injected = self._port_factory is not None
        try:
            if self._port_factory is not None:
                port = self._port_factory()
            else:
                port = _default_port_factory(*self._serial_args)
        except Exception as exc:  # noqa: BLE001 - text dropped
            raise _clean(exc) from None
        run = _Run(port, locking=not injected and sys.platform != "win32")
        self._run = run
        self._closing = None
        run.thread = threading.Thread(
            target=_serve, args=(run,), name=f"confluxius-serial-{self._name}", daemon=True
        )
        run.thread.start()
        try:
            await asyncio.wrap_future(run.submit(lambda: self._open_port(run)))
        except BaseException:
            # includes cancellation: leave no open port and no thread behind
            if self._run is run:
                self._run = None
                self._closing = run
            run.begin_close()
            raise

    @staticmethod
    def _open_port(run: _Run) -> None:
        try:
            run.port.open()
            if run.locking:
                _lock_exclusive(run.port)
                run.locked = True
        except Exception as exc:  # noqa: BLE001 - text dropped
            error = _clean(exc)
            with contextlib.suppress(Exception):
                run.port.close()
            raise error from None

    async def close(self, timeout: float) -> bool:
        run, self._run = self._run, None
        if run is not None:
            self._closing = run
            run.begin_close()
        else:
            run = self._closing
            if run is None:
                return True
        thread = run.thread
        if thread is None or not thread.is_alive():
            return True
        # No executor: asyncio.run() waits for its workers at exit. A short-lived daemon
        # helper resolves a loop future and gives up after the timeout itself.
        loop = asyncio.get_running_loop()
        result: asyncio.Future[bool] = loop.create_future()

        def resolve(value: bool) -> None:
            if not result.done():
                result.set_result(value)

        def watch() -> None:
            value = run.ended.wait(timeout)
            if value:
                thread.join(5.0)
            try:
                loop.call_soon_threadsafe(resolve, value)
            except RuntimeError:  # the loop is already closed
                pass

        threading.Thread(target=watch, name="confluxius-port-close", daemon=True).start()
        try:
            ended = await result
        finally:
            result.cancel()
        if not ended:
            run.abandon()
            log.error("serial worker thread did not end within %.1f s", timeout)
        return ended

    async def write(self, data: bytes) -> None:
        run = self._need_run()
        await asyncio.wrap_future(run.submit(lambda: run.port.write(data)))

    async def read(self, size: int, timeout: float) -> bytes:
        run = self._need_run()

        def work() -> bytes:
            _set_timeout(run.port, timeout)
            return run.port.read(size)

        data = await self._read_job(run, work)
        if len(data) < size:
            if run.closing:
                raise OSError(_CLOSED)
            raise TimeoutError
        return data

    async def read_some(self, timeout: float) -> bytes:
        run = self._need_run()

        def work() -> bytes:
            port = run.port
            _set_timeout(port, timeout)
            data = port.read(max(1, port.in_waiting))
            more = port.in_waiting
            if more:
                _set_timeout(port, _READ_CHUNK_TIMEOUT)
                data += port.read(more)
            return data

        data = await self._read_job(run, work)
        if not data and run.closing:
            raise OSError(_CLOSED)
        return data

    def line_errors(self) -> dict[str, int] | None:
        """The line errors counted on the open port so far, if the system tells them."""
        run = self._run
        return None if run is None else _line_counts(run.port)

    async def discard_input(self) -> None:
        run = self._need_run()
        await asyncio.wrap_future(run.submit(run.port.reset_input_buffer))

    async def drain_input(self) -> None:
        await self.discard_input()  # one worker job, no waiting for a quiet line

    def _need_run(self) -> _Run:
        run = self._run
        if run is None:
            raise OSError(_CLOSED)
        return run

    @staticmethod
    async def _read_job(run: _Run, work: Callable[[], bytes]) -> bytes:
        future = run.submit(work, reads=True)
        try:
            return await asyncio.wrap_future(future)
        except asyncio.CancelledError:
            run.cancel_read_of(future)
            raise
