"""Event loop watchdog.

LoopLagMonitor runs inside the loop and measures how late it wakes up.
HeartbeatThread runs outside the loop: a blocked loop cannot detect itself.
RestartGuard remembers stall-triggered exits so that repeated stalls lead to
diagnose mode instead of an endless restart loop.

These classes deliberately use real time, not the Clock abstraction: they
measure the real event loop.
"""

from __future__ import annotations

import asyncio
import faulthandler
import json
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

STALL_EXIT_CODE = 70
EXIT_DEADLINE = 5.0  # seconds the stall handler may take before the process exits anyway


class LoopLagMonitor:
    def __init__(self, interval: float = 0.1, window: int = 6000) -> None:
        self.interval = interval
        self.max_lag = 0.0
        self._max_at: float | None = None  # monotonic time of `max_lag`
        self.last_beat = time.monotonic()
        self._samples: deque[float] = deque(maxlen=window)

    async def run(self) -> None:
        self.last_beat = time.monotonic()
        while True:
            started = time.monotonic()
            await asyncio.sleep(self.interval)
            now = time.monotonic()
            self.record(max(0.0, now - started - self.interval), now)
            self.last_beat = now

    def record(self, lag: float, now: float) -> None:
        self._samples.append(lag)
        if lag > self.max_lag:
            self.max_lag = lag
            self._max_at = now

    def _max_time(self) -> str | None:
        """When the largest lag ended, counted back from the wall clock of now: a device without
        a battery clock starts with a wrong time that is corrected later."""
        if self._max_at is None:
            return None
        seconds = round(time.time() - (time.monotonic() - self._max_at))
        moment = datetime.fromtimestamp(seconds, UTC)
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    def p99(self) -> float:
        if not self._samples:
            return 0.0
        ordered = sorted(self._samples)
        return ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))]

    def snapshot(self) -> dict[str, float | int | str | None]:
        return {
            "lag_p99_ms": round(self.p99() * 1000, 1),
            "lag_max_ms": round(self.max_lag * 1000, 1),
            "lag_max_at": self._max_time(),
            "lag_samples": len(self._samples),
        }


class HeartbeatThread(threading.Thread):
    """Reports liveness while the loop beats; calls on_stall once when it stops."""

    def __init__(
        self,
        monitor: LoopLagMonitor,
        *,
        notify_alive: Callable[[], None],
        on_stall: Callable[[float], None],
        stall_after: float,
        period: float = 1.0,
    ) -> None:
        super().__init__(name="confluxius-heartbeat", daemon=True)
        self._monitor = monitor
        self._notify_alive = notify_alive
        self._on_stall = on_stall
        self._stall_after = stall_after
        self._period = period
        self._stop_requested = threading.Event()

    def run(self) -> None:
        failing = False
        while not self._stop_requested.wait(self._period):
            silent = time.monotonic() - self._monitor.last_beat
            if silent >= self._stall_after:
                self._on_stall(silent)
                return
            try:
                self._notify_alive()
            except Exception as error:  # noqa: BLE001 - a failing notification must not end the heartbeat
                if not failing:
                    log.warning("service notification failed: %s", type(error).__name__)
                    failing = True
            else:
                failing = False

    def stop(self) -> None:
        self._stop_requested.set()


class RestartGuard:
    def __init__(self, path: Path, *, limit: int = 3, window: float = 900.0) -> None:
        self._path = path
        self._limit = limit
        self._window = window

    def record_stall(self, now: float) -> None:
        stalls = [*self._recent(now), now]
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(stalls), encoding="utf-8")
        os.replace(temporary, self._path)

    def diagnose_required(self, now: float) -> bool:
        return len(self._recent(now)) >= self._limit

    def _recent(self, now: float) -> list[float]:
        try:
            stalls = json.loads(self._path.read_text(encoding="utf-8"))
            return [float(t) for t in stalls if 0 <= now - float(t) < self._window]
        except (OSError, ValueError, TypeError):
            return []


def exit_on_stall(guard: RestartGuard) -> Callable[[float], None]:
    """Production stall handler: record, dump all stacks, exit for the OS to restart us.

    The exit is armed first: the stalled loop may hold the lock of a log handler (a disk or
    a pipe that hangs), and then logging would block this thread too. The stall is recorded
    before anything is logged, so the restart guard counts it either way."""

    def handler(silent: float) -> None:
        deadline = threading.Timer(EXIT_DEADLINE, lambda: os._exit(STALL_EXIT_CODE))
        deadline.daemon = True
        deadline.start()
        failure: str | None = None
        try:
            guard.record_stall(time.time())
        except OSError as error:
            failure = type(error).__name__  # the text names paths
        log.critical("event loop blocked for %.1f s, exiting for restart", silent)
        if failure is not None:
            log.error("cannot record the stall: %s", failure)
        faulthandler.dump_traceback(all_threads=True)
        os._exit(STALL_EXIT_CODE)
        deadline.cancel()  # reached only where `os._exit` is replaced (tests)

    return handler
