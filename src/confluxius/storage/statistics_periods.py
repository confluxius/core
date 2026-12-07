"""Hours, days, months and years from the stored hourly rows, in local time.

The local time of an hour is its UTC start plus the offset stored with the row, so a day of
the past keeps its 23 or 25 hours and a later change of the time zone moves nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.statistics import PERIODS, PeriodStat, StatRow

_KEY_FORMAT = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}


def _hour_text(start: int) -> str:
    return datetime.fromtimestamp(start, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sum(values: list[Decimal | None]) -> Decimal | None:
    present = [v for v in values if v is not None]
    return sum(present, Decimal(0)) if present else None


def _bound(values: list[Decimal | None], pick) -> Decimal | None:
    present = [v for v in values if v is not None]
    return pick(present) if present else None


def _weighted_mean(rows: Sequence[StatRow]) -> Decimal | None:
    weighted = [r for r in rows if r.mean is not None and r.valid_ms > 0]
    milliseconds = sum(r.valid_ms for r in weighted)
    if not weighted or milliseconds == 0:
        return None
    try:
        return sum((r.mean * r.valid_ms for r in weighted), Decimal(0)) / milliseconds
    except ArithmeticError:  # numbers at the limit of the decimal range
        return None


def _period(start: str, rows: Sequence[StatRow]) -> PeriodStat:
    try:
        increase = _sum([r.increase for r in rows])
        positive = _sum([r.energy_positive for r in rows])
        negative = _sum([r.energy_negative for r in rows])
    except ArithmeticError:
        increase = positive = negative = None
    return PeriodStat(
        start=start,
        hours=len(rows),
        valid_seconds=(sum(r.valid_ms for r in rows) + 500) // 1000,
        mean=_weighted_mean(rows),
        minimum=_bound([r.minimum for r in rows], min),
        maximum=_bound([r.maximum for r in rows], max),
        increase=increase,
        energy_positive=positive,
        energy_negative=negative,
    )


def aggregate(rows: Sequence[StatRow], period: str) -> list[PeriodStat]:
    """The rows as periods, oldest first. `hour` gives one period per row."""
    if period not in PERIODS:
        raise ValueError(f"unknown period {period!r}")
    if period == "hour":
        return [_period(_hour_text(r.period_start), [r]) for r in rows]
    form = _KEY_FORMAT[period]
    groups: dict[str, list[StatRow]] = {}
    for item in rows:
        local = datetime.fromtimestamp(item.period_start + item.utc_offset_seconds, UTC)
        groups.setdefault(local.strftime(form), []).append(item)
    return [_period(key, groups[key]) for key in sorted(groups)]
