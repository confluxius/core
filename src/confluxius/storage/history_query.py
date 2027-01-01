"""Reducing a long series of raw values to a bounded number of points."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Generic, TypeVar

from confluxius.core.history import RawPoint
from confluxius.plugin_api.vocabulary import Quality

POINTS_PER_BUCKET = 3  # lowest, highest and one other point

T = TypeVar("T")
Entry = tuple[int, float | Decimal | None, T]  # time, number, what is kept


def entry_of(point: RawPoint) -> Entry[RawPoint]:
    value = point.value
    number = value if point.quality is Quality.VALID and isinstance(value, Decimal) else None
    return point.ts_ms, number, point


class Thinner(Generic[T]):
    """Reduces a series sorted by time to at most `max_points` entries, fed in pieces.

    The range is cut into equal buckets; a bucket keeps its lowest and highest valid number
    (peaks stay visible) and the last of all other entries (text, truth values, gaps, bad
    quality), so at most three per bucket. An entry is its time, its number (None for all
    others) and what is kept of it: a row of the database needs no decoding to be left out.
    """

    def __init__(self, start_ms: int, end_ms: int, max_points: int) -> None:
        self._start = start_ms
        self._buckets = max(1, max_points // POINTS_PER_BUCKET)
        self._width = max(1, -(-(end_ms - start_ms) // self._buckets))
        self._result: list[T] = []
        self._current = -1
        self._lowest: Entry[T] | None = None
        self._highest: Entry[T] | None = None
        self._low: float | Decimal = 0  # the numbers of these two
        self._high: float | Decimal = 0
        self._other: Entry[T] | None = None

    def add_all(self, entries: Iterable[Entry[T]]) -> None:
        for entry in entries:
            self.add(entry)

    def add(self, entry: Entry[T]) -> None:
        ts_ms, number, _ = entry
        index = self._bucket(ts_ms)
        if index != self._current:
            self._close()
            self._current = index
        if number is None:
            self._other = entry
            return
        if self._lowest is None or number < self._low:
            self._lowest, self._low = entry, number
        if self._highest is None or number > self._high:
            self._highest, self._high = entry, number

    def extremes(self, times: Sequence[int], numbers: Sequence[float]) -> list[int]:
        """The places of the first lowest and the first highest number of each bucket. Only these
        need to be added: all others would be left out. Works on whole buckets at once, a
        fraction of the time of looking at each number (measured on a Pi 2)."""
        places: list[int] = []
        begin = 0
        while begin < len(times):
            index = self._bucket(times[begin])
            end = len(times)
            if index < self._buckets - 1:
                end = bisect_left(times, self._start + (index + 1) * self._width, begin)
            part = numbers[begin:end]
            places += sorted({begin + part.index(min(part)), begin + part.index(max(part))})
            begin = end
        return places

    def _bucket(self, ts_ms: int) -> int:
        return min(self._buckets - 1, max(0, (ts_ms - self._start) // self._width))

    def result(self) -> list[T]:
        self._close()
        return self._result

    def _close(self) -> None:
        chosen = {id(e): e for e in (self._lowest, self._highest, self._other) if e is not None}
        self._result.extend(e[2] for e in sorted(chosen.values(), key=lambda e: e[0]))
        self._lowest = self._highest = self._other = None


def thin(points: Iterable[RawPoint], start_ms: int, end_ms: int, max_points: int) -> list[RawPoint]:
    """At most `max_points` points of a series sorted by time (see `Thinner`).

    A short sequence is returned as it is; `points` may also be a stream."""
    if isinstance(points, Sequence) and len(points) <= max_points:
        return list(points)
    thinner: Thinner[RawPoint] = Thinner(start_ms, end_ms, max_points)
    thinner.add_all(map(entry_of, points))
    return thinner.result()
