"""Tracking of value triggers and the next time of time and sun triggers (Automationen 2a).

Pure: no clock, no tasks. The engine feeds the values and the monotonic time in and asks for
the deadlines and the next occurrences.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, tzinfo
from decimal import Decimal
from typing import Protocol

from confluxius.core.automation_eval import compare
from confluxius.core.automation_rules import SunTrigger, TimeTrigger, ValueTrigger
from confluxius.core.sun import SunTimes

SEARCH_DAYS = 8


class ValueTracker:
    """The state of one value trigger: it fires on the transition from "not satisfied" to
    "satisfied", after `for_minutes` of staying satisfied. The first value only sets the
    baseline.

    While a value is unknown (device offline) nothing is satisfied. Without `for_minutes` a
    transition during such a gap does not count. With it, the whole time starts again after the
    gap, unless the trigger has already fired since the value was last not satisfied."""

    def __init__(self, trigger: ValueTrigger) -> None:
        self._trigger = trigger
        self.reset()

    def reset(self) -> None:
        self._previous: bool | None = None
        self._pending = False  # not satisfied at some time, and no firing since then
        self._deadline: float | None = None

    def update(self, now: float, value: Decimal | str | None) -> bool:
        """Take a new value; true if the trigger fires now."""
        trigger = self._trigger
        satisfied = compare(value, trigger.above, trigger.below, trigger.equals)
        previous, self._previous = self._previous, satisfied
        if not satisfied:
            self._deadline = None
            if satisfied is False:
                self._pending = True
            return False
        if trigger.for_minutes == 0:
            return previous is False
        if self._pending and self._deadline is None:
            self._deadline = now + trigger.for_minutes * 60
        return False

    def deadline(self) -> float | None:
        """When a running `for_minutes` ends, in the time of `update`."""
        return self._deadline

    def due(self, now: float) -> bool:
        """True once when the deadline is reached with the value never having left."""
        if self._deadline is None or now < self._deadline:
            return False
        self._deadline = None
        self._pending = False
        return True


class _Calendar(Protocol):
    def times(self, day) -> SunTimes: ...


def _local(day, at, zone: tzinfo) -> datetime | None:
    """The local time `at` on `day` in UTC: none if the clock skips it, the earlier one if
    it occurs twice."""
    naive = datetime.combine(day, at)
    moment = naive.replace(tzinfo=zone, fold=0).astimezone(UTC)
    if moment.astimezone(zone).replace(tzinfo=None) != naive:
        return None
    return moment


def next_occurrence(
    trigger: TimeTrigger | SunTrigger,
    after: datetime,
    zone: tzinfo,
    calendar: _Calendar | None,
) -> datetime | None:
    """The next time of the trigger after `after` (UTC), or None within the next 8 days."""
    if isinstance(trigger, SunTrigger) and calendar is None:
        return None
    start = after.astimezone(zone).date()
    for number in range(SEARCH_DAYS + 1):
        day = start + timedelta(days=number)
        if isinstance(trigger, TimeTrigger):
            moment = _time_on(trigger, day, zone)
        else:
            assert calendar is not None
            moment = _sun_on(trigger, day, calendar)
        if moment is not None and moment > after:
            return moment
    return None


def _time_on(trigger: TimeTrigger, day, zone: tzinfo) -> datetime | None:
    """The time of the trigger on `day`: none on a day it skips."""
    if trigger.days and day.weekday() not in trigger.days:
        return None
    return _local(day, trigger.at, zone)


def _sun_on(trigger: SunTrigger, day, calendar: _Calendar) -> datetime | None:
    """The time of the trigger on `day`: none if the sun event does not happen."""
    times = calendar.times(day)
    event = times.sunrise if trigger.event == "sunrise" else times.sunset
    return None if event is None else event + timedelta(minutes=trigger.offset_minutes)
