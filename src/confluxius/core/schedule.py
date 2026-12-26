"""Schedules of read groups: model, reading from the configuration, due times.

A schedule is one trigger and a list of conditions. The conditions of a list must all hold
(AND); several schedules at the same place are alternatives (OR). Pure code: no asyncio,
no clock; times are aware datetimes in UTC."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Literal

from confluxius.plugin_api.schema import Issue

if TYPE_CHECKING:
    from confluxius.core.suncalendar import SunCalendar

MAX_SCHEDULES = 16  # per place
MAX_CONDITIONS = 16  # per schedule
MIN_EVERY = 1.0
MAX_EVERY = 86400.0
MAX_OFFSET = 240.0  # minutes

_DURATION = re.compile(r"(\d+(?:\.\d+)?)([smh]?)")
_UNIT = {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0}
_CLOCK = re.compile(r"(\d\d):(\d\d)")


@dataclass(frozen=True, slots=True)
class Every:
    seconds: float


@dataclass(frozen=True, slots=True)
class At:
    times: tuple[time, ...]
    catch_up: bool = False


@dataclass(frozen=True, slots=True)
class SunEvent:
    event: Literal["sunrise", "sunset"]
    offset_minutes: float = 0.0
    fallback_at: time | None = None


@dataclass(frozen=True, slots=True)
class Window:
    start: time
    end: time


@dataclass(frozen=True, slots=True)
class SunUp:
    """The sun is up (or down, with `up` False). The day is shortened by the minutes after
    sunrise and before sunset; negative values lengthen it."""

    up: bool
    after_sunrise_minutes: float = 0.0
    before_sunset_minutes: float = 0.0


@dataclass(frozen=True, slots=True)
class EntityIs:
    entity_uid: str
    op: Literal["is", "in", "above", "below"]
    value: object  # a scalar for "is", a sorted tuple for "in", a Decimal for above/below


Trigger = Every | At | SunEvent
Condition = Window | SunUp | EntityIs


@dataclass(frozen=True, slots=True)
class Schedule:
    trigger: Trigger
    when: tuple[Condition, ...] = ()


ScheduleSet = frozenset[Schedule]


def parse_duration(raw: object) -> float | None:
    """Seconds from a number or a text with unit s, m or h; None if it is not one."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        try:
            value = float(raw)
        except OverflowError:  # an integer beyond float range
            return None
    elif isinstance(raw, str):
        found = _DURATION.fullmatch(raw)
        if found is None:
            return None
        value = float(found.group(1)) * _UNIT[found.group(2)]
    else:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _clock_time(raw: object) -> time | None:
    if not isinstance(raw, str):
        return None
    found = _CLOCK.fullmatch(raw)
    if found is None:
        return None
    hour, minute = int(found.group(1)), int(found.group(2))
    return time(hour, minute) if hour < 24 and minute < 60 else None


