"""Finished periods kept in memory, so that a view opened again reads only its last period.

The last period with values is never kept but read with every request: it may still grow.
An hour written before it makes everything kept of that request void. Nothing here is locked:
only the database thread, which also writes the hours, may use it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from confluxius.core.statistics import PeriodStat, TooManyRows
from confluxius.storage.statistics_periods import RawHour, aggregate, local_day

MAX_PERIODS = 10_000  # eight values over a year in days and over a month in hours

Key = tuple[str, str, int]  # entity, period, start of the window
Fetch = Callable[[int, int, int], Sequence[RawHour]]  # start, end, most rows
Written = Callable[[int], tuple[int, int | None]]  # StatisticsStore.changed_from


@dataclass(frozen=True, slots=True)
class _Kept:
    periods: list[PeriodStat]  # all but the last one
    hours: int  # in them
    tail_s: int  # the first hour of the last period
    token: int  # of the writes seen


def _tail_start(rows: Sequence[RawHour], hours: int, period: str) -> int | None:
    """The first hour of the last period, which has `hours` rows; None: they are not simply the
    last ones, because a change of the time zone led back to an earlier day."""
    before, tail = rows[:-hours], rows[-hours:]
    if period == "hour" or not before:
        return tail[0][0]
    follows = max(map(local_day, before)) < min(map(local_day, tail))
    return tail[0][0] if follows else None


class PeriodMemory:
    def __init__(self, limit: int = MAX_PERIODS) -> None:
        self._limit = limit
        self._kept: dict[Key, _Kept] = {}  # the least used first
        self.size = 0  # periods in memory

    def read(
        self, key: Key, end_s: int, max_rows: int, written: Written, fetch: Fetch
    ) -> list[PeriodStat]:
        """The periods from the start in `key` to `end_s`. Raises TooManyRows for more than
        `max_rows` hours."""
        kept = self._take(key)
        if kept is not None and self._holds(kept, end_s, written):
            found = self._continue(key, kept, end_s, max_rows, written, fetch)
            if found is not None:
                return found
        return self._read_on(key, _Kept([], 0, key[2], 0), end_s, max_rows, written, fetch)

    @staticmethod
    def _holds(kept: _Kept, end_s: int, written: Written) -> bool:
        _, changed = written(kept.token)
        return end_s > kept.tail_s and (changed is None or changed >= kept.tail_s)

    def _continue(
        self, key: Key, kept: _Kept, end_s: int, max_rows: int, written: Written, fetch: Fetch
    ) -> list[PeriodStat] | None:
        """The kept periods and what follows them; None: it does not simply follow."""
        found = self._read_on(key, kept, end_s, max_rows, written, fetch)
        following = found[len(kept.periods) :]
        if following and following[0].start > kept.periods[-1].start:
            return found
        self._take(key)
        return None

    def _read_on(
        self, key: Key, kept: _Kept, end_s: int, max_rows: int, written: Written, fetch: Fetch
    ) -> list[PeriodStat]:
        """Read from the last period on and keep what is finished now."""
        rows = fetch(kept.tail_s, end_s, max_rows - kept.hours + 1)
        if kept.hours + len(rows) > max_rows:
            raise TooManyRows
        period = key[1]
        found = aggregate(rows, period)
        periods = kept.periods + found
        if len(periods) > 1 and found:
            tail_s = _tail_start(rows, found[-1].hours, period)
            if tail_s is not None:
                hours = kept.hours + len(rows) - found[-1].hours
                self._keep(key, _Kept(periods[:-1], hours, tail_s, written(0)[0]))
        return periods

    def _take(self, key: Key) -> _Kept | None:
        kept = self._kept.pop(key, None)
        if kept is not None:
            self.size -= len(kept.periods)
        return kept

    def _keep(self, key: Key, kept: _Kept) -> None:
        if len(kept.periods) > self._limit:
            return
        self._kept[key] = kept
        self.size += len(kept.periods)
        while self.size > self._limit:
            self._take(next(iter(self._kept)))
