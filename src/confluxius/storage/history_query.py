"""Reducing a long series of raw values to a bounded number of points."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from decimal import Decimal

from confluxius.core.history import RawPoint
from confluxius.plugin_api.vocabulary import Quality

POINTS_PER_BUCKET = 3  # lowest, highest and one other point


def _numeric(point: RawPoint) -> bool:
    return (
        point.quality is Quality.VALID
        and isinstance(point.value, Decimal)
        and not isinstance(point.value, bool)
    )


class Thinner:
    """Reduces a series sorted by time to at most `max_points` points, fed in pieces.

    The range is cut into equal buckets; a bucket keeps its lowest and highest valid number
    (peaks stay visible) and the last of all other points (text, truth values, gaps, bad
    quality), so at most three points per bucket.
    """

    def __init__(self, start_ms: int, end_ms: int, max_points: int) -> None:
        self._start = start_ms
        self._buckets = max(1, max_points // POINTS_PER_BUCKET)
        self._width = max(1, -(-(end_ms - start_ms) // self._buckets))
        self._result: list[RawPoint] = []
        self._current = -1
        self._lowest: RawPoint | None = None
        self._highest: RawPoint | None = None
        self._other: RawPoint | None = None

    def add_all(self, points: Iterable[RawPoint]) -> None:
        for point in points:
            self.add(point)

    def add(self, point: RawPoint) -> None:
        index = min(self._buckets - 1, max(0, (point.ts_ms - self._start) // self._width))
        if index != self._current:
            self._close()
            self._current = index
            self._lowest = self._highest = self._other = None
        if _numeric(point):
            if self._lowest is None or point.value < self._lowest.value:
                self._lowest = point
            if self._highest is None or point.value > self._highest.value:
                self._highest = point
        else:
            self._other = point

    def result(self) -> list[RawPoint]:
        self._close()
        self._lowest = self._highest = self._other = None
        return self._result

    def _close(self) -> None:
        chosen = {id(p): p for p in (self._lowest, self._highest, self._other) if p is not None}
        self._result.extend(sorted(chosen.values(), key=lambda p: p.ts_ms))


def thin(points: Iterable[RawPoint], start_ms: int, end_ms: int, max_points: int) -> list[RawPoint]:
    """At most `max_points` points of a series sorted by time (see `Thinner`).

    A short sequence is returned as it is; `points` may also be a stream."""
    if isinstance(points, Sequence) and len(points) <= max_points:
        return list(points)
    thinner = Thinner(start_ms, end_ms, max_points)
    thinner.add_all(points)
    return thinner.result()
