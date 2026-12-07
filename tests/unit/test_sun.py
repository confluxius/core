from datetime import UTC, date, datetime, timedelta

from confluxius.core.sun import NightRule, SunTimes, sun_times
from confluxius.core.suncalendar import SunCalendar
from confluxius.core.timezones import zone

BERLIN = (52.52, 13.405)
TROMSO = (69.65, 18.96)
SYDNEY = (-33.87, 151.21)

# Reference values (UTC). The NOAA Solar Calculator could not be reached from the development
# machine, so they come from an independent implementation: the NOAA solar position formulas
# (Meeus) evaluated at each instant, with the height of the sun of -0.833 degrees found by
# bisection (no day-noon approximation as in the code under test). Berlin and Hobart agree with
# published tables (timeanddate.com: Berlin 21 June 04:43/21:33 CEST, 21 December 08:15/15:54
# CET; Hobart sunrise 21 June about 07:42 AEST) to the minute.
REFERENCE = [
    ("berlin-summer", BERLIN, date(2026, 6, 21), "2026-06-21T02:43:05", "2026-06-21T19:33:18"),
    ("berlin-winter", BERLIN, date(2026, 12, 21), "2026-12-21T07:14:54", "2026-12-21T14:53:58"),
    (
        "quito-equinox",
        (-0.18, -78.47),
        date(2026, 3, 20),
        "2026-03-20T11:17:59",
        "2026-03-20T23:24:30",
    ),
    (
        "hobart-winter",
        (-42.88, 147.33),
        date(2026, 6, 21),
        "2026-06-20T21:41:57",
        "2026-06-21T06:42:53",
    ),
    (
        "suva-summer",
        (-18.14, 178.44),
        date(2026, 1, 15),
        "2026-01-14T17:42:22",
        "2026-01-15T06:48:26",
    ),
]


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def test_reference_values():
    for name, (lat, lon), day, sunrise, sunset in REFERENCE:
        result = sun_times(day, lat, lon)
        assert result.polar is None, name
        assert abs(result.sunrise - utc(sunrise)) <= timedelta(minutes=2), name
        assert abs(result.sunset - utc(sunset)) <= timedelta(minutes=2), name
        assert result.sunrise.utcoffset() == timedelta(0)


def test_polar_night_and_day():
    night = sun_times(date(2026, 12, 21), *TROMSO)
    assert (night.polar, night.sunrise, night.sunset) == ("night", None, None)
    day = sun_times(date(2026, 6, 21), *TROMSO)
    assert (day.polar, day.sunrise, day.sunset) == ("day", None, None)
    assert isinstance(day, SunTimes)


def test_elevation_makes_day_longer():
    low = sun_times(date(2026, 6, 21), *BERLIN, 0.0)
    high = sun_times(date(2026, 6, 21), *BERLIN, 1000.0)
    assert high.sunrise < low.sunrise
    assert high.sunset > low.sunset
    # 2.076 * sqrt(1000) / 60 = 1.09 degrees lower horizon: several minutes at this latitude
    assert timedelta(minutes=3) < low.sunrise - high.sunrise < timedelta(minutes=10)


def berlin_rule(after=0, before=0):
    return NightRule(
        SunCalendar(BERLIN[0], BERLIN[1], 0.0, "Europe/Berlin"),
        after_sunset_minutes=after,
        before_sunrise_minutes=before,
    )


def test_night_rule_offsets():
    today = sun_times(date(2026, 11, 20), *BERLIN)
    rule = berlin_rule(after=30)
    assert rule(today.sunset + timedelta(minutes=20)) is False
    assert rule(today.sunset + timedelta(minutes=31)) is True
    assert rule(today.sunrise + timedelta(minutes=10)) is False
    assert rule(today.sunrise - timedelta(minutes=10)) is True
    early = berlin_rule(before=-15)
    assert early(today.sunrise + timedelta(minutes=10)) is True
    assert early(today.sunrise + timedelta(minutes=20)) is False


