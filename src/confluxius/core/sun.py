"""Sunrise and sunset by the NOAA method, and the "dark" rule of devices that are switched
off at night.

The sun counts as risen when its centre is 0.833 degrees below the geometric horizon (apparent
radius of the sun plus mean refraction). For a site above sea level the horizon dips by
2.076 * sqrt(height in metres) / 60 degrees, which lowers the limit further.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from math import acos, asin, cos, degrees, radians, sin, sqrt, tan
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from confluxius.core.suncalendar import SunCalendar

SUN_HEIGHT = -0.833  # degrees
_UNIX_EPOCH_JD = 2440587.5


@dataclass(frozen=True, slots=True)
class SunTimes:
    """Sunrise and sunset of one calendar day at a place, UTC. Both are None in polar day or
    night."""

    sunrise: datetime | None
    sunset: datetime | None
    polar: Literal["day", "night"] | None


def _julian_century(moment: datetime) -> float:
    return (moment.timestamp() / 86400.0 + _UNIX_EPOCH_JD - 2451545.0) / 36525.0


def _declination_and_equation_of_time(moment: datetime) -> tuple[float, float]:
    """Declination of the sun in degrees and the equation of time in minutes (NOAA)."""
    century = _julian_century(moment)
    mean_longitude = (280.46646 + century * (36000.76983 + century * 0.0003032)) % 360
    mean_anomaly = 357.52911 + century * (35999.05029 - 0.0001537 * century)
    eccentricity = 0.016708634 - century * (0.000042037 + 0.0000001267 * century)
    anomaly = radians(mean_anomaly)
    center = (
        sin(anomaly) * (1.914602 - century * (0.004817 + 0.000014 * century))
        + sin(2 * anomaly) * (0.019993 - 0.000101 * century)
        + sin(3 * anomaly) * 0.000289
    )
    node = radians(125.04 - 1934.136 * century)
    apparent_longitude = mean_longitude + center - 0.00569 - 0.00478 * sin(node)
    obliquity = (
        23.0
        + (26.0 + (21.448 - century * (46.815 + century * (0.00059 - century * 0.001813))) / 60)
        / 60
        + 0.00256 * cos(node)
    )
    declination = degrees(asin(sin(radians(obliquity)) * sin(radians(apparent_longitude))))
    y = tan(radians(obliquity) / 2) ** 2
    mean = radians(mean_longitude)
    equation = 4 * degrees(
        y * sin(2 * mean)
        - 2 * eccentricity * sin(anomaly)
        + 4 * eccentricity * y * sin(anomaly) * cos(2 * mean)
        - 0.5 * y * y * sin(4 * mean)
        - 1.25 * eccentricity * eccentricity * sin(2 * anomaly)
    )
    return declination, equation


def _solar_noon(day: date, longitude: float, guess: datetime | None = None) -> datetime:
    """Solar noon of the local solar day `day` (the day by the longitude, not by a zone)."""
    base = datetime(day.year, day.month, day.day, 12, tzinfo=UTC) - timedelta(minutes=4 * longitude)
    _, equation = _declination_and_equation_of_time(guess or base)
    return base - timedelta(minutes=equation)


def _hour_angle(latitude: float, declination: float, limit: float) -> float | None:
    """Hour angle of the sun at `limit` degrees in degrees; None if it never gets there."""
    lat, dec = radians(latitude), radians(declination)
    cosine = (sin(radians(limit)) - sin(lat) * sin(dec)) / (cos(lat) * cos(dec))
    if cosine > 1.0:
        return None  # the sun stays below the limit
    if cosine < -1.0:
        return 180.0  # the sun stays above it
    return degrees(acos(cosine))


def sun_times(
    day: date,
    latitude: float,
    longitude: float,
    elevation: float = 0.0,
    *,
    tz: tzinfo | None = None,
) -> SunTimes:
    """Sunrise and sunset of the calendar day `day` at the place (UTC, aware); the result can
    lie on another UTC date. With `tz`, `day` is the civil date in that zone (the one the
    people there read from the clock); without it, the day by the sun at the longitude."""
    if tz is not None:
        civil_noon = datetime.combine(day, time(12), tz).astimezone(UTC)
        day = (civil_noon + timedelta(hours=longitude / 15)).date()
    limit = SUN_HEIGHT - (2.076 * sqrt(elevation) / 60 if elevation > 0 else 0.0)
    noon = _solar_noon(day, longitude)
    noon = _solar_noon(day, longitude, noon)
    declination, _ = _declination_and_equation_of_time(noon)
    angle = _hour_angle(latitude, declination, limit)
    if angle is None:
        return SunTimes(None, None, "night")
    if angle >= 180.0:  # acos gives at most 180: the sun stays above the limit
        return SunTimes(None, None, "day")
    rising = noon - timedelta(minutes=4 * angle)
    setting = noon + timedelta(minutes=4 * angle)
    # the declination moves during the day: ask again at the first estimate of each event
    for _ in range(2):
        rise_angle = _hour_angle(latitude, _declination_and_equation_of_time(rising)[0], limit)
        set_angle = _hour_angle(latitude, _declination_and_equation_of_time(setting)[0], limit)
        if rise_angle is None or set_angle is None or 180.0 in (rise_angle, set_angle):
            break
        rising = noon - timedelta(minutes=4 * rise_angle)
        setting = noon + timedelta(minutes=4 * set_angle)
    return SunTimes(rising, setting, None)


class NightRule:
    """True while it is dark at the place: from `after_sunset_minutes` after sunset until
    `before_sunrise_minutes` before sunrise. Polar night is always dark, polar day never.
    The sun times come from the shared calendar of the installation, or from the one the
    given function returns when asked: so the rule follows a place that changes. Without a
    calendar it is False."""

    def __init__(
        self,
        calendar: SunCalendar | Callable[[], SunCalendar | None],
        *,
        after_sunset_minutes: float,
        before_sunrise_minutes: float,
    ) -> None:
        self._calendar = calendar if callable(calendar) else lambda: calendar
        # the day lasts from sunrise - before until sunset + after
        self._after_sunrise = -before_sunrise_minutes
        self._before_sunset = -after_sunset_minutes

    def __call__(self, now: datetime) -> bool:
        calendar = self._calendar()
        if calendar is None:
            return False
        today = now.astimezone(calendar.zone).date()
        for day in (today, today - timedelta(days=1), today + timedelta(days=1)):
            span = calendar.day_span(day, self._after_sunrise, self._before_sunset)
            if span == "day" and day == today:
                return False
            if isinstance(span, tuple) and span[0] <= now < span[1]:
                return False
        return True
