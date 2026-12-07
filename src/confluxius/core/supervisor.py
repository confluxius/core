"""Supervised task group: the unit of failure containment.

Every integration runs in its own group. An unhandled exception ends only that
group, marks it failed and is announced on the event bus.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from enum import Enum
from typing import Any

from confluxius.core.bus import EventBus
from confluxius.core.diagnostics import frames_text
from confluxius.core.events import GroupFailed

log = logging.getLogger(__name__)

TaskFactory = Callable[[], Coroutine[Any, Any, None]]


class GroupState(Enum):
    IDLE = "idle"
    RUNNING = "running"
    FAILED = "failed"
    STOPPED = "stopped"


class SupervisedGroup:
    def __init__(self, name: str, bus: EventBus) -> None:
        self.name = name
        self.state = GroupState.IDLE
        self.error: str | None = None
        self._bus = bus
        self._runner: asyncio.Task[None] | None = None

    def start(self, *factories: TaskFactory) -> None:
        if self._runner is not None:
            raise RuntimeError(f"group {self.name} was already started")
        self.state = GroupState.RUNNING
        self._runner = asyncio.create_task(self._run(factories), name=f"group:{self.name}")

    async def stop(self, timeout: float) -> bool:
        """Cancel the group. Returns False if it did not end within the timeout."""
        if self._runner is None or self._runner.done():
            if self.state is GroupState.RUNNING:
                self.state = GroupState.STOPPED
            return True
        self._runner.cancel()
        done, _ = await asyncio.wait({self._runner}, timeout=timeout)
        if not done:
            log.error("group %s did not stop within %.1f s", self.name, timeout)
            return False
        if self.state is GroupState.RUNNING:
            # Cancelled before the runner took its first step: _run never saw the cancellation.
            self.state = GroupState.STOPPED
        return True

    async def wait(self) -> GroupState:
        """Return the state once the runner has ended (at once if never started)."""
        if self._runner is not None:
            await asyncio.wait({self._runner})  # does not cancel the runner if we are cancelled
            if self.state is GroupState.RUNNING:
                self.state = GroupState.STOPPED  # cancelled before its first step
        return self.state

    async def _run(self, factories: tuple[TaskFactory, ...]) -> None:
        try:
            async with asyncio.TaskGroup() as tasks:
                for factory in factories:
                    tasks.create_task(factory())
        except asyncio.CancelledError:
            self.state = GroupState.STOPPED
            raise
        except BaseExceptionGroup as group:
            self.error = "; ".join(type(error).__name__ for error in group.exceptions)
            self.state = GroupState.FAILED
            # Frames only: exception messages may carry setting or secret values.
            frames = "".join(
                f"{type(error).__name__}\n{frames_text(error.__traceback__)}"
                for error in group.exceptions
            )
            log.error("group %s failed:\n%s", self.name, frames)
            self._bus.publish(GroupFailed(group=self.name, error=self.error))
        else:
            self.state = GroupState.STOPPED