def test_night_rule_dst_days():
    rule = berlin_rule()
    for day in (date(2026, 3, 29), date(2026, 10, 25)):
        start = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(hours=3)
        results = [rule(start + timedelta(minutes=15 * i)) for i in range(24 * 4 + 12)]
        assert True in results and False in results
    # 00:30 UTC on the days the clocks change is 01:30 or 02:30 local, night either way
    assert rule(datetime(2026, 3, 29, 0, 30, tzinfo=UTC)) is True
    assert rule(datetime(2026, 10, 25, 0, 30, tzinfo=UTC)) is True
    # the local date follows the zone: 23:30 CET on 28 March is evening, 10:00 UTC is day
    assert rule(datetime(2026, 3, 28, 22, 30, tzinfo=UTC)) is True
    assert rule(datetime(2026, 3, 29, 10, 0, tzinfo=UTC)) is False
    assert datetime(2026, 3, 29, 12, tzinfo=UTC).astimezone(zone("Europe/Berlin")).hour == 14


def test_night_rule_sunrise_on_previous_utc_day():
    rule = NightRule(
        SunCalendar(SYDNEY[0], SYDNEY[1], 0.0, "Australia/Sydney"),
        after_sunset_minutes=0,
        before_sunrise_minutes=0,
    )
    sunrise = sun_times(date(2026, 6, 21), *SYDNEY).sunrise
    assert sunrise.date() == date(2026, 6, 20)  # the local sunrise lies on the UTC day before
    assert rule(sunrise + timedelta(minutes=10)) is False
    assert rule(sunrise - timedelta(minutes=10)) is True


def test_night_rule_polar():
    rule = NightRule(
        SunCalendar(TROMSO[0], TROMSO[1], 0.0, "Europe/Oslo"),
        after_sunset_minutes=0,
        before_sunrise_minutes=0,
    )
    for hour in range(0, 24, 3):
        assert rule(datetime(2026, 12, 21, hour, tzinfo=UTC)) is True
        assert rule(datetime(2026, 6, 21, hour, tzinfo=UTC)) is False


def local_rule(zone_name, lat, lon):
    return NightRule(
        SunCalendar(lat, lon, 0.0, zone_name),
        after_sunset_minutes=0,
        before_sunrise_minutes=0,
    )


def test_night_rule_far_from_the_zone_meridian():
    # Apia (UTC+13), Kiritimati (UTC+14) and Tongatapu (UTC+13) lie far east of their zone's
    # meridian: the civil date of the clock is not the solar day at the longitude
    for name, lat, lon in (
        ("Pacific/Apia", -13.83, -171.76),
        ("Pacific/Kiritimati", 1.87, -157.43),
        ("Pacific/Tongatapu", -21.14, -175.2),
    ):
        rule = local_rule(name, lat, lon)
        tz = zone(name)
        assert rule(datetime(2026, 6, 21, 12, tzinfo=tz)) is False, name
        assert rule(datetime(2026, 6, 21, 0, tzinfo=tz)) is True, name
        assert rule(datetime(2026, 6, 21, 23, 30, tzinfo=tz)) is True, name


def test_sun_times_with_zone_take_the_civil_date():
    tz = zone("Pacific/Apia")
    result = sun_times(date(2026, 6, 21), -13.83, -171.76, tz=tz)
    sunrise = result.sunrise.astimezone(tz)
    assert sunrise.date() == date(2026, 6, 21) and 5 <= sunrise.hour <= 8


def test_sunset_delay_reaching_past_midnight():
    # Berlin sunset on 20 November is about 16:00 local; with a delay of 10 h the device is dark
    # only from about 02:00 the next morning, not from midnight on
    rule = berlin_rule(after=600)
    tz = zone("Europe/Berlin")
    assert rule(datetime(2026, 11, 20, 23, 0, tzinfo=tz)) is False
    assert rule(datetime(2026, 11, 21, 0, 30, tzinfo=tz)) is False
    assert rule(datetime(2026, 11, 21, 3, 0, tzinfo=tz)) is True
    assert rule(datetime(2026, 11, 21, 6, 0, tzinfo=tz)) is True


def test_a_night_rule_follows_the_calendar_it_is_given():
    place = []
    rule = NightRule(
        lambda: place[0] if place else None, after_sunset_minutes=0, before_sunrise_minutes=0
    )
    midnight = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)
    assert rule(midnight) is False  # without a place nothing is expected to be silent
    place.append(SunCalendar(BERLIN[0], BERLIN[1], 0.0, "Europe/Berlin"))
    assert rule(midnight) is True
