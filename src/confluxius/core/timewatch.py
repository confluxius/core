"""Time watch: whether the wall clock can be trusted, and jumps of it.

A Pi has no real-time clock: until NTP has set it, the wall clock may be days off. The watch waits
for the system to report a synchronized clock, at most `grace_seconds`, and reports jumps of the
wall clock against the monotonic clock to its subscribers."""

from __future__ import annotations

import ctypes
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from confluxius.core.clock import Clock

log = logging.getLogger(__name__)

SYNC_MARKER = Path("/run/systemd/timesync/synchronized")
TIME_ERROR = 5  # adjtimex: the clock is not synchronized
TIMEX_SIZE = 512  # larger than struct timex on every Linux architecture


def system_time_synced() -> bool:
    """Whether the operating system reports a synchronized clock. Never raises."""
    try:
        if SYNC_MARKER.exists():
            return True
        libc = ctypes.CDLL(None, use_errno=True)
        buffer = ctypes.create_string_buffer(TIMEX_SIZE)  # modes = 0: read only
        return int(libc.adjtimex(buffer)) != TIME_ERROR
    except Exception:  # noqa: BLE001 - any failure means "not known to be synchronized"
        return False


State = Literal["synchronized", "waiting", "grace_expired"]


class TimeWatch:
    """Watches the wall clock; satisfies the scheduler's `TimeSource`."""

    def __init__(
        self,
        clock: Clock,
        *,
        grace_seconds: float,
        synced: Callable[[], bool] = system_time_synced,
        period: float = 10.0,
        threshold: float = 2.0,
        container: bool = False,
    ) -> None:
        self._clock = clock
        self._grace = grace_seconds
        self._synced = synced
        self._period = period
        self._threshold = threshold
        # a container has the clock of its host, and some hosts (a Synology) set the time without
        # telling the kernel, which is all that can be asked from inside
        self._hint = (
            "; the host does not report it to the container, harmless if the clock of the host is"
            " right"
            if container
            else ""
        )
        self._callbacks: list[Callable[[float], None]] = []
        self._started = clock.monotonic()
        self._offset = self._current_offset()
        self.last_jump: tuple[datetime, float] | None = None
        self.state: State = "synchronized" if self._check_synced() else "waiting"

    @property
    def trusted(self) -> bool:
        return self.state != "waiting"

    def subscribe(self, callback: Callable[[float], None]) -> None:
        self._callbacks.append(callback)

    async def run(self) -> None:
        while True:
            await self._clock.sleep(self._period)
            self.check()

    def check(self) -> None:
        """One look at the clock: a jump, the synchronization or the end of the grace time."""
        offset = self._current_offset()
        delta = offset - self._offset
        self._offset = offset
        if abs(delta) > self._threshold:
            self.last_jump = (self._clock.utc_now(), delta)
            log.warning("time jump of %+.0f s", delta)
            self._notify(delta)
        if self.state == "synchronized":
            return
        if self._check_synced():  # also after the grace time: a late sync is still news
            self.state = "synchronized"
            log.info("time synchronized")
            self._notify(0.0)
        elif self.state == "waiting" and self._clock.monotonic() - self._started >= self._grace:
            self.state = "grace_expired"
            log.warning("time not synchronized after %d s%s", self._grace, self._hint)
            self._notify(0.0)

    def _current_offset(self) -> float:
        return self._clock.utc_now().timestamp() - self._clock.monotonic()

    def _check_synced(self) -> bool:
        try:
            return bool(self._synced())
        except Exception:  # noqa: BLE001 - a failing probe counts as "not synchronized"
            return False

    def _notify(self, delta: float) -> None:
        for callback in self._callbacks:
            try:
                callback(delta)
            except Exception as error:  # noqa: BLE001 - one subscriber must not stop the others
                log.error("time watch subscriber failed: %s", type(error).__name__)
