"""Time source. Every component receives a Clock instead of calling time functions,
so that schedules and timeouts can be tested with a controlled clock."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, TypeVar

log = logging.getLogger(__name__)

T = TypeVar("T")


class Clock(Protocol):
    def utc_now(self) -> datetime: ...

    def monotonic(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def utc_now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


async def _settle() -> None:
    """Let tasks that just became runnable proceed to their next await."""
    for _ in range(30):
        await asyncio.sleep(0)


class FakeClock:
    """Clock for tests: time only moves when the test calls advance()."""

    def __init__(self, start: datetime | None = None) -> None:
        self._utc = start or datetime(2026, 1, 1, tzinfo=UTC)
        self._mono = 1000.0
        self._sleepers: list[tuple[float, int, asyncio.Future[None]]] = []
        self._sequence = 0

    def utc_now(self) -> datetime:
        return self._utc

    def monotonic(self) -> float:
        return self._mono

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._sequence += 1
        entry = (self._mono + seconds, self._sequence, future)
        self._sleepers.append(entry)
        try:
            await future
        finally:
            if entry in self._sleepers:
                self._sleepers.remove(entry)

    async def advance(self, seconds: float) -> None:
        """Move time forward, waking sleepers one by one in deadline order."""
        await _settle()  # tasks created just before this call register their sleeps first
        target = self._mono + seconds
        while True:
            due = sorted(entry for entry in self._sleepers if entry[0] <= target)
            if not due:
                break
            deadline, _, future = due[0]
            self._sleepers.remove(due[0])
            self._move_to(max(deadline, self._mono))  # never back, like a real one
            if not future.done():
                future.set_result(None)
            await _settle()
        self._move_to(max(target, self._mono))
        await _settle()

    def set_utc(self, value: datetime) -> None:
        """Simulate a wall-clock jump; the monotonic clock is not affected."""
        self._utc = value

    def _move_to(self, mono: float) -> None:
        self._utc += timedelta(seconds=mono - self._mono)
        self._mono = mono


CANCEL_GRACE = 1.0  # seconds a cancelled task may take to end before it is abandoned
STANDSTILL = 0.1  # a deadline noticed this many seconds late: the event loop was held up

_abandoned: set[asyncio.Future[object]] = set()  # strong references, so they are not collected


def abandon(task: asyncio.Future[object], what: str) -> None:
    """Give up on a task that ignores cancellation; keep it referenced until it ends."""
    log.error("%s did not end after cancellation and was abandoned", what)
    _abandoned.add(task)

    def _forget(done: asyncio.Future[object]) -> None:
        _abandoned.discard(done)
        if not done.cancelled():
            done.exception()  # mark as retrieved; the text may carry values

    task.add_done_callback(_forget)


async def _end_timer(timer: asyncio.Future[None]) -> None:
    timer.cancel()  # our own sleep: it ends at once
    await asyncio.gather(timer, return_exceptions=True)


async def wait_tasks(
    clock: Clock, tasks: Sequence[asyncio.Future[Any]], seconds: float
) -> list[asyncio.Future[Any]]:
    """Wait until all tasks are done or `seconds` have passed on `clock`.

    Never raises for the tasks' own outcome; returns the tasks that are still running.
    Exceptions of finished tasks are marked retrieved: asyncio would otherwise log their text."""
    try:
        return await _wait_tasks(clock, tasks, seconds)
    finally:
        for task in tasks:
            if task.done() and not task.cancelled():
                task.exception()


async def _wait_tasks(
    clock: Clock, tasks: Sequence[asyncio.Future[Any]], seconds: float
) -> list[asyncio.Future[Any]]:
    for _ in range(3):  # promptly cancelled tasks end within a few loop iterations
        await asyncio.sleep(0)
    pending = [task for task in tasks if not task.done()]
    if not pending or seconds <= 0:
        return pending
    timer = asyncio.ensure_future(clock.sleep(seconds))
    try:
        while pending and not timer.done():
            await asyncio.wait({*pending, timer}, return_when=asyncio.FIRST_COMPLETED)
            pending = [task for task in pending if not task.done()]
    finally:
        await _end_timer(timer)
    return pending


async def _cancel_and_wait(
    clock: Clock, tasks: Sequence[asyncio.Future[Any]], grace: float, what: str
) -> None:
    for task in tasks:
        task.cancel()
    for task in await wait_tasks(clock, tasks, grace):
        abandon(task, what)


def extra_time(clock: Clock, deadline: float, seconds: float) -> float:
    """What a wait of `seconds` gets on top when its `deadline` is noticed late, else 0.

    While the event loop stood still (a start under full load), nobody could send or read: the
    other side may have answered long ago. That time is given back, at most `seconds`."""
    late = clock.monotonic() - deadline
    return min(late, seconds) if late >= STANDSTILL else 0.0


async def _in_time_by_loop(work: asyncio.Future[Any], clock: Clock, seconds: float) -> bool:
    """Whether `work` ends within `seconds`, by a timer of the event loop: no task for it."""
    deadline = clock.monotonic() + seconds
    await asyncio.wait((work,), timeout=seconds)
    extra = 0.0 if work.done() else extra_time(clock, deadline, seconds)
    if extra > 0:
        await asyncio.wait((work,), timeout=extra)
    return work.done()


async def _in_time_by_clock(work: asyncio.Future[Any], clock: Clock, seconds: float) -> bool:
    """Whether `work` ends within `seconds`, by a sleep on `clock`."""
    deadline = clock.monotonic() + seconds
    timer = asyncio.ensure_future(clock.sleep(seconds))
    try:
        await asyncio.wait({work, timer}, return_when=asyncio.FIRST_COMPLETED)
        extra = 0.0 if work.done() else extra_time(clock, deadline, seconds)
        if extra > 0:
            timer = asyncio.ensure_future(clock.sleep(extra))
            await asyncio.wait({work, timer}, return_when=asyncio.FIRST_COMPLETED)
        in_time = work.done()
        if in_time:
            await _end_timer(timer)
        return in_time
    except BaseException:
        timer.cancel()  # not awaited: the caller has to cancel the work first
        raise


async def within(
    clock: Clock, awaitable: Awaitable[T], seconds: float, *, grace: float = CANCEL_GRACE
) -> T:
    """Await `awaitable`, but give up after `seconds` on `clock`.

    Raises TimeoutError when the deadline wins; the awaitable is then cancelled. A task that
    does not end within `grace` seconds after cancellation is abandoned, so this never waits
    longer than `seconds + grace`; only a standstill of the event loop is given back, once (see
    `extra_time`). Not asyncio.wait_for: the deadline has to follow a FakeClock.

    Every byte read or written passes here, so the real clock takes the cheaper timer of the
    event loop. Not for 0 seconds: that timer may fire before the work has seen data that is
    already there, and `drain_input` would leave a stale answer behind."""
    work = asyncio.ensure_future(awaitable)
    in_time_by = (
        _in_time_by_loop if type(clock) is SystemClock and seconds > 0 else _in_time_by_clock
    )
    try:
        in_time = await in_time_by(work, clock, seconds)
    except BaseException:
        await _cancel_and_wait(clock, [work], grace, "awaitable")
        raise
    if in_time:
        return work.result()
    await _cancel_and_wait(clock, [work], grace, "awaitable")
    raise TimeoutError
