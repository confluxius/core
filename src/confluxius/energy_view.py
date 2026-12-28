"""The views of the energy page: one local day, month or year with its total, its series, the
curve of the day and the hints. Finished views are kept in memory; nothing is stored."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from decimal import Decimal
from typing import TYPE_CHECKING

from confluxius.core.balance import (
    HOUR,
    Assignment,
    BalanceView,
    Spans,
    assign,
    balance_view,
    is_dark,
)
from confluxius.core.balance_hints import hints_of
from confluxius.core.clock import Clock
from confluxius.core.energy import EnergyView
from confluxius.core.power_curve import HOLD_MS, SLOT_MS, power_curve
from confluxius.core.registry import EntityRecord
from confluxius.core.statistics import HourRow
from confluxius.core.suncalendar import SunCalendar

if TYPE_CHECKING:
    from confluxius.storage.history import HistoryStore
    from confluxius.storage.statistics import StatisticsStore

KEPT = 24  # views in memory
# seconds a view of a running period may be shown again before it is read anew
FRESH = {"day": 60.0, "month": 60.0, "year": 900.0}
CHUNK = 31 * 24 * HOUR  # hours one database call reads
RAW_CHUNK_MS = 3 * 3_600_000
LOOKBACK = 48 * HOUR  # rows read before a view, to see a gap that reaches into it
WRITE_MARGIN_S = 30  # for the writing itself


@dataclass(frozen=True, slots=True)
class _Plant:
    """What a view depends on besides the rows."""

    assignment: Assignment
    current: Assignment  # without removed devices
    place: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class _Kept:
    view: EnergyView
    plant: _Plant
    token: int  # of the writes seen
    expires: float | None  # monotonic; None: the period is over


@dataclass(frozen=True, slots=True)
class _Window:
    span: str
    day: date
    start_s: int
    end_s: int


class EnergyViews:
    def __init__(
        self,
        *,
        statistics: Callable[[], StatisticsStore | None],
        history: Callable[[], HistoryStore | None],
        entities: Callable[[], Iterable[EntityRecord]],
        calendar: Callable[[], SunCalendar | None],
        place: Callable[[], Mapping[str, object]],
        zone: Callable[[], tzinfo | None],
        clock: Clock,
        write_delay: Callable[[], float],
    ) -> None:
        self._statistics = statistics
        self._history = history
        self._entities = entities
        self._calendar = calendar
        self._place = place
        self._zone = zone
        self._clock = clock
        self._write_delay = write_delay  # seconds until a finished hour is written completely
        self._views: dict[tuple[str, date], _Kept] = {}
        self._lock = asyncio.Lock()  # one computation at a time

    @property
    def kept(self) -> int:
        return len(self._views)

    def today(self) -> date:
        """The day at the place of the plant."""
        return self._clock.utc_now().astimezone(self._local()).date()

    async def get(self, span: str, day: date) -> EnergyView | None:
        """The view that holds `day`; None without statistics."""
        key = (span, _first_day(span, day))
        found = self._fresh(key)
        if found is not None:
            return found
        async with self._lock:
            found = self._fresh(key)  # another request may have computed it meanwhile
            return found if found is not None else await self._compute(*key)

    def _local(self) -> tzinfo:
        return self._zone() or UTC

    def _plant(self) -> _Plant:
        records = list(self._entities())
        place = tuple(sorted((k, str(v)) for k, v in self._place().items()))
        return _Plant(assign(records, history=True), assign(records), place)

    def _fresh(self, key: tuple[str, date]) -> EnergyView | None:
        kept = self._views.get(key)
        store = self._statistics()
        if kept is None or store is None or kept.plant != self._plant():
            return None
        if kept.expires is not None:
            return kept.view if self._clock.monotonic() < kept.expires else None
        token, changed = store.changed_from(kept.token)
        if changed is not None and changed < kept.view.until.timestamp():
            return None
        self._views[key] = _Kept(kept.view, kept.plant, token, None)
        return kept.view

    async def _compute(self, span: str, first: date) -> EnergyView | None:
        store = self._statistics()
        if store is None:
            return None
        plant, zone = self._plant(), self._local()
        window = _Window(
            span, first, _midnight(first, zone), _midnight(_next_first_day(span, first), zone)
        )
        token, _ = store.changed_from(0)  # before reading: a write from now on counts as new
        now_s = int(self._clock.utc_now().timestamp())
        written_s = now_s - int(self._write_delay()) - WRITE_MARGIN_S
        until = max(window.start_s, min(window.end_s, written_s // HOUR * HOUR))
        found = await self._read(store, plant, window, until, now_s, zone)
        expires = None if until == window.end_s else self._clock.monotonic() + FRESH[span]
        self._views.pop((span, first), None)
        self._views[(span, first)] = _Kept(found, plant, token, expires)
        while len(self._views) > KEPT:
            del self._views[next(iter(self._views))]
        return found

    async def _read(
        self,
        store: StatisticsStore,
        plant: _Plant,
        window: _Window,
        until: int,
        now_s: int,
        zone: tzinfo,
    ) -> EnergyView:
        assignment = plant.assignment
        spans = await store.spans_of(sorted({*assignment.uids, *assignment.siblings}))
        data_from = min((spans[uid][0] for uid in assignment.uids if uid in spans), default=None)
        begin = until if data_from is None else min(max(window.start_s, data_from), until)
        earliest = begin if data_from is None else max(data_from, begin - LOOKBACK)
        rows = await _hours(store, assignment, earliest if begin < until else begin, until)
        calendar = self._calendar()  # its own: the thread below uses it
        view = await asyncio.to_thread(
            _balance, assignment, rows, begin, until, window.span, calendar, zone, spans
        )
        curve = None
        if window.span == "day" and data_from is not None and data_from < window.end_s:
            curve = await self._curve(plant.current, view, window, now_s, calendar)
        return EnergyView(
            span=window.span,
            day=window.day.isoformat(),
            zone=str(zone),
            start=datetime.fromtimestamp(window.start_s, zone),
            until=datetime.fromtimestamp(until, zone),
            first_day=None
            if data_from is None
            else datetime.fromtimestamp(data_from, zone).date().isoformat(),
            view=view,
            curve=curve,
            hints=hints_of(view, assignment, located=calendar is not None),
        )

    async def _curve(
        self,
        assignment: Assignment,
        view: BalanceView,
        window: _Window,
        now_s: int,
        calendar: SunCalendar | None,
    ) -> dict[str, list[Decimal | None]] | None:
        """The curve of a day, up to now; None without stored values."""
        history = self._history()
        if history is None:
            return None
        if view.total is not None:  # without a full hour yet nothing is known of the devices
            assignment = _there(assignment, view)
        start_ms = window.start_s * 1000
        end_ms = min(window.end_s * 1000, now_s * 1000 // SLOT_MS * SLOT_MS)
        uids = {s.entity_uid for powers in assignment.power.values() for s in powers.values()}
        points: dict[str, list[tuple[int, float | None]]] = {uid: [] for uid in uids}
        for start in range(start_ms - HOLD_MS, end_ms, RAW_CHUNK_MS):
            stop = min(start + RAW_CHUNK_MS, end_ms)
            for uid, found in (await history.read_powers(sorted(uids), start, stop)).items():
                points[uid] += found
        if not any(points.values()):
            return None
        removed = {
            s.source.quantity for s in view.shares if s.source.orphaned and s.energy_kwh is not None
        }
        since = {
            power.entity_uid: s.since * 1000
            for s in view.shares
            if s.since is not None
            and (power := assignment.power.get(s.source.quantity, {}).get(s.source.device_uid))
        }
        night = None if calendar is None else is_dark(calendar)
        found = await asyncio.to_thread(
            power_curve,
            assignment,
            points,
            start_ms,
            end_ms,
            night=night,
            leave_out=removed,
            since=since,
        )
        return found or None


def _there(assignment: Assignment, view: BalanceView) -> Assignment:
    """The assignment without the devices that came after the view."""
    there = {(s.source.quantity, s.source.device_uid) for s in view.shares}
    return Assignment(
        sources={
            q: [s for s in found if (q, s.device_uid) in there]
            for q, found in assignment.sources.items()
        },
        missing=assignment.missing,
        findings=assignment.findings,
        power={
            q: {device: s for device, s in found.items() if (q, device) in there}
            for q, found in assignment.power.items()
        },
    )


def _balance(
    assignment: Assignment,
    rows: Mapping[str, list[HourRow]],
    begin: int,
    until: int,
    span: str,
    calendar: SunCalendar | None,
    zone: tzinfo,
    spans: Spans,
) -> BalanceView:
    return balance_view(
        assignment, rows, begin, until, span, calendar=calendar, zone=zone, spans=spans
    )


async def _hours(
    store: StatisticsStore, assignment: Assignment, begin: int, until: int
) -> dict[str, list[HourRow]]:
    """The rows in chunks, so that writes get in between."""
    fields: dict[str, set[str]] = {uid: set() for uid in assignment.uids}
    for sources in assignment.sources.values():
        for source in sources:
            fields[source.entity_uid].add(source.field)
    rows: dict[str, list[HourRow]] = {uid: [] for uid in fields}
    for start in range(begin, until, CHUNK):
        part = await store.read_hours_of(fields, start, min(start + CHUNK, until))
        for uid, found in part.items():
            rows[uid] += found
    return rows


def _first_day(span: str, day: date) -> date:
    if span == "year":
        return day.replace(month=1, day=1)
    return day.replace(day=1) if span == "month" else day


def _next_first_day(span: str, first: date) -> date:
    if span == "day":
        return first + timedelta(days=1)
    later = first + timedelta(days=31 if span == "month" else 366)
    return _first_day(span, later)


def _midnight(day: date, zone: tzinfo) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=zone).timestamp())
