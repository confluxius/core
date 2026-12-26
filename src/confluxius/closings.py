"""Writes the daily closings of the energy balance.

Every few minutes the service looks at the closed local days of the lookback window. A day
without a closing gets version 1; once an hour the closed days are recomputed and a day whose
balance or role assignment differs from its newest version gets the next version. Nothing is
ever changed or removed, and a failing run is logged and tried again: the recording goes on.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, date, timedelta, tzinfo
from typing import TypeVar

from confluxius.core.balance import REQUIRED, Assignment, BalancePeriod, Spans, balance_periods
from confluxius.core.clock import Clock
from confluxius.core.closings import (
    StoredClosing,
    canonical,
    closable_days,
    day_bounds,
    day_has_data,
    revision_reason,
)
from confluxius.core.statistics import StatRow
from confluxius.core.suncalendar import SunCalendar
from confluxius.storage.closings import (
    insert_closing,
    latest_by_day,
    list_range,
    versions_of,
)
from confluxius.storage.closings_settings import ClosingsSettings
from confluxius.storage.database import Database, transaction
from confluxius.storage.statistics import StatisticsStore
from confluxius.web.serialize import balance_item_json

log = logging.getLogger(__name__)

T = TypeVar("T")

FIRST_DELAY_SECONDS = 60  # devices register after the start
CHECK_SECONDS = 600
RECHECK_SECONDS = 3600
REQUIRED_SET = frozenset(REQUIRED)


def _revisions(
    todo: list[date],
    items: Mapping[str, BalancePeriod],
    with_data: set[date],
    latest: Mapping[str, StoredClosing],
) -> list[tuple[date, str, dict[str, object], str]]:
    """The days to write with the reason, content and roles (JSON) of their next version: those
    with data whose balance or roles differ from their newest version, or that have none. A day
    on which nothing had one of the required roles is not closed."""
    new = []
    for day in todo:
        item = items.get(day.isoformat())
        if item is None or day not in with_data or not REQUIRED_SET <= item.entities.keys():
            continue
        roles = item.entities
        content = balance_item_json(item)
        stored = latest.get(day.isoformat())
        reason = revision_reason(
            None if stored is None else (stored.roles, stored.content), content, roles
        )
        if reason is not None:
            new.append((day, reason, content, canonical(roles)))
    return new


def zone_name(zone: tzinfo) -> str:
    return getattr(zone, "key", None) or zone.tzname(None) or "UTC"


class ClosingService:
    def __init__(
        self,
        database: Database,
        statistics: StatisticsStore | None,
        *,
        clock: Clock,
        assignment: Callable[[], Assignment],
        calendar: Callable[[], SunCalendar | None],
        zone: Callable[[], tzinfo],
        settings: ClosingsSettings,
    ) -> None:
        self._db = database
        self._statistics = statistics
        self._clock = clock
        self._assignment = assignment
        self._calendar = calendar
        self._zone = zone
        self._settings = settings

    async def check(self, *, recheck: bool) -> int:
        """Write the missing closings and, with `recheck`, a version for each closed day whose
        result changed. Returns the number of versions written."""
        if self._statistics is None:
            return 0
        zone = self._zone()
        wait = timedelta(minutes=self._settings.wait_minutes)
        days = closable_days(self._clock.utc_now(), zone, wait, self._settings.lookback_days)
        keys = [day.isoformat() for day in days]
        latest = await self._db.call(lambda conn: latest_by_day(conn, keys))
        name = zone_name(zone)
        # a closed day keeps the zone it was cut in: a changed location does not rewrite it
        todo = [
            day
            for day in days
            if day.isoformat() not in latest or (recheck and latest[day.isoformat()].zone == name)
        ]
        assignment = self._assignment()
        if not todo or assignment.missing or not assignment.uids:
            return 0
        # a day beyond each end: the hour before a day shows the gap that a counter's first
        # hour makes up (catch_up), and a half-hour zone puts hours of a day on both sides
        start_s = day_bounds(todo[0] - timedelta(days=1), zone)[0]
        end_s = day_bounds(todo[-1] + timedelta(days=1), zone)[1]
        calendar = self._calendar()  # its own: compute runs in the database thread

        def compute(rows: dict[str, list[StatRow]], spans: Spans) -> tuple[dict, set[date]]:
            items = {
                item.start: item
                for item in balance_periods(
                    assignment,
                    rows,
                    start_s,
                    end_s,
                    "day",
                    calendar=calendar,
                    zone=zone,
                    spans=spans,
                )
            }
            return items, {day for day in todo if day_has_data(rows, day)}

        items, with_data = await self._statistics.read_balance(
            assignment.uids, start_s, end_s, compute, siblings=assignment.siblings
        )
        closed_at = self._clock.utc_now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        new = _revisions(todo, items, with_data, latest)
        if not new:
            return 0

        def write(conn: sqlite3.Connection) -> int:
            for day, reason, content, roles in new:
                start, end = day_bounds(day, zone)
                insert_closing(
                    conn,
                    day=day.isoformat(),
                    closed_at=closed_at,
                    reason=reason,
                    zone=name,
                    start_s=start,
                    end_s=end,
                    roles=roles,
                    content=json.dumps(content, sort_keys=True),
                )
            return len(new)

        return await self._db.call(transaction(write))

    async def range(
        self, first_day: str, last_day: str, *, all_versions: bool
    ) -> list[StoredClosing]:
        return await self._db.call(
            lambda conn: list_range(conn, first_day, last_day, all_versions=all_versions)
        )

    async def versions(self, day: str) -> list[StoredClosing]:
        return await self._db.call(lambda conn: versions_of(conn, day))

    def today(self) -> str:
        """The current local day."""
        return self._clock.utc_now().astimezone(self._zone()).date().isoformat()

    async def run(self) -> None:
        """The loop of the state group: check every ten minutes, recheck once an hour."""
        await self._clock.sleep(FIRST_DELAY_SECONDS)
        last_recheck: float | None = None
        reported: set[str] = set()
        while True:
            now = self._clock.monotonic()
            due = last_recheck is None or now - last_recheck >= RECHECK_SECONDS
            try:
                written = await self.check(recheck=due)
                if due:
                    last_recheck = now
                if written:
                    log.info("closings: %d version(s) written", written)
            except Exception as error:  # noqa: BLE001 - the recording must go on
                name = type(error).__name__
                if name not in reported:
                    reported.add(name)
                    log.error("closings failed: %s", name)
            await self._clock.sleep(CHECK_SECONDS)
