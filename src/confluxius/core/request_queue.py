"""Request queue per communication resource: four priorities, round robin per device
within a level, and a bounded wait for every request."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from dataclasses import dataclass

from confluxius.core.clock import Clock, within
from confluxius.plugin_api import CommunicationError, Priority


@dataclass(eq=False, slots=True)  # identity semantics: two grants are never equal
class Grant:
    device: str
    priority: Priority
    slot: int = 0  # lowest free index below the capacity, free again with `release`


@dataclass(frozen=True, slots=True)
class QueueStats:
    waiting: int
    active: int
    dropped_overdue: int
    timed_out: int


class RequestQueue:
    def __init__(self, clock: Clock, *, capacity: int = 1) -> None:
        self._clock = clock
        self._capacity = capacity
        self._active: set[Grant] = set()
        self._levels: dict[Priority, OrderedDict[str, deque[asyncio.Future[Grant]]]] = {
            priority: OrderedDict() for priority in sorted(Priority)
        }
        self._pending: dict[asyncio.Future[Grant], Grant] = {}
        self._dropped_overdue = 0
        self._timed_out = 0
        self._closed = False

    @property
    def stats(self) -> QueueStats:
        return QueueStats(
            waiting=len(self._pending),
            active=len(self._active),
            dropped_overdue=self._dropped_overdue,
            timed_out=self._timed_out,
        )

    async def acquire(self, device: str, priority: Priority, max_wait: float) -> Grant:
        if self._closed:
            raise CommunicationError("closed")
        grant = Grant(device, priority)
        if not self._pending and len(self._active) < self._capacity:
            self._activate(grant)
            return grant
        future: asyncio.Future[Grant] = asyncio.get_running_loop().create_future()
        self._pending[future] = grant
        self._levels[priority].setdefault(device, deque()).append(future)
        try:
            return await within(self._clock, future, max_wait)
        except TimeoutError:
            self._discard(future, device, priority)
            if priority in (Priority.SCHEDULED, Priority.MAINTENANCE):
                self._dropped_overdue += 1
                code = "overdue"
            else:
                self._timed_out += 1
                code = "queue_timeout"
            raise CommunicationError(code) from None
        except BaseException:
            self._discard(future, device, priority)
            raise

    def release(self, grant: Grant) -> None:
        if grant not in self._active:
            return
        self._active.discard(grant)
        self._pass_on()

    def fail_waiters(self, code: str) -> None:
        for future in list(self._pending):
            self._remove_from_level(future)
            del self._pending[future]
            if not future.done():
                future.set_exception(CommunicationError(code))

    def close(self) -> None:
        self._closed = True
        self.fail_waiters("closed")

    def _discard(self, future: asyncio.Future[Grant], device: str, priority: Priority) -> None:
        """Leave the queue after a timeout, cancellation or failure; hand on a slot that
        was already granted to this waiter but never used."""
        self._remove_from_level(future, device, priority)
        self._pending.pop(future, None)
        if not future.done():
            future.cancel()
        if future.cancelled():
            return
        if future.exception() is None:  # also marks a failure as retrieved
            self.release(future.result())

    def _remove_from_level(
        self,
        future: asyncio.Future[Grant],
        device: str | None = None,
        priority: Priority | None = None,
    ) -> None:
        grant = self._pending.get(future)
        device = grant.device if grant else device
        priority = grant.priority if grant else priority
        if device is None or priority is None:
            return
        devices = self._levels[priority]
        waiting = devices.get(device)
        if waiting is None:
            return
        try:
            waiting.remove(future)
        except ValueError:
            pass
        if not waiting:
            del devices[device]

    def _pass_on(self) -> None:
        while len(self._active) < self._capacity:
            future = self._next_waiter()
            if future is None:
                return
            grant = self._pending.pop(future)
            if future.done():  # cancelled before its own cleanup ran
                continue
            self._activate(grant)
            future.set_result(grant)

    def _activate(self, grant: Grant) -> None:
        taken = {active.slot for active in self._active}
        grant.slot = next(slot for slot in range(self._capacity) if slot not in taken)
        self._active.add(grant)

    def _next_waiter(self) -> asyncio.Future[Grant] | None:
        for devices in self._levels.values():
            if not devices:
                continue
            device = next(iter(devices))
            waiting = devices[device]
            future = waiting.popleft()
            if waiting:
                devices.move_to_end(device)
            else:
                del devices[device]
            return future
        return None
