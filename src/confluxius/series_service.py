"""Publishing, reading and cleaning up the versioned series in `series.db`.

Plugins publish through the plugin context, the status API reads. Every failure of the file at
run time is a `SeriesUnavailable`; a failing cleanup is logged once per kind and tried again,
the platform goes on.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import TypeVar

from confluxius.core.clock import Clock
from confluxius.core.series import SeriesInfo, SeriesResult, SeriesUnavailable
from confluxius.plugin_api.series import Series, SeriesPoint
from confluxius.storage.database import Database, transaction
from confluxius.storage.series import (
    delete_old,
    info_of,
    insert_version,
    list_latest,
    list_versions,
    read_series,
)
from confluxius.storage.series_settings import SeriesSettings

log = logging.getLogger(__name__)

T = TypeVar("T")

FIRST_DELAY_SECONDS = 120
CLEANUP_SECONDS = 6 * 3600
BATCH_VERSIONS = 50


class SeriesService:
    def __init__(self, database: Database, *, clock: Clock, settings: SeriesSettings) -> None:
        self._db = database
        self._clock = clock
        self._settings = settings
        self._written = 0
        self._unchanged = 0
        self._errors = 0
        self._cleaned = 0
        self._last_cleanup: datetime | None = None
        self._known: set[str] = set()  # keys seen so far: published, or listed by the last run

    async def _call(self, work: Callable[[sqlite3.Connection], T]) -> T:
        try:
            return await self._db.call(work)
        except (sqlite3.Error, OSError, RuntimeError):
            # a failing or closed file: not a server error of whoever asked
            raise SeriesUnavailable from None

    async def publish(
        self,
        key: str,
        points: Sequence[SeriesPoint],
        *,
        resolution: timedelta,
        unit: str,
    ) -> SeriesResult:
        created_at = self._clock.utc_now()
        rows = [(int(point.start.timestamp()), format(point.value, "f")) for point in points]

        def write(conn: sqlite3.Connection) -> tuple[int, bool]:
            return insert_version(
                conn,
                key=key,
                created_at=created_at,
                resolution_s=int(resolution.total_seconds()),
                unit=unit,
                points=rows,
            )

        try:
            version, created = await self._call(transaction(write))
        except SeriesUnavailable:
            self._errors += 1
            raise
        self._known.add(key)
        if created:
            self._written += 1
        else:
            self._unchanged += 1
        return SeriesResult(key=key, version=version, created=created)

    async def read(
        self,
        key: str,
        *,
        version: int | None = None,
        as_of: datetime | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> Series | None:
        start_s = None if start is None else int(start.timestamp())
        end_s = None if end is None else int(end.timestamp())
        return await self._call(
            lambda conn: read_series(
                conn, key, version=version, as_of=as_of, start_s=start_s, end_s=end_s
            )
        )

    async def keys(self) -> list[SeriesInfo]:
        found = await self._call(list_latest)
        self._known.update(info.key for info in found)
        return found

    async def versions(self, key: str, limit: int) -> list[SeriesInfo]:
        return await self._call(lambda conn: list_versions(conn, key, limit))

    async def info(self, key: str, version: int | None = None) -> SeriesInfo | None:
        return await self._call(lambda conn: info_of(conn, key, version))

    async def cleanup(self) -> int:
        """Delete the versions older than `keep_days`, in batches; the newest version of every
        key stays. Returns the number of versions deleted."""
        cutoff = self._clock.utc_now() - timedelta(days=self._settings.keep_days)
        total = 0
        while True:
            removed = await self._call(
                transaction(lambda conn: delete_old(conn, cutoff, BATCH_VERSIONS))
            )
            total += removed
            if removed < BATCH_VERSIONS:
                break
            await asyncio.sleep(0)  # other work on the file goes in between
        self._cleaned += total
        self._last_cleanup = self._clock.utc_now()
        return total

    async def run(self) -> None:
        """The loop of the state group: a cleanup two minutes after the start, then every six
        hours."""
        await self._clock.sleep(FIRST_DELAY_SECONDS)
        reported: set[str] = set()
        while True:
            try:
                removed = await self.cleanup()
                await self.keys()  # so that the health block knows the keys of an earlier run
                if removed:
                    log.info("series: %d old version(s) removed", removed)
            except Exception as error:  # noqa: BLE001 - the platform must go on
                name = type(error).__name__
                if name not in reported:
                    reported.add(name)
                    log.error("series failed: %s", name)
            await self._clock.sleep(CLEANUP_SECONDS)

    def counters(self) -> dict[str, int]:
        return {
            "versions_written": self._written,
            "unchanged": self._unchanged,
            "publish_errors": self._errors,
            "cleaned": self._cleaned,
        }

    def status(self) -> dict[str, object]:
        return {
            "available": True,
            "keys": len(self._known),
            **self.counters(),
            "last_cleanup": None
            if self._last_cleanup is None
            else self._last_cleanup.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
