from datetime import UTC, date, datetime, timedelta

import pytest

from confluxius.core import suncalendar
from confluxius.core.sun import NightRule
from confluxius.core.suncalendar import SunCalendar

PLACE = (50.0, 8.0)


def calendar(lat=PLACE[0], lon=PLACE[1], zone_name="Europe/Berlin"):
    return SunCalendar(lat, lon, 0.0, zone_name)


def test_times_are_computed_once_per_day(monkeypatch):
    calls = []
    real = suncalendar.sun_times

    def counting(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(suncalendar, "sun_times", counting)
    cal = calendar()
    first = cal.times(date(2026, 11, 20))
    assert cal.times(date(2026, 11, 20)) is first
    assert calls == [date(2026, 11, 20)]


def test_cache_holds_at_most_eight_days(monkeypatch):
    calls = []
    real = suncalendar.sun_times
    monkeypatch.setattr(
        suncalendar, "sun_times", lambda *a, **k: calls.append(a[0]) or real(*a, **k)
    )
    cal = calendar()
    days = [date(2026, 11, 1) + timedelta(days=i) for i in range(9)]
    for day in days:
        cal.times(day)
    cal.times(days[-1])
    assert len(calls) == 9
    cal.times(days[0])
    assert len(calls) == 10


def test_day_span_shortens_and_extends():
    cal = calendar()
    day = date(2026, 6, 20)
    times = cal.times(day)
    assert cal.day_span(day, 30, 0)[0] == times.sunrise + timedelta(minutes=30)
    assert cal.day_span(day, 0, -30)[1] == times.sunset + timedelta(minutes=30)
    assert cal.day_span(day, 0, 0) == (times.sunrise, times.sunset)


def test_day_span_polar():
    cal = calendar(78.0, 15.0, "Europe/Oslo")
    assert cal.day_span(date(2026, 6, 21), 0, 0) == "day"
    assert cal.day_span(date(2026, 12, 21), 0, 0) == "night"


@pytest.mark.parametrize(("after", "before"), [(0, 0), (-30, 45), (45, -30)])
def test_night_rule_matches_the_day_span(after, before):
    cal = calendar()
    rule = NightRule(cal, after_sunset_minutes=after, before_sunrise_minutes=before)
    start = datetime(2026, 11, 19, 23, 0, tzinfo=UTC)
    for step in range(48):
        at = start + timedelta(hours=step, minutes=7)
        local_day = at.astimezone(cal.zone).date()
        in_day = False
        for day in (local_day - timedelta(days=1), local_day):
            span = cal.day_span(day, -before, -after)
            if isinstance(span, tuple) and span[0] <= at < span[1]:
                in_day = True
        assert rule(at) is (not in_day), at
