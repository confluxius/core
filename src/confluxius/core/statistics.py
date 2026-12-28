"""The shape of the hourly statistics. They live in core because the storage writes them and
the status API shows them; the web layer may not import the storage."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple

PERIODS = ("hour", "day", "month", "year")
HOUR_SECONDS = 3600
HOUR_MS = 3_600_000


class TooManyRows(Exception):
    """A statistics request would read more hourly rows than one request may."""


@dataclass(frozen=True, slots=True)
class StatRow:
    """One hour of one entity (or a part of it: partial rows of an hour are merged)."""

    entity_uid: str
    period_start: int  # UTC seconds since the epoch, the start of the hour
    utc_offset_seconds: int  # offset of the local time at the start of the hour
    valid_ms: int  # milliseconds in which the value was valid (at most an hour)
    mean: Decimal | None  # weighted by the valid seconds; None for counters
    minimum: Decimal | None
    maximum: Decimal | None
    increase: Decimal | None  # counters only
    energy_positive: Decimal | None  # power only: unit times hours
    energy_negative: Decimal | None


class HourRow(NamedTuple):
    """The part of a StatRow the balance looks at; a year has tens of thousands of them, and a
    tuple is far quicker to make than a frozen dataclass."""

    period_start: int
    utc_offset_seconds: int
    valid_ms: int
    increase: Decimal | None = None
    energy_positive: Decimal | None = None
    energy_negative: Decimal | None = None


@dataclass(frozen=True, slots=True)
class PeriodStat:
    """An hour, day, month or year. `start` is the UTC time of an hour (`2026-11-21T10:00:00Z`)
    or the local date of a longer period (`2026-11-21`, `2026-11`, `2026`)."""

    start: str
    hours: int
    valid_seconds: int  # the valid time, rounded to whole seconds
    mean: Decimal | None
    minimum: Decimal | None
    maximum: Decimal | None
    increase: Decimal | None
    energy_positive: Decimal | None
    energy_negative: Decimal | None