def _offset(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        value = float(raw)
    except OverflowError:  # an integer beyond float range
        return None
    return value if math.isfinite(value) and abs(value) <= MAX_OFFSET else None


def _decimal(raw: object) -> Decimal | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _scalar(raw: object) -> object:
    """A value to compare a state with: text and bool as they are, numbers as Decimal."""
    if isinstance(raw, (str, bool)):
        return raw
    return _decimal(raw)


def _sort_key(item: object) -> str:
    return f"{type(item).__name__}:{item!r}"


class _Reader:
    def __init__(self) -> None:
        self.issues: list[Issue] = []

    def fail(self, path: tuple, code: str, **params: object) -> None:
        self.issues.append(Issue(path, code, params))

    def schedules(self, raw: object, path: tuple) -> frozenset[Schedule]:
        if not isinstance(raw, list) or not all(isinstance(e, Mapping) for e in raw):
            self.fail(path, "wrong_type", expected="a list of schedules")
            return frozenset()
        if len(raw) > MAX_SCHEDULES:
            self.fail(path, "too_many", maximum=MAX_SCHEDULES)
            return frozenset()
        found = set()
        for index, entry in enumerate(raw):
            schedule = self.schedule(entry, (*path, index))
            if schedule is not None:
                found.add(schedule)
        return frozenset(found)

    def schedule(self, raw: Mapping, path: tuple) -> Schedule | None:
        triggers = [key for key in ("every", "at", "sun") if key in raw]
        if len(triggers) != 1:
            self.fail(path, "schedule_trigger")
            return None
        kind = triggers[0]
        allowed = {"every": {"every", "when"}, "at": {"at", "catch_up", "when"}}.get(
            kind, {"sun", "offset_minutes", "fallback_at", "when"}
        )
        before = len(self.issues)
        for key in raw:
            if key not in allowed:
                self.fail((*path, key), "condition_invalid")
        trigger = self.trigger(kind, raw, path)
        when = self.conditions(raw.get("when", []), (*path, "when"))
        if trigger is None or when is None or len(self.issues) != before:
            return None
        return Schedule(trigger, tuple(sorted(when, key=_sort_key)))

    def trigger(self, kind: str, raw: Mapping, path: tuple) -> Trigger | None:
        if kind == "every":
            seconds = parse_duration(raw["every"])
            if seconds is None or not MIN_EVERY <= seconds <= MAX_EVERY:
                self.fail((*path, "every"), "duration_invalid", minimum=1, maximum=86400)
                return None
            return Every(seconds)
        if kind == "at":
            return self.at(raw, path)
        event = raw["sun"]
        if event not in ("sunrise", "sunset"):
            self.fail((*path, "sun"), "condition_invalid")
            return None
        offset = _offset(raw.get("offset_minutes", 0))
        if offset is None:
            self.fail((*path, "offset_minutes"), "offset_invalid", maximum=MAX_OFFSET)
            return None
        fallback = None
        if "fallback_at" in raw:
            fallback = _clock_time(raw["fallback_at"])
            if fallback is None:
                self.fail((*path, "fallback_at"), "time_invalid")
                return None
        return SunEvent(event, offset, fallback)

    def at(self, raw: Mapping, path: tuple) -> At | None:
        value = raw["at"]
        items = value if isinstance(value, list) else [value]
        if not items or len(items) > MAX_CONDITIONS:
            self.fail((*path, "at"), "time_invalid")
            return None
        times = []
        for index, item in enumerate(items):
            parsed = _clock_time(item)
            if parsed is None:
                where = (*path, "at", index) if isinstance(value, list) else (*path, "at")
                self.fail(where, "time_invalid")
                return None
            times.append(parsed)
        catch_up = raw.get("catch_up", False)
        if not isinstance(catch_up, bool):
            self.fail((*path, "catch_up"), "wrong_type", expected="true or false")
            return None
        return At(tuple(sorted(set(times))), catch_up)

    def conditions(self, raw: object, path: tuple) -> list[Condition] | None:
        if not isinstance(raw, list):
            self.fail(path, "wrong_type", expected="a list of conditions")
            return None
        if len(raw) > MAX_CONDITIONS:
            self.fail(path, "too_many", maximum=MAX_CONDITIONS)
            return None
        found: list[Condition] = []
        for index, entry in enumerate(raw):
            condition = self.condition(entry, (*path, index))
            if condition is None:
                return None
            if condition not in found:
                found.append(condition)
        return found

    def condition(self, raw: object, path: tuple) -> Condition | None:
        if not isinstance(raw, Mapping):
            self.fail(path, "condition_invalid")
            return None
        if "window" in raw and set(raw) == {"window"}:
            return self.window(raw["window"], (*path, "window"))
        if "sun" in raw and set(raw) <= {"sun", "after_sunrise_minutes", "before_sunset_minutes"}:
            if raw["sun"] not in ("up", "down"):
                self.fail((*path, "sun"), "condition_invalid")
                return None
            offsets = []
            for key in ("after_sunrise_minutes", "before_sunset_minutes"):
                offset = _offset(raw.get(key, 0))
                if offset is None:
                    self.fail((*path, key), "offset_invalid", maximum=MAX_OFFSET)
                    return None
                offsets.append(offset)
            return SunUp(raw["sun"] == "up", offsets[0], offsets[1])
        if "entity" in raw:
            return self.entity(raw, path)
        self.fail(path, "condition_invalid")
        return None

    def window(self, raw: object, path: tuple) -> Window | None:
        if not isinstance(raw, Mapping) or set(raw) != {"from", "to"}:
            self.fail(path, "condition_invalid")
            return None
        start, end = _clock_time(raw["from"]), _clock_time(raw["to"])
        if start is None or end is None:
            self.fail((*path, "from" if start is None else "to"), "time_invalid")
            return None
        if start == end:
            self.fail(path, "window_empty")
            return None
        return Window(start, end)

    def entity(self, raw: Mapping, path: tuple) -> EntityIs | None:
        uid = raw["entity"]
        if not isinstance(uid, str) or uid.count(":") < 2:
            self.fail((*path, "entity"), "condition_invalid")
            return None
        ops = [key for key in raw if key != "entity"]
        if len(ops) != 1 or ops[0] not in ("is", "in", "above", "below"):
            self.fail(path, "condition_invalid")
            return None
        op = ops[0]
        value = raw[op]
        if op in ("above", "below"):
            number = _decimal(value)
            if number is None or isinstance(value, str):
                self.fail((*path, op), "condition_invalid")
                return None
            return EntityIs(uid, op, number)
        if op == "is":
            scalar = _scalar(value)
            if scalar is None:
                self.fail((*path, op), "condition_invalid")
                return None
            return EntityIs(uid, "is", scalar)
        if not isinstance(value, list) or not value or len(value) > MAX_CONDITIONS:
            self.fail((*path, op), "condition_invalid")
            return None
        scalars = [_scalar(item) for item in value]
        if any(item is None for item in scalars):
            self.fail((*path, op), "condition_invalid")
            return None
        return EntityIs(uid, "in", tuple(sorted(set(scalars), key=_sort_key)))


def parse_schedules(raw: object, path: tuple[str | int, ...]) -> tuple[ScheduleSet, list[Issue]]:
    """The schedules of one place in their normal form, and the issues found. Never raises;
    a schedule with an issue is left out."""
    reader = _Reader()
    found = reader.schedules(raw, path)
    return found, reader.issues


# --- due times --------------------------------------------------------------------------------

HORIZON_DAYS = 400  # a schedule without a due time within this many days has none
NEAR_DAYS = 4  # searched first: almost every schedule set has its next run in them
_CHUNK = timedelta(days=4)
_MINUTE = timedelta(minutes=1)

Span = tuple[datetime, datetime | None]  # [start, end); None: no end
Timed = Window | SunUp


@dataclass(frozen=True, slots=True)
class Due:
    """The next run of a schedule set. `edge`: the start of a condition or the first run at all;
    the scheduler adds the spread of the group. `missed`: `every` points that fell between the
    last run and now (or the end of its condition) and are skipped."""

    at: datetime
    schedule: Schedule
    edge: bool
    missed: int


def local_instant(day: date, moment: time, zone: tzinfo) -> datetime:
    """The UTC instant of a local date and time. In a doubled hour the first one; in a skipped
    hour the instant of the change (the first local time after the gap)."""
    naive = datetime.combine(day, moment)
    instant = naive.replace(tzinfo=zone, fold=0).astimezone(UTC)
    if instant.astimezone(zone).replace(tzinfo=None) == naive:
        return instant
    # in a gap: walk back to the change; bounded by the size of the gap (at most a day)
    for _ in range(24 * 60 + 1):
        earlier = instant - _MINUTE
        if earlier.astimezone(zone).replace(tzinfo=None) < naive:
            break
        instant = earlier
    return instant


def _merge(spans: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _intersect(
    a: list[tuple[datetime, datetime]], b: list[tuple[datetime, datetime]]
) -> list[tuple[datetime, datetime]]:
    out = []
    i = j = 0
    while i < len(a) and j < len(b):
        start, end = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if start < end:
            out.append((start, end))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def _local_days(lo: datetime, hi: datetime, zone: tzinfo) -> list[date]:
    first = lo.astimezone(zone).date() - timedelta(days=2)
    last = hi.astimezone(zone).date() + timedelta(days=1)
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _sun_spans(
    condition: SunUp, days: list[date], calendar: SunCalendar, zone: tzinfo
) -> list[tuple[datetime, datetime]]:
    up: list[tuple[datetime, datetime]] = []
    for day in days:
        span = calendar.day_span(
            day, condition.after_sunrise_minutes, condition.before_sunset_minutes
        )
        if span == "day":
            midnight = local_instant(day, time(0), zone)
            up.append((midnight, local_instant(day + timedelta(days=1), time(0), zone)))
        elif isinstance(span, tuple):
            up.append(span)
    up = _merge(up)
    if condition.up:
        return up
    spans = []
    cursor = local_instant(days[0], time(0), zone)
    for start, end in up:
        if start > cursor:
            spans.append((cursor, start))
        cursor = max(cursor, end)
    outer_end = local_instant(days[-1], time(0), zone)
    if cursor < outer_end:
        spans.append((cursor, outer_end))
    return spans


def _condition_spans(
    condition: Timed,
    lo: datetime,
    hi: datetime,
    calendar: SunCalendar | None,
    zone: tzinfo,
) -> list[tuple[datetime, datetime]]:
    """Where a time condition holds within [lo, hi)."""
    days = _local_days(lo, hi, zone)
    if isinstance(condition, Window):
        spans = []
        for day in days:
            end_day = day if condition.start < condition.end else day + timedelta(days=1)
            spans.append(
                (
                    local_instant(day, condition.start, zone),
                    local_instant(end_day, condition.end, zone),
                )
            )
    elif calendar is None:
        return []
    else:
        spans = _sun_spans(condition, days, calendar, zone)
    clipped = [(max(s, lo), min(e, hi)) for s, e in _merge(spans)]
    return [(s, e) for s, e in clipped if s < e]


def _spans_between(
    conditions: list[Timed],
    lo: datetime,
    hi: datetime,
    calendar: SunCalendar | None,
    zone: tzinfo,
) -> list[tuple[datetime, datetime]]:
    result = [(lo, hi)]
    for condition in conditions:
        result = _intersect(result, _condition_spans(condition, lo, hi, calendar, zone))
        if not result:
            break
    return result


def _next_span(conditions: list[Timed], after: datetime, ctx: _Context) -> Span | None:
    """The first span that ends after `after`, its start cut to `after`; None within the
    horizon."""
    if not conditions:
        return (after, None)
    calendar, zone = ctx.calendar, ctx.zone
    limit = max(after, ctx.now) + timedelta(days=ctx.horizon_days)  # `after` may be long ago
    lo = after
    while lo < limit:
        hi = lo + _CHUNK
        spans = _spans_between(conditions, lo, hi, calendar, zone)
        if spans:
            start, end = spans[0]
            while end == hi and hi < limit:  # the span goes on in the next chunk
                lo, hi = hi, hi + _CHUNK
                following = _spans_between(conditions, lo, hi, calendar, zone)
                if not following or following[0][0] != lo:
                    break
                end = following[0][1]
            return (start, end)
        lo = hi
    return None


def _holds(
    conditions: list[Timed], at: datetime, calendar: SunCalendar | None, zone: tzinfo
) -> bool:
    return bool(_spans_between(conditions, at, at + timedelta(microseconds=1), calendar, zone))


def condition_holds(
    condition: Timed, at: datetime, calendar: SunCalendar | None, zone: tzinfo
) -> bool:
    """Whether a time condition holds at `at`."""
    return _holds([condition], at, calendar, zone)


class _Context:
    def __init__(
        self,
        now: datetime,
        last: datetime | None,
        last_interval: datetime | None,
        calendar: SunCalendar | None,
        zone: tzinfo,
        horizon_days: int,
    ) -> None:
        self.horizon_days = horizon_days  # how far ahead the search goes
        self.now = now
        self.last = last
        self.last_interval = last if last_interval is None else last_interval
        self.calendar = calendar
        self.zone = zone


def _every_due(
    schedule: Schedule, every: Every, conditions: list[Timed], ctx: _Context
) -> Due | None:
    now, last = ctx.now, ctx.last_interval
    step = timedelta(seconds=every.seconds)
    if last is not None:
        span = _next_span(conditions, last, ctx)
        if span is not None and span[0] == last:  # the last run lies in this span
            end = span[1]
            count = max(1, math.ceil((now - last) / step))
            candidate = last + count * step
            bound = now if end is None else min(now, end)
            missed = max(0, math.ceil((bound - last) / step) - 1)
            if end is None or candidate < end:
                return Due(candidate, schedule, edge=False, missed=missed)
            following = _next_span(conditions, max(now, end), ctx)
            if following is None:
                return None
            return Due(max(now, following[0]), schedule, edge=True, missed=missed)
    span = _next_span(conditions, now, ctx)
    if span is None:
        return None
    return Due(max(now, span[0]), schedule, edge=True, missed=0)


def _first_occurrence(
    schedule: Schedule,
    occurrences: Callable[[date], list[datetime]],
    conditions: list[Timed],
    ctx: _Context,
) -> Due | None:
    today = ctx.now.astimezone(ctx.zone).date()
    for offset in range(-1, ctx.horizon_days + 1):
        for at in occurrences(today + timedelta(days=offset)):
            if at < ctx.now or (ctx.last is not None and at <= ctx.last):
                continue
            if _holds(conditions, at, ctx.calendar, ctx.zone):
                return Due(at, schedule, edge=False, missed=0)
    return None


def _at_due(schedule: Schedule, trigger: At, conditions: list[Timed], ctx: _Context) -> Due | None:
    def occurrences(day: date) -> list[datetime]:
        return [local_instant(day, moment, ctx.zone) for moment in trigger.times]

    if trigger.catch_up and ctx.last is None:
        today = ctx.now.astimezone(ctx.zone).date()
        if any(
            at < ctx.now and _holds(conditions, at, ctx.calendar, ctx.zone)
            for at in occurrences(today)
        ):
            return Due(ctx.now, schedule, edge=True, missed=0)
    return _first_occurrence(schedule, occurrences, conditions, ctx)


def _sun_due(
    schedule: Schedule, trigger: SunEvent, conditions: list[Timed], ctx: _Context
) -> Due | None:
    calendar = ctx.calendar
    if calendar is None:
        return None

    def occurrences(day: date) -> list[datetime]:
        times = calendar.times(day)
        if times.polar is not None:
            fallback = trigger.fallback_at
            return [] if fallback is None else [local_instant(day, fallback, ctx.zone)]
        moment = times.sunrise if trigger.event == "sunrise" else times.sunset
        assert moment is not None
        return [moment + timedelta(minutes=trigger.offset_minutes)]

    return _first_occurrence(schedule, occurrences, conditions, ctx)


def next_due(
    schedules: ScheduleSet,
    *,
    now: datetime,
    last: datetime | None,
    calendar: SunCalendar | None,
    zone: tzinfo,
    time_trusted: bool = True,
    last_interval: datetime | None = None,
) -> Due | None:
    """The next run of a schedule set after the run that was due at `last` (None: none yet).

    `last_interval` is the same moment for `every` triggers, taken from the monotonic clock: after
    a jump of the wall clock intervals keep their pace, while a clock time that already ran is
    not repeated. Without it, `last` serves both.

    Entity conditions are not looked at: the scheduler checks them when the run is due.
    Without trusted time, `at` and `sun` triggers have no due time and time conditions hold."""
    near = _Context(now, last, last_interval, calendar, zone, NEAR_DAYS)
    due = _earliest(schedules, near, time_trusted)
    # The day at the end of the near search is not decided by it: a sun event may be shifted by
    # hours. What was not found is later than that, so an earlier due time is the first one.
    if due is not None and due.at < now + timedelta(days=NEAR_DAYS - 1):
        return due
    far = _Context(now, last, last_interval, calendar, zone, HORIZON_DAYS)
    return _earliest(schedules, far, time_trusted)


def _earliest(schedules: ScheduleSet, ctx: _Context, time_trusted: bool) -> Due | None:
    """The first due time of a schedule set within the horizon of `ctx`."""
    candidates: list[Due] = []
    for schedule in sorted(schedules, key=_sort_key):
        conditions: list[Timed] = (
            [c for c in schedule.when if isinstance(c, (Window, SunUp))] if time_trusted else []
        )
        trigger = schedule.trigger
        due: Due | None
        if isinstance(trigger, Every):
            due = _every_due(schedule, trigger, conditions, ctx)
        elif not time_trusted:
            due = None
        elif isinstance(trigger, At):
            due = _at_due(schedule, trigger, conditions, ctx)
        else:
            due = _sun_due(schedule, trigger, conditions, ctx)
        if due is not None:
            candidates.append(due)
    if not candidates:
        return None
    return min(candidates, key=lambda due: due.at)  # min keeps the first of equal ones


def with_night(schedules: ScheduleSet, *, night: SunUp, day: SunUp, interval: float) -> ScheduleSet:
    """The schedules of a group while its device sleeps at night: every interval runs by day
    and, if `interval` is not 0, at night at least `interval` apart. `at` and `sun` stay."""
    out: set[Schedule] = set()
    for schedule in schedules:
        trigger = schedule.trigger
        if not isinstance(trigger, Every):
            out.add(schedule)
            continue
        out.add(Schedule(trigger, tuple(sorted({*schedule.when, day}, key=_sort_key))))
        if interval > 0:
            slow = Every(max(trigger.seconds, float(interval)))
            out.add(Schedule(slow, tuple(sorted({*schedule.when, night}, key=_sort_key))))
    return frozenset(out)
