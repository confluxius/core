"""The sun times of the installation's place, computed once per local day and shared by the
night rule and the schedules."""

from __future__ import annotations

from datetime import date, datetime, timedelta, tzinfo
from typing import Literal

from confluxius.core.sun import SunTimes, sun_times
from confluxius.core.timezones import zone

_KEEP_DAYS = 8


class SunCalendar:
    """Sunrise and sunset per local date at one place. Raises KeyError for an unknown zone."""

    def __init__(self, latitude: float, longitude: float, elevation: float, timezone: str) -> None:
        self._latitude = latitude
        self._longitude = longitude
        self._elevation = elevation
        self._zone = zone(timezone)
        self._cache: dict[date, SunTimes] = {}

    @property
    def zone(self) -> tzinfo:
        return self._zone

    def times(self, day: date) -> SunTimes:
        """The sun times of the local date `day` (UTC)."""
        times = self._cache.get(day)
        if times is None:
            if len(self._cache) >= _KEEP_DAYS:
                del self._cache[next(iter(self._cache))]  # the oldest entry
            times = self._cache[day] = sun_times(
                day, self._latitude, self._longitude, self._elevation, tz=self._zone
            )
        return times

    def day_span(
        self, day: date, after_sunrise_minutes: float, before_sunset_minutes: float
    ) -> tuple[datetime, datetime] | Literal["day", "night"]:
        """Start and end of the day of the local date `day` in UTC, shortened by the minutes
        after sunrise and before sunset (negative values lengthen it); in polar day or night
        the text. A day shortened to nothing is "night"."""
        times = self.times(day)
        if times.polar is not None:
            return times.polar
        assert times.sunrise is not None and times.sunset is not None
        start = times.sunrise + timedelta(minutes=after_sunrise_minutes)
        end = times.sunset - timedelta(minutes=before_sunset_minutes)
        return (start, end) if start < end else "night"
