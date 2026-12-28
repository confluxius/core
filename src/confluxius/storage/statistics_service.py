"""Turns the stream of states into hourly statistics.

A second subscriber of StateChanged next to the history writer: the statistics count every
state change, before any storage filter (a mean from stored raw values would be wrong). Each
entity has a small accumulator; every `flush_seconds` the sums since the last flush are
written as partial rows that the store merges with the rest of their hour, so a restart
inside an hour or a crash loses at most one flush interval and nothing is counted twice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from decimal import Decimal

from confluxius.core.bus import EventBus
from confluxius.core.clock import Clock
from confluxius.core.events import StateChanged
from confluxius.core.registry import Registry, RegistryError
from confluxius.core.state import State
from confluxius.core.statistics import HOUR_MS, StatRow
from confluxius.plugin_api.vocabulary import EntityDescription, Quality
from confluxius.storage.statistics import StatisticsStore
from confluxius.storage.statistics_accumulator import Accumulator, HourSums

log = logging.getLogger(__name__)

QUEUE_SIZE = 10_000
JUMP_SECONDS = 5.0  # a wall clock that differs this much from the monotonic one has jumped


def _kind_of(description: EntityDescription) -> str:
    """How the statistics count an entity: "counter", "power" or "measurement"."""
    if description.value_behavior != "measurement":
        return "counter"
    return "power" if description.measurement_class == "power" else "measurement"


class StatisticsService:
    def __init__(
        self,
        *,
        clock: Clock,
        bus: EventBus,
        registry: Registry,
        store: StatisticsStore,
        offset_for: Callable[[int], int],
        flush_seconds: float,
        stored_counters: Mapping[str, Decimal] | None = None,
    ) -> None:
        self._clock = clock
        self._registry = registry
        self._store = store
        self._offset_for = offset_for
        self._flush_seconds = flush_seconds
        # where the first reading of a counter after a start counts from: the last counted
        # reading stored with the statistics. Not a restored state: it may stem from a time
        # when the entity was no counter; without a stored reading the first one is the base.
        self._baselines = dict(stored_counters or {})
        self._subscription = bus.subscribe(StateChanged, name="statistics", maxsize=QUEUE_SIZE)
        self._accumulators: dict[str, Accumulator] = {}
        self._flushed_counters: dict[str, Decimal] = {}
        self._last_wall: float | None = None
        self._last_mono = 0.0
        self._errors = 0

    @property
    def flush_seconds(self) -> float:
        return self._flush_seconds

    def counters(self) -> dict[str, int]:
        return {
            "rows": self._store.merged,  # parts merged in the database thread
            "entities": len(self._accumulators),
            "errors": self._errors
            + self._store.errors
            + sum(acc.errors for acc in self._accumulators.values()),
            "dropped": self._subscription.dropped,
            "retried": self._store.retried,
            "dropped_parts": self._store.dropped_parts,
        }

    async def read(self) -> None:
        while True:
            event = await self._subscription.get()
            self._guarded_take(event.state)

    async def flush_periodically(self) -> None:
        while True:
            await self._clock.sleep(self._flush_seconds)
            self.flush()

    def drain_and_flush(self) -> None:
        """For stopping: take what is still queued on the bus and write all sums."""
        for event in self._subscription.drain():
            self._guarded_take(event.state)
        self._subscription.close()
        self.flush()

    def discard(self) -> None:
        """Stop listening and forget the sums (the platform fell back to diagnose mode)."""
        self._subscription.close()
        self._accumulators.clear()

    def flush(self) -> None:
        """Write the sums since the last flush as partial rows."""
        try:
            now = self._now()
            rows: list[StatRow] = []
            changed: dict[str, Decimal] = {}
            for uid, acc in self._accumulators.items():
                acc.close(now)
                rows.extend(self._row(uid, acc.kind, sums) for sums in acc.take())
                last = acc.last_counter
                if (
                    acc.kind == "counter"
                    and last is not None
                    and self._flushed_counters.get(uid) != last
                ):
                    changed[uid] = last
            if rows or changed:
                self._store.write(rows, counters=changed)
                self._flushed_counters.update(changed)
        except Exception as error:  # noqa: BLE001 - one failing flush must not end the service
            self._errors += 1
            log.error("statistics: cannot write the sums: %s", type(error).__name__)

    # --- internals --------------------------------------------------------------------

    def _now(self) -> float:
        """The wall time. If the wall clock has jumped against the monotonic one (a time sync
        after a boot without a real-time clock), the time up to the jump counts by the
        monotonic clock and the time in between is not counted at all."""
        wall = self._clock.utc_now().timestamp()
        mono = self._clock.monotonic()
        if self._last_wall is not None:
            expected = self._last_wall + (mono - self._last_mono)
            if abs(wall - expected) > JUMP_SECONDS:
                for acc in self._accumulators.values():
                    acc.close(expected)
                    acc.skip_to(wall)
        self._last_wall, self._last_mono = wall, mono
        return wall

    def _guarded_take(self, state: State) -> None:
        try:
            self._take(state)
        except Exception as error:  # noqa: BLE001 - one bad state must not end the service
            self._errors += 1
            log.error("statistics: cannot take a state: %s", type(error).__name__)

    def _take(self, state: State) -> None:
        now = self._now()
        acc = self._accumulators.get(state.entity_uid)
        if acc is not None and self._changed_kind(state.entity_uid, acc):
            acc = None
        if acc is None:
            if not isinstance(state.value, Decimal):
                return  # truth values, texts and gaps of an entity we do not follow
            acc = self._new_accumulator(state.entity_uid)
            if acc is None:
                return
        acc.update(
            state.value if isinstance(state.value, Decimal) else None,
            state.quality is Quality.VALID,
            now,
        )

    def _changed_kind(self, entity_uid: str, acc: Accumulator) -> bool:
        """Has the description changed so that the entity is counted differently? Then
        what was collected is written under the old kind and the accumulator goes: a
        counter reading from before the change is no baseline after it."""
        try:
            description = self._registry.entity(entity_uid).description
        except RegistryError:
            return False
        if _kind_of(description) == acc.kind:
            return False
        self.flush()
        del self._accumulators[entity_uid]
        self._flushed_counters.pop(entity_uid, None)
        self._baselines.pop(entity_uid, None)
        return True

    def _new_accumulator(self, entity_uid: str) -> Accumulator | None:
        try:
            description = self._registry.entity(entity_uid).description
        except RegistryError:
            return None  # not registered (yet): not counted, not an error
        kind = _kind_of(description)
        baseline = self._baselines.pop(entity_uid, None) if kind == "counter" else None
        acc = Accumulator(kind, baseline=baseline)
        self._accumulators[entity_uid] = acc
        return acc

    def _row(self, uid: str, kind: str, sums: HourSums) -> StatRow:
        mean = None
        if kind != "counter" and sums.seconds > 0:
            try:
                mean = sums.weighted / sums.seconds
            except ArithmeticError:
                self._errors += 1
        return StatRow(
            entity_uid=uid,
            period_start=sums.hour_start,
            utc_offset_seconds=self._offset_for(sums.hour_start),
            valid_ms=min(round(sums.seconds * 1000), HOUR_MS),
            mean=mean,
            minimum=sums.minimum,
            maximum=sums.maximum,
            increase=sums.increase,
            energy_positive=sums.energy_positive,
            energy_negative=sums.energy_negative,
        )
