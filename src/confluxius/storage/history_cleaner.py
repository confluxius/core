"""Retention and size limit of the raw history, in small portions.

The database has one thread. A long delete would hold up every other write (the saved
states, the next bundle), so rows go in portions with a pause in between.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta, tzinfo

from confluxius.core.clock import Clock
from confluxius.storage.history import HistoryStore
from confluxius.storage.history_settings import HistorySettings

log = logging.getLogger(__name__)

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
SIZE_TARGET = 0.9  # a size cleanup stops at this share of the limit
SIZE_FLOOR_MS = 24 * 3600 * 1000  # raw values of the last day are never removed for size


def next_run_delay(now: datetime, at: time, tz: tzinfo | None) -> float:
    """Seconds from `now` to the next local `at` (strictly after now); UTC without a zone."""
    zone = tz or UTC
    local = now.astimezone(zone)
    candidate = datetime.combine(local.date(), at, tzinfo=zone)
    if candidate.astimezone(UTC) <= now:
        candidate = datetime.combine(local.date() + timedelta(days=1), at, tzinfo=zone)
    return (candidate.astimezone(UTC) - now).total_seconds()


class HistoryCleaner:
    def __init__(
        self,
        *,
        clock: Clock,
        store: HistoryStore,
        settings: HistorySettings,
        keep_days_for: Callable[[str], int],
        tz: Callable[[], tzinfo | None],
        portion_rows: int = 5000,
        pause_seconds: float = 0.05,
        startup_delay_seconds: float = 120.0,
    ) -> None:
        self._clock = clock
        self._store = store
        self._settings = settings
        self._keep_days_for = keep_days_for
        self._tz = tz
        self._portion = portion_rows
        self._pause = pause_seconds
        self._startup_delay = startup_delay_seconds
        self._expired = 0
        self._for_size = 0
        self._size_hits = 0
        self._unreachable = 0
        self._last_run = 0

    def counters(self) -> dict[str, int]:
        return {
            "deleted_expired": self._expired,
            "deleted_for_size": self._for_size,
            "size_limit_hits": self._size_hits,
            "size_limit_unreachable": self._unreachable,
            "last_run": self._last_run,
        }

    async def run(self) -> None:
        """Clean once after the start (this also catches up a missed night), then daily."""
        await self._clock.sleep(self._startup_delay)
        while True:
            await self._guarded()
            await self._clock.sleep(
                next_run_delay(self._clock.utc_now(), self._settings.cleanup_time, self._tz())
            )

    async def _guarded(self) -> None:
        try:
            await self.clean_once()
        except Exception as error:  # noqa: BLE001 - a failed cleanup must not end the loop
            log.error("history cleanup failed: %s", type(error).__name__)

    async def clean_once(self) -> None:
        await self._expire()
        await self._enforce_size()
        self._last_run = int(self._clock.utc_now().timestamp())

    async def _expire(self) -> None:
        now_ms = int(self._clock.utc_now().timestamp() * 1000)
        for uid in await self._store.entity_uids():
            cutoff = now_ms - self._keep_days_for(uid) * DAY_MS
            self._expired += await self._delete_before(uid, cutoff)

    async def _delete_before(self, uid: str, cutoff_ms: int) -> int:
        total = 0
        while True:
            deleted = await self._store.delete_older(uid, cutoff_ms, self._portion)
            total += deleted
            if deleted < self._portion:
                return total
            await self._clock.sleep(self._pause)

    async def _enforce_size(self) -> None:
        limit = self._settings.max_database_mb * 1024 * 1024
        if limit <= 0 or await self._store.used_bytes() <= limit:
            return
        self._size_hits += 1
        log.warning(
            "history exceeds the size limit of %d MB: removing the oldest raw values",
            self._settings.max_database_mb,
        )
        floor = int(self._clock.utc_now().timestamp() * 1000) - SIZE_FLOOR_MS
        while await self._store.used_bytes() > SIZE_TARGET * limit:
            oldest = await self._store.oldest_ts()
            if oldest is None or oldest >= floor:
                # the rest of the database, or the last day alone, is above the limit
                self._unreachable += 1
                log.warning(
                    "the size limit of %d MB is too small: keeping the raw values of the last day",
                    self._settings.max_database_mb,
                )
                return
            cutoff = min(oldest + HOUR_MS, floor)  # each pass removes at least the oldest hour
            for uid in await self._store.entity_uids():
                self._for_size += await self._delete_before(uid, cutoff)
