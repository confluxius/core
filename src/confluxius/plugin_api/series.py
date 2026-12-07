"""Series data type for forecasts and prices.

A series holds points that are each valid for ``[start, start + resolution)``.
Every change produces a new series with a higher version, so older versions stay readable.
"""

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

DEFAULT_RESOLUTION = timedelta(minutes=15)

_DAY = timedelta(days=1)


def _require_utc(moment: datetime) -> None:
    offset = moment.utcoffset()
    if offset is None or offset != timedelta(0):
        raise ValueError("timestamp must be timezone-aware UTC")


@dataclass(frozen=True, slots=True)
class SeriesResult:
    """What `publish_series` returns: the key, the version and whether it was written."""

    key: str
    version: int
    created: bool  # False: the points equal the newest version, nothing was written


@dataclass(frozen=True, slots=True)
class SeriesPoint:
    start: datetime
    value: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class Series:
    key: str
    version: int
    created_at: datetime
    resolution: timedelta = DEFAULT_RESOLUTION
    points: tuple[SeriesPoint, ...] = ()
    unit: str = ""

    def __post_init__(self) -> None:
        if self.version < 1:
            raise ValueError("version must be at least 1")
        _require_utc(self.created_at)
        if (
            self.resolution <= timedelta(0)
            or self.resolution % timedelta(seconds=1) != timedelta(0)
            or _DAY % self.resolution != timedelta(0)
        ):
            raise ValueError(
                "resolution must be a positive whole number of seconds dividing one day"
            )
        previous: datetime | None = None
        for point in self.points:
            _require_utc(point.start)
            midnight = point.start.astimezone(UTC).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            if (point.start - midnight) % self.resolution != timedelta(0):
                raise ValueError("point start is not aligned to the resolution")
            if previous is not None and point.start <= previous:
                raise ValueError("points must be strictly ascending")
            if not isinstance(point.value, Decimal):
                raise ValueError("point value must be a Decimal")  # noqa: TRY004
            if not point.value.is_finite():
                raise ValueError("point value must be finite")
            previous = point.start

    def value_at(self, moment: datetime) -> Decimal | None:
        """Value of the point whose interval contains ``moment``, else None."""
        _require_utc(moment)
        index = bisect_right(self.points, moment, key=lambda point: point.start) - 1
        if index < 0:
            return None
        point = self.points[index]
        if moment < point.start + self.resolution:
            return point.value
        return None

    def end(self) -> datetime | None:
        """End of validity of the last point, None for an empty series."""
        if not self.points:
            return None
        return self.points[-1].start + self.resolution


def _same_key(items: list[Series]) -> None:
    if len({item.key for item in items}) > 1:
        raise ValueError("series have different keys")


def latest(series: Iterable[Series]) -> Series | None:
    """The series with the highest version, None if there is none."""
    items = list(series)
    _same_key(items)
    return max(items, key=lambda item: item.version, default=None)


def as_of(series: Iterable[Series], moment: datetime) -> Series | None:
    """The series with the newest ``created_at`` not after ``moment``."""
    _require_utc(moment)
    items = list(series)
    _same_key(items)
    candidates = [item for item in items if item.created_at <= moment]
    return max(candidates, key=lambda item: item.created_at, default=None)
