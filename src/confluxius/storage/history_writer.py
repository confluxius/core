"""Collects the states that the storage strategy accepts and writes them in bundles.

Between two bundles the values wait in memory (bounded); a power loss costs at most one
bundle interval. The subscription is made in the constructor, so nothing published between
construction and start is lost.
"""

from __future__ import annotations

import logging
from collections import deque

from confluxius.core.bus import EventBus
from confluxius.core.clock import Clock
from confluxius.core.events import StateChanged
from confluxius.core.registry import Registry
from confluxius.core.state import State
from confluxius.plugin_api.vocabulary import Flag, Quality
from confluxius.storage.history import HistoryStore, RawRow, raw_row, ts_ms_of
from confluxius.storage.history_policy import PolicyResolver, StrategyFilter, subject_for

log = logging.getLogger(__name__)

QUEUE_SIZE = 10_000


class HistoryWriter:
    def __init__(
        self,
        *,
        clock: Clock,
        bus: EventBus,
        registry: Registry,
        store: HistoryStore,
        resolver: PolicyResolver,
        bundle_seconds: float,
        max_pending: int = 50_000,
    ) -> None:
        self._clock = clock
        self._registry = registry
        self._store = store
        self._resolver = resolver
        self._bundle_seconds = bundle_seconds
        self._max_pending = max_pending
        self._subscription = bus.subscribe(StateChanged, name="history", maxsize=QUEUE_SIZE)
        # per entity the filter and the measurement class it was made for
        self._filters: dict[str, tuple[str, StrategyFilter]] = {}
        self._pending: deque[RawRow] = deque()
        self._written = 0
        self._filtered = 0
        self._dropped = 0
        self._unknown = 0
        self._errors = 0
        self._last_ts: dict[str, int] = {}

    def counters(self) -> dict[str, int]:
        return {
            "written": self._written,
            "filtered": self._filtered,
            "dropped": self._dropped + self._subscription.dropped,
            "pending": len(self._pending) + self._subscription.pending,
            "unknown_entity": self._unknown,
            "errors": self._errors,
        }

    async def read(self) -> None:
        while True:
            event = await self._subscription.get()
            try:
                self._take(event.state)
            except Exception as error:  # noqa: BLE001 - one bad state must not end the writer
                self._errors += 1
                log.error("history: cannot take a state: %s", type(error).__name__)

    async def flush_periodically(self) -> None:
        while True:
            await self._clock.sleep(self._bundle_seconds)
            self.flush()

    def flush(self) -> None:
        """Hand everything collected so far to the database as one write."""
        if not self._pending:
            return
        rows = list(self._pending)
        self._pending.clear()
        try:
            self._store.write(rows)
        except Exception as error:  # noqa: BLE001 - a failing write must not end the writer
            self._errors += 1
            self._dropped += len(rows)
            log.error("history: cannot write a bundle: %s", type(error).__name__)
            return
        self._written += len(rows)

    def settle(self) -> None:
        """Write everything published so far, also what still waits in the subscription:
        what comes after this call gets a higher running number than all of it."""
        self._take_queued()
        self.flush()

    def drain_and_flush(self) -> None:
        """For stopping: take what is still queued on the bus and write it."""
        self._take_queued()
        self._subscription.close()
        self.flush()

    def _take_queued(self) -> None:
        for event in self._subscription.drain():
            try:
                self._take(event.state)
            except Exception as error:  # noqa: BLE001 - the rest must still be written
                self._errors += 1
                log.error("history: cannot take a state: %s", type(error).__name__)

    def discard(self) -> None:
        """Stop listening and forget what waits (the platform fell back to diagnose mode)."""
        self._subscription.close()
        self._pending.clear()

    def _take(self, state: State) -> None:
        # a restored value came from the database, not from a device; only its becoming
        # unavailable (nobody confirmed it) is news
        if Flag.RESTORED in state.flags and state.quality is not Quality.UNAVAILABLE:
            return
        strategy = self._filter_for(state.entity_uid)
        if strategy is None:
            self._unknown += 1
            return
        if not strategy.accept(state, self._clock.monotonic()):
            self._filtered += 1
            return
        if len(self._pending) >= self._max_pending:
            self._pending.popleft()
            self._dropped += 1
        self._pending.append(raw_row(state, self._row_time(state)))

    def _row_time(self, state: State) -> int:
        """The time of the row. A quality change made by the state manager (stale,
        unavailable) keeps the old measured_at, which would overwrite the last valid row;
        it is stored at the time it was noticed. An implausible value comes from a fresh
        measurement and keeps its device time unless that lies before the last row. Per entity
        the time only moves forward."""
        last = self._last_ts.get(state.entity_uid)
        measured = ts_ms_of(state.measured_at)
        if state.quality is Quality.VALID or (
            state.quality is Quality.IMPLAUSIBLE and (last is None or measured > last)
        ):
            stamp = measured
        else:
            stamp = ts_ms_of(self._clock.utc_now())
        if last is not None and stamp <= last:
            stamp = last + 1
        self._last_ts[state.entity_uid] = stamp
        return stamp

    def _filter_for(self, entity_uid: str) -> StrategyFilter | None:
        subject = subject_for(self._registry, entity_uid)
        if subject is None:
            return None  # not cached: the entity may be registered later
        known = self._filters.get(entity_uid)
        if known is not None and known[0] == subject.measurement_class:
            return known[1]
        created = StrategyFilter(self._resolver.resolve(subject).policy)
        self._filters[entity_uid] = (subject.measurement_class, created)
        return created
