"""The state of charge over one local day: means of 15 minutes from the stored values, or those
of the hours once the stored values are deleted."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, tzinfo
from decimal import Decimal
from typing import TYPE_CHECKING

from confluxius.core.clock import Clock
from confluxius.core.closings import day_bounds
from confluxius.core.power_curve import SLOT_MS, slot_means

if TYPE_CHECKING:
    from confluxius.storage.history import HistoryStore
    from confluxius.storage.statistics import StatisticsStore

HOLD_MS = 900_000  # it changes slowly, and some batteries are asked only every few minutes
CHUNK_MS = 3 * 3_600_000
HOUR = 3600
HALF_AN_HOUR_MS = 1_800_000


@dataclass(frozen=True, slots=True)
class DayCurve:
    start_s: int
    slot_seconds: int
    values: list[Decimal | None]  # whole percent; empty: nothing is known of the day

    def extreme(self, pick: Callable[..., Decimal]) -> tuple[Decimal, datetime] | None:
        """The lowest or the highest value and the start of the first slot with it."""
        known = [value for value in self.values if value is not None]
        if not known:
            return None
        value = pick(known)
        at = self.start_s + self.values.index(value) * self.slot_seconds
        return value, datetime.fromtimestamp(at, UTC)


class ChargeHistory:
    def __init__(
        self,
        *,
        history: Callable[[], HistoryStore | None],
        statistics: Callable[[], StatisticsStore | None],
        clock: Clock,
        zone: Callable[[], tzinfo | None],
    ) -> None:
        self._history = history
        self._statistics = statistics
        self._clock = clock
        self._zone = zone

    def zone(self) -> tzinfo:
        return self._zone() or UTC

    def today(self) -> date:
        """The day at the place of the plant."""
        return self._clock.utc_now().astimezone(self.zone()).date()

    def start_of(self, day: date) -> datetime:
        return datetime.fromtimestamp(day_bounds(day, self.zone())[0], UTC)

    async def curve(self, uid: str, day: date) -> DayCurve:
        start_s, end_s = day_bounds(day, self.zone())
        end_s = max(start_s, min(end_s, int(self._clock.utc_now().timestamp())))
        values = await self._quarters(uid, start_s * 1000, end_s * 1000 // SLOT_MS * SLOT_MS)
        if any(value is not None for value in values):
            return DayCurve(start_s, SLOT_MS // 1000, values)
        return DayCurve(start_s, HOUR, await self._hours(uid, start_s, end_s // HOUR * HOUR))

    async def _quarters(self, uid: str, start_ms: int, end_ms: int) -> list[Decimal | None]:
        history = self._history()
        if history is None or end_ms <= start_ms:
            return []
        points: list[tuple[int, float | None]] = []
        for begin in range(start_ms - HOLD_MS, end_ms, CHUNK_MS):
            found = await history.read_powers([uid], begin, min(begin + CHUNK_MS, end_ms))
            points += found[uid]
        if not points:
            return []
        return await asyncio.to_thread(slot_means, points, start_ms, end_ms, hold_ms=HOLD_MS)

    async def _hours(self, uid: str, start_s: int, end_s: int) -> list[Decimal | None]:
        statistics = self._statistics()
        if statistics is None or end_s <= start_s:
            return []
        means = {
            row.period_start: Decimal(round(row.mean))
            for row in await statistics.read_hours(uid, start_s, end_s)
            if row.mean is not None and row.valid_ms >= HALF_AN_HOUR_MS
        }
        values = [means.get(start) for start in range(start_s, end_s, HOUR)]
        return values if means else []
