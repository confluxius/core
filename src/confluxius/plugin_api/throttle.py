"""Publish throttle: a meter sends every second or so, the states change once per interval."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal


@dataclass(slots=True)
class _Window:
    last_published: float
    total: Decimal = Decimal(0)
    count: int = 0
    last: Decimal = Decimal(0)


class Throttle:
    """Per point: the first value passes at once, then one value per interval.

    A momentary value is published as the mean of everything offered since the last
    publication, a counter reading as the most recent one. An interval of 0 disables
    throttling for the point."""

    def __init__(self, default: float, per_point: Mapping[str, float]) -> None:
        self._default = default
        self._per_point = dict(per_point)
        self._windows: dict[str, _Window] = {}

    def offer(self, point: str, value: Decimal, now: float, *, counter: bool) -> Decimal | None:
        interval = self._per_point.get(point, self._default)
        window = self._windows.get(point)
        if window is None or interval <= 0:
            self._windows[point] = _Window(last_published=now)
            return value
        window.total += value
        window.count += 1
        window.last = value
        if now - window.last_published < interval:
            return None
        result = window.last if counter else window.total / window.count
        # advance on a grid, so telegrams that arrive a little off the interval do not make
        # every publication slip; resync when more than one interval behind
        window.last_published += interval
        if now - window.last_published >= interval:
            window.last_published = now
        window.total = Decimal(0)
        window.count = 0
        return result
