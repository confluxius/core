"""Hours, days, months and years from the stored hourly rows, in local time.

The local time of an hour is its UTC start plus the offset stored with the row, so a day of
the past keeps its 23 or 25 hours and a later change of the time zone moves nothing.

The numbers stay the texts of the database until they are needed: turning all of them into
decimals takes longer than reading them (measured on a Pi 2).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import NamedTuple

from confluxius.core.statistics import PERIODS, PeriodStat

DAY_SECONDS = 86400
ZERO = Decimal(0)
_KEY_FORMAT = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}


class RawHour(NamedTuple):
    """One hour as it is stored. A plain tuple in this order, straight from the database, does
    as well: the functions here take the fields by their place."""

    period_start: int
    utc_offset_seconds: int
    valid_ms: int
    mean: str | None
    minimum: str | None
    maximum: str | None
    increase: str | None
    energy_positive: str | None
    energy_negative: str | None


def local_day(row: RawHour) -> int:
    """The number of the local day the hour belongs to."""
    return (row[0] + row[1]) // DAY_SECONDS


def _hour_text(start: int) -> str:
    return datetime.fromtimestamp(start, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sum(texts: Sequence[str | None]) -> Decimal | None:
    present = [Decimal(text) for text in texts if text is not None]
    return sum(present, ZERO) if present else None


def _sums(*columns: Sequence[str | None]) -> list[Decimal | None]:
    try:
        return [_sum(texts) for texts in columns]
    except ArithmeticError:  # numbers at the limit of the decimal range
        return [None] * len(columns)


def _bound(texts: Sequence[str | None], pick: Callable) -> Decimal | None:
    """The lowest or highest number. Floats find it; those that are the same as a float are
    compared exactly."""
    present = [text for text in texts if text is not None]
    if not present:
        return None
    floats = [float(text) for text in present]
    best = pick(floats)
    return pick(Decimal(t) for t, number in zip(present, floats, strict=True) if number == best)


def _weighted_mean(valid: Sequence[int], means: Sequence[str | None]) -> Decimal | None:
    weighted = [(Decimal(m), ms) for m, ms in zip(means, valid, strict=True) if m and ms > 0]
    if not weighted:
        return None
    try:
        return sum((mean * ms for mean, ms in weighted), ZERO) / sum(ms for _, ms in weighted)
    except ArithmeticError:  # numbers at the limit of the decimal range
        return None


def _period(start: str, rows: Sequence[RawHour]) -> PeriodStat:
    _, _, valid, means, lows, highs, increases, positives, negatives = zip(*rows, strict=True)
    increase, positive, negative = _sums(increases, positives, negatives)
    return PeriodStat(
        start=start,
        hours=len(rows),
        valid_seconds=(sum(valid) + 500) // 1000,
        mean=_weighted_mean(valid, means),
        minimum=_bound(lows, min),
        maximum=_bound(highs, max),
        increase=increase,
        energy_positive=positive,
        energy_negative=negative,
    )


def _number(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


def _unsigned_zero(text: str | None) -> Decimal | None:
    """The number as a sum would give it: never a minus zero."""
    return None if text is None else ZERO + Decimal(text)


def _hour(row: RawHour) -> PeriodStat:
    """A single hour as it is stored: there is nothing to sum up."""
    start, _, valid, mean, low, high, increase, positive, negative = row
    return PeriodStat(
        start=_hour_text(start),
        hours=1,
        valid_seconds=(valid + 500) // 1000,
        mean=_unsigned_zero(mean) if valid > 0 else None,
        minimum=_number(low),
        maximum=_number(high),
        increase=_unsigned_zero(increase),
        energy_positive=_unsigned_zero(positive),
        energy_negative=_unsigned_zero(negative),
    )


def aggregate(rows: Sequence[RawHour], period: str) -> list[PeriodStat]:
    """The rows as periods, oldest first. `hour` gives one period per row."""
    if period not in PERIODS:
        raise ValueError(f"unknown period {period!r}")
    if period == "hour":
        return [_hour(row) for row in rows]
    form = _KEY_FORMAT[period]
    groups: dict[str, list[RawHour]] = {}
    of_day: dict[int, list[RawHour]] = {}  # the group of each local day
    for item in rows:
        day = local_day(item)
        group = of_day.get(day)
        if group is None:  # the text of a date is dear: once a day, not once an hour
            local = datetime.fromtimestamp(day * DAY_SECONDS, UTC)
            group = of_day[day] = groups.setdefault(local.strftime(form), [])
        group.append(item)
    return [_period(key, groups[key]) for key in sorted(groups)]
