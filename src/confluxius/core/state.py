"""State Manager: current value per entity with quality, flags and staleness.

Staleness is measured on the monotonic clock, so wall-clock jumps have no effect.
Every quality transition is stored, published as StateChanged and passed to the
observer exactly once, whichever path (get, all, run) notices it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from confluxius.core.bus import EventBus
from confluxius.core.clock import Clock
from confluxius.core.events import StateChanged
from confluxius.plugin_api.vocabulary import Flag, Quality

log = logging.getLogger(__name__)

Value = Decimal | bool | str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class State:
    entity_uid: str
    value: Value
    measured_at: datetime
    received_at: datetime
    quality: Quality
    flags: frozenset[Flag] = frozenset()


class StateManager:
    def __init__(
        self,
        clock: Clock,
        bus: EventBus,
        *,
        stale_factor: float = 3.0,
        sweep_seconds: float = 5.0,
        restore_grace_seconds: float = 60.0,
        observer: Callable[[State], None] | None = None,
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._stale_factor = stale_factor
        self._sweep_seconds = sweep_seconds
        self._restore_grace = restore_grace_seconds
        self._restored: set[str] = set()  # restored states no new value has replaced yet
        self._observer = observer
        self._states: dict[str, State] = {}
        self._received_mono: dict[str, float] = {}
        self._intervals: dict[str, float] = {}

    def set_interval(self, entity_uid: str, seconds: float | None) -> None:
        if seconds is None:
            self._intervals.pop(entity_uid, None)
        else:
            self._intervals[entity_uid] = seconds

    def update(
        self,
        entity_uid: str,
        value: Value,
        *,
        measured_at: datetime | None = None,
        quality: Quality = Quality.VALID,
        flags: frozenset[Flag] = frozenset(),
    ) -> State:
        if value is not None and not isinstance(value, (Decimal, bool, str)):
            raise TypeError(f"unsupported state value type: {type(value).__name__}")
        if isinstance(value, Decimal) and not value.is_finite():
            raise ValueError("state value must be a finite Decimal")
        now = self._clock.utc_now()
        state = State(
            entity_uid=entity_uid,
            value=value,
            measured_at=measured_at if measured_at is not None else now,
            received_at=now,
            quality=quality,
            flags=flags,
        )
        self._store(state)
        return state

    def mark_unavailable(self, entity_uid: str) -> State | None:
        current = self._states.get(entity_uid)
        if current is None:
            return None
        if current.quality is Quality.UNAVAILABLE:
            return current  # already unavailable: no second event
        state = replace(current, quality=Quality.UNAVAILABLE, received_at=self._clock.utc_now())
        self._store(state)
        return state

    def discard(self, entity_uid: str) -> None:
        """Forget what is held for an entity that has no state any more (it became a
        button). No event: there is nothing to report about it."""
        self._states.pop(entity_uid, None)
        self._received_mono.pop(entity_uid, None)
        self._restored.discard(entity_uid)
        self._intervals.pop(entity_uid, None)

    def get(self, entity_uid: str) -> State | None:
        if entity_uid in self._states:
            self._apply_staleness(entity_uid)
        return self._states.get(entity_uid)

    def all(self) -> list[State]:
        for entity_uid in list(self._states):
            self._apply_staleness(entity_uid)
        return [self._states[uid] for uid in sorted(self._states)]

    def restore(self, states: Iterable[State]) -> None:
        now = self._clock.monotonic()
        for state in states:
            self._states[state.entity_uid] = replace(
                state, quality=Quality.STALE, flags=state.flags | {Flag.RESTORED}
            )
            self._received_mono[state.entity_uid] = now
            self._restored.add(state.entity_uid)

    async def run(self) -> None:
        while True:
            await self._clock.sleep(self._sweep_seconds)
            for entity_uid in list(self._states):
                self._apply_staleness(entity_uid)

    def _store(self, state: State) -> None:
        self._states[state.entity_uid] = state
        self._restored.discard(state.entity_uid)
        self._received_mono[state.entity_uid] = self._clock.monotonic()
        self._emit(state)

    def _emit(self, state: State) -> None:
        self._bus.publish(StateChanged(state=state))
        if self._observer is not None:
            try:
                self._observer(state)
            except Exception as exc:  # noqa: BLE001 - a failing observer must not break state updates
                log.error("state observer failed: %s", type(exc).__name__)

    def _apply_staleness(self, entity_uid: str) -> None:
        state = self._states[entity_uid]
        if entity_uid in self._restored:
            # nobody confirmed the restored value within the grace period
            if self._clock.monotonic() - self._received_mono[entity_uid] > self._restore_grace:
                self._store(replace(state, quality=Quality.UNAVAILABLE))
            return
        interval = self._intervals.get(entity_uid)
        if state.quality is not Quality.VALID or interval is None:
            return
        elapsed = self._clock.monotonic() - self._received_mono[entity_uid]
        if elapsed > self._stale_factor * interval:
            stale = replace(state, quality=Quality.STALE)
            self._states[entity_uid] = stale
            self._emit(stale)
