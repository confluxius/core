"""A Forecast.Solar estimate as hours and days, and the sum over several planes.

The answer keys its values with the local time of the place, without an offset; the zone is in
`message.info.timezone`. A value of `watt_hours_period` is the energy from the timestamp before
it up to its own, so a timestamp in `(H, H+1]` belongs to the hour starting at `H` (in UTC).
Besides the full hours the answer names sunrise and sunset (`08:14:22`, `16:00:47`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from confluxius.plugin_api import SeriesPoint

HOUR = timedelta(hours=1)
MAX_VALUE = Decimal(10**9)  # Wh; far above any plane, keeps the stored text short
MAX_PLACE = 100
_KEY_FORMAT = "%Y-%m-%d %H:%M:%S"
_TINY = timedelta(microseconds=1)


class BadResponse(Exception):
    """The answer is not an estimate; the text is the error code."""


@dataclass(frozen=True, slots=True)
class Estimate:
    hours: Mapping[datetime, Decimal]  # start of the UTC hour -> Wh in that hour
    days: Mapping[date, Decimal]  # local date -> Wh
    zone: tzinfo
    place: str


def compass_to_api(compass: int) -> int:
    """Compass degrees (0 north, 90 east, 180 south) as Forecast.Solar counts (0 south)."""
    return compass - 180


def _number(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise BadResponse("invalid_response")  # a string is no number here
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise BadResponse("invalid_response") from None
    if not number.is_finite() or not 0 <= number < MAX_VALUE:
        raise BadResponse("invalid_response")
    return number


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise BadResponse("invalid_response")
    return value


def _zone(info: Mapping[str, object]) -> tzinfo:
    name = info.get("timezone")
    if isinstance(name, str) and name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    time = info.get("time")
    try:
        offset = datetime.fromisoformat(time).tzinfo if isinstance(time, str) else None
    except ValueError:
        offset = None
    if offset is None:
        raise BadResponse("invalid_response")
    return offset


def _moment_of(key: object, zone: tzinfo) -> datetime:
    """A key of the answer (local time without offset) as a time in UTC."""
    if not isinstance(key, str):
        raise BadResponse("invalid_response")
    try:
        local = datetime.strptime(key, _KEY_FORMAT)
    except ValueError:
        raise BadResponse("invalid_response") from None
    return local.replace(tzinfo=zone).astimezone(UTC)


def _hour_start(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def _spread(hours: dict[datetime, Decimal], begin: datetime, end: datetime, wh: Decimal) -> None:
    """Add the Wh of the period `(begin, end]` to the UTC hours it overlaps, by share of time
    (only a zone with a half-hour offset makes a period cross a full UTC hour)."""
    total = Decimal((end - begin).total_seconds())
    start = _hour_start(begin)
    while start < end:
        overlap = min(end, start + HOUR) - max(begin, start)
        share = wh * Decimal(overlap.total_seconds()) / total
        hours[start] = hours.get(start, Decimal(0)) + share
        start += HOUR


def _hours(periods: Mapping[str, object], zone: tzinfo) -> dict[datetime, Decimal]:
    """The Wh per UTC hour: a value covers the time from the timestamp before it up to its own;
    the first value, or one after a gap of more than an hour (the night), counts for the hour
    that ends with it."""
    timed = sorted((_moment_of(key, zone), _number(value)) for key, value in periods.items())
    hours: dict[datetime, Decimal] = {}
    previous: datetime | None = None
    for moment, wh in timed:
        if previous is None or moment - previous > HOUR or moment == previous:
            start = _hour_start(moment - _TINY)
            hours[start] = hours.get(start, Decimal(0)) + wh
        else:
            _spread(hours, previous, moment, wh)
        previous = moment
    return hours


def _days(values: Mapping[str, object]) -> dict[date, Decimal]:
    days: dict[date, Decimal] = {}
    for key, value in values.items():
        try:
            day = date.fromisoformat(key)
        except (TypeError, ValueError):
            raise BadResponse("invalid_response") from None
        days[day] = _number(value)
    return days


def _place(info: Mapping[str, object]) -> str:
    place = info.get("place")
    if not isinstance(place, str):
        return ""
    return "".join(c for c in place if c.isprintable())[:MAX_PLACE]


def parse_estimate(document: object) -> Estimate:
    """The hours and days of one plane; `BadResponse` with `invalid_response`, or
    `no_forecast_points` when the answer has no hour."""
    body = _mapping(document)
    result = _mapping(body.get("result"))
    info = _mapping(_mapping(body.get("message")).get("info"))
    zone = _zone(info)
    hours = _hours(_mapping(result.get("watt_hours_period")), zone)
    days = _days(_mapping(result.get("watt_hours_day")))
    if not hours:
        raise BadResponse("no_forecast_points")
    return Estimate(hours=hours, days=days, zone=zone, place=_place(info))


def combine(estimates: Sequence[Estimate]) -> Estimate:
    """The sum of the planes; an hour or a day one plane lacks counts as 0 for it."""
    if not estimates:
        raise ValueError("no estimate to combine")
    hours: dict[datetime, Decimal] = {}
    days: dict[date, Decimal] = {}
    for estimate in estimates:
        for start, value in estimate.hours.items():
            hours[start] = hours.get(start, Decimal(0)) + value
        for day, value in estimate.days.items():
            days[day] = days.get(day, Decimal(0)) + value
    first = estimates[0]
    return Estimate(hours=hours, days=days, zone=first.zone, place=first.place)


def series_points(estimate: Estimate) -> list[SeriesPoint]:
    """One point per hour, in order; the Wh of an hour are its mean power in W."""
    return [SeriesPoint(start, value) for start, value in sorted(estimate.hours.items())]


def hour_value(estimate: Estimate, now: datetime) -> Decimal | None:
    """The mean power of the hour running at `now`; 0 for an hour without sun of a day the
    forecast covers (the answer lists no dark hours), None outside the forecast."""
    start = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    value = estimate.hours.get(start)
    if value is None and _local_day(now, estimate.zone) in estimate.days:
        return Decimal(0)
    return value


def _local_day(moment: datetime, zone: tzinfo) -> date:
    return moment.astimezone(zone).date()


def day_energy(estimate: Estimate, now: datetime, offset_days: int) -> Decimal | None:
    """The Wh of the local day `offset_days` after the one of `now`, or None."""
    return estimate.days.get(_local_day(now, estimate.zone) + timedelta(days=offset_days))


def remaining_today(estimate: Estimate, now: datetime) -> Decimal:
    """The Wh still to come on the local day of `now`: the rest of the running hour in part."""
    today = _local_day(now, estimate.zone)
    total = Decimal(0)
    for start, value in estimate.hours.items():
        end = start + HOUR
        if end <= now or _local_day(start, estimate.zone) != today:
            continue
        part = min(end - now, HOUR) / HOUR
        total += value * Decimal(str(part))
    return total
