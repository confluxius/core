"""The hourly sums of one entity, computed from its stream of states.

A value holds from the moment it arrives until the next event (a step function). Only valid
numbers count. Segments are cut at UTC hour boundaries. Everything is O(1) per event and
writes nothing: the owner takes the sums now and then (`take`) and stores them as partial rows.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

HOUR = 3600
ZERO = Decimal(0)


@dataclass(slots=True)
class HourSums:
    """The sums of one entity in one UTC hour, or in a part of it."""

    hour_start: int
    seconds: Decimal = ZERO  # valid seconds
    weighted: Decimal = ZERO  # sum of value times seconds (measurement, power)
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    increase: Decimal | None = None  # counters
    energy_positive: Decimal | None = None  # power: unit times hours (watt hours for W)
    energy_negative: Decimal | None = None


def _seconds(start: float, end: float) -> Decimal:
    """The length of a segment in seconds, in whole milliseconds. The boundaries are rounded
    and not the length, so that consecutive segments add up to exactly the whole."""
    return Decimal(round(end * 1000) - round(start * 1000)) / 1000


class Accumulator:
    """`kind` is "measurement", "power" or "counter"."""

    def __init__(self, kind: str, *, baseline: Decimal | None = None) -> None:
        self.kind = kind
        self.errors = 0  # events or segments skipped because of numbers at the decimal limit
        self._value: Decimal | None = None
        self._valid = False
        self._since: float | None = None
        self._last_counter = baseline
        self._hours: dict[int, HourSums] = {}

    @property
    def last_counter(self) -> Decimal | None:
        """The last counter reading that was counted: the baseline of the next one."""
        return self._last_counter

    def update(self, value: Decimal | None, valid: bool, now: float) -> None:
        """An event: the running segment ends at `now`, the new state holds from `now`."""
        self._advance(now)
        usable = valid and isinstance(value, Decimal)
        self._value = value if usable else None
        self._valid = usable
        self._since = now
        if usable and self.kind == "counter":
            self._count(value, now)

    def close(self, now: float) -> None:
        """End the running segment at `now` without changing the state (before `take`)."""
        self._advance(now)

    def skip_to(self, now: float) -> None:
        """Continue at `now` without counting the time since the last event: the wall clock
        jumped, the time in between is unknown."""
        if self._since is not None:
            self._since = now

    def take(self) -> list[HourSums]:
        """The sums since the last call, oldest hour first; they start again from zero."""
        taken = [
            sums
            for _, sums in sorted(self._hours.items())
            if sums.seconds > 0 or sums.increase is not None
        ]
        self._hours = {}
        for sums in taken:  # the energy was summed as value times seconds; one division here
            if sums.energy_positive is not None:
                sums.energy_positive /= HOUR
            if sums.energy_negative is not None:
                sums.energy_negative /= HOUR
        return taken

    # --- internals --------------------------------------------------------------------

    def _advance(self, now: float) -> None:
        since = self._since
        if since is None or now <= since:
            return
        self._since = now
        if not self._valid or self._value is None:
            return
        start = since
        while start < now:
            hour = int(start // HOUR * HOUR)
            end = min(now, hour + HOUR)
            self._segment(hour, _seconds(start, end))
            start = end

    def _sums(self, hour: int) -> HourSums:
        sums = self._hours.get(hour)
        if sums is None:
            sums = self._hours[hour] = HourSums(hour)
        return sums

    def _segment(self, hour: int, seconds: Decimal) -> None:
        if seconds <= 0:
            return
        value = self._value
        assert value is not None
        sums = self._sums(hour)
        if self.kind == "counter":
            sums.seconds += seconds
            return
        try:
            weighted = value * seconds
            positive = negative = None
            if self.kind == "power":
                positive = max(value, ZERO) * seconds
                negative = max(-value, ZERO) * seconds
            total = sums.weighted + weighted
            if positive is not None and negative is not None:
                positive += sums.energy_positive or ZERO
                negative += sums.energy_negative or ZERO
        except ArithmeticError:
            self.errors += 1
            return
        sums.seconds += seconds
        sums.weighted = total
        sums.minimum = value if sums.minimum is None else min(sums.minimum, value)
        sums.maximum = value if sums.maximum is None else max(sums.maximum, value)
        if positive is not None and negative is not None:
            sums.energy_positive = positive
            sums.energy_negative = negative

    def _count(self, value: Decimal, now: float) -> None:
        if value < 0:  # a read error that was passed through: neither a step nor a baseline
            self.errors += 1
            return
        last, self._last_counter = self._last_counter, value
        if last is None:
            return  # the first reading is only the baseline
        try:
            step = value - last if value >= last else value  # a drop: reset or a swapped meter
            sums = self._sums(int(now // HOUR * HOUR))
            sums.increase = (sums.increase or ZERO) + step
        except ArithmeticError:
            self.errors += 1
