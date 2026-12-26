from datetime import UTC, date, datetime, time, timedelta

from confluxius.core.schedule import (
    At,
    Every,
    Schedule,
    SunUp,
    condition_holds,
    next_due,
    parse_schedules,
    with_night,
)
from confluxius.core.suncalendar import SunCalendar
from confluxius.core.timezones import zone

CAL = SunCalendar(50.0, 8.0, 0.0, "Europe/Berlin")
Z = CAL.zone


def local(y, m, d, hh, mm, fold=0, tz=Z):
    return datetime(y, m, d, hh, mm, tzinfo=tz, fold=fold).astimezone(UTC)


T0 = local(2026, 11, 20, 12, 0)


def sets(*raw):
    found, issues = parse_schedules(list(raw), ())
    assert issues == []
    return found


def test_plain_every_keeps_the_grid_and_counts_missed():
    s = sets({"every": 10})
    first = next_due(s, now=T0, last=None, calendar=CAL, zone=Z)
    assert (first.at, first.edge, first.missed) == (T0, True, 0)
    later = next_due(s, now=T0 + timedelta(seconds=35), last=T0, calendar=CAL, zone=Z)
    assert (later.at, later.edge, later.missed) == (T0 + timedelta(seconds=40), False, 3)
    exact = next_due(s, now=T0 + timedelta(seconds=10), last=T0, calendar=CAL, zone=Z)
    assert (exact.at, exact.missed) == (T0 + timedelta(seconds=10), 0)


def test_every_with_sun_up_starts_at_sunrise():
    s = sets({"every": "1h", "when": [{"sun": "up"}]})
    due = next_due(s, now=local(2026, 11, 20, 3, 0), last=None, calendar=CAL, zone=Z)
    assert due.at == CAL.times(date(2026, 11, 20)).sunrise
    assert due.edge


def test_every_inside_its_window_runs_at_once_after_start():
    s = sets({"every": "1h", "when": [{"window": {"from": "08:00", "to": "18:00"}}]})
    due = next_due(s, now=T0, last=None, calendar=CAL, zone=Z)
    assert (due.at, due.edge) == (T0, True)


def test_every_ends_with_its_window_and_resumes_next_day():
    s = sets({"every": "1h", "when": [{"window": {"from": "08:00", "to": "10:30"}}]})
    last = local(2026, 11, 20, 10, 0)
    due = next_due(s, now=last + timedelta(seconds=1), last=last, calendar=CAL, zone=Z)
    assert due.at == local(2026, 11, 21, 8, 0)
    assert due.edge


def test_missed_counts_only_up_to_the_end_of_the_span():
    s = sets({"every": 10, "when": [{"window": {"from": "08:00", "to": "10:00"}}]})
    last = local(2026, 11, 20, 9, 59) + timedelta(seconds=50)
    due = next_due(s, now=last + timedelta(seconds=40), last=last, calendar=CAL, zone=Z)
    assert due.at == local(2026, 11, 21, 8, 0)
    assert due.missed == 0  # the next grid point (10:00:00) is already outside the window


def test_window_over_midnight_start_in_end_out():
    s = sets(
        {
            "at": ["21:59", "22:00", "05:59", "06:00"],
            "when": [{"window": {"from": "22:00", "to": "06:00"}}],
        }
    )
    first = next_due(s, now=local(2026, 11, 20, 21, 0), last=None, calendar=CAL, zone=Z)
    assert first.at == local(2026, 11, 20, 22, 0)
    second = next_due(s, now=first.at, last=first.at, calendar=CAL, zone=Z)
    assert second.at == local(2026, 11, 21, 5, 59)
    third = next_due(s, now=second.at, last=second.at, calendar=CAL, zone=Z)
    assert third.at == local(2026, 11, 21, 22, 0)


def test_at_in_doubled_hour_runs_once():
    s = sets({"at": "02:30"})
    first = next_due(s, now=local(2026, 10, 25, 0, 0), last=None, calendar=CAL, zone=Z)
    assert first.at == local(2026, 10, 25, 2, 30, fold=0)
    again = next_due(s, now=first.at, last=first.at, calendar=CAL, zone=Z)
    assert again.at == local(2026, 10, 26, 2, 30)


def test_at_in_skipped_hour_runs_right_after_the_jump():
    s = sets({"at": "02:30"})
    due = next_due(s, now=local(2026, 3, 29, 0, 0), last=None, calendar=CAL, zone=Z)
    assert due.at == datetime(2026, 3, 29, 1, 0, tzinfo=UTC)


def test_at_follows_the_users_zone_not_berlin():
    ny = zone("America/New_York")
    s = sets({"at": "02:30"})
    due = next_due(s, now=datetime(2026, 3, 8, 5, 0, tzinfo=UTC), last=None, calendar=None, zone=ny)
    assert due.at == datetime(2026, 3, 8, 7, 0, tzinfo=UTC)  # 02:00 -> 03:00 EDT
    fall = next_due(
        s, now=datetime(2026, 11, 1, 5, 0, tzinfo=UTC), last=None, calendar=None, zone=ny
    )
    # 01:00-02:00 is doubled in New York; 02:30 exists once, in EST (UTC-5)
    assert fall.at == datetime(2026, 11, 1, 7, 30, tzinfo=UTC)


def test_window_in_the_users_zone():
    ny = zone("America/New_York")
    s = sets({"every": 60, "when": [{"window": {"from": "08:00", "to": "09:00"}}]})
    due = next_due(
        s, now=datetime(2026, 11, 20, 12, 0, tzinfo=UTC), last=None, calendar=None, zone=ny
    )
    assert due.at == datetime(2026, 11, 20, 13, 0, tzinfo=UTC)


def test_sun_event_with_offset():
    s = sets({"sun": "sunset", "offset_minutes": -15})
    due = next_due(s, now=T0, last=None, calendar=CAL, zone=Z)
    assert due.at == CAL.times(date(2026, 11, 20)).sunset - timedelta(minutes=15)
    again = next_due(s, now=due.at, last=due.at, calendar=CAL, zone=Z)
    assert again.at == CAL.times(date(2026, 11, 21)).sunset - timedelta(minutes=15)


def test_sun_event_polar_day_uses_fallback_or_skips():
    polar = SunCalendar(78.0, 15.0, 0.0, "Europe/Oslo")
    start = datetime(2026, 6, 20, 0, 0, tzinfo=UTC)
    with_fb = sets({"sun": "sunset", "fallback_at": "21:00"})
    due = next_due(with_fb, now=start, last=None, calendar=polar, zone=polar.zone)
    assert due.at.astimezone(polar.zone).time() == time(21, 0)
    assert due.at.astimezone(polar.zone).date() == date(2026, 6, 20)
    without = sets({"sun": "sunset"})
    due = next_due(without, now=start, last=None, calendar=polar, zone=polar.zone)
    assert due is not None
    assert due.at.month >= 8  # the first sunset after the polar day


def test_sun_up_polar_night_never():
    polar = SunCalendar(78.0, 15.0, 0.0, "Europe/Oslo")
    s = sets({"every": 60, "when": [{"sun": "up"}]})
    due = next_due(
        s, now=datetime(2026, 12, 21, tzinfo=UTC), last=None, calendar=polar, zone=polar.zone
    )
    assert due.at.month == 2  # only after the polar night


def test_sun_down_is_the_night():
    s = sets({"every": 60, "when": [{"sun": "down"}]})
    due = next_due(s, now=T0, last=None, calendar=CAL, zone=Z)
    assert due.at == CAL.times(date(2026, 11, 20)).sunset


def test_several_schedules_are_or():
    s = sets({"every": "1h"}, {"at": "14:05"})
    due = next_due(
        s,
        now=local(2026, 11, 20, 14, 0),
        last=local(2026, 11, 20, 13, 30),
        calendar=CAL,
        zone=Z,
    )
    assert due.at == local(2026, 11, 20, 14, 5)
    assert due.schedule.trigger == At((time(14, 5),))


def test_catch_up_runs_once_after_start():
    s = sets({"at": "14:05", "catch_up": True})
    late = next_due(s, now=local(2026, 11, 20, 15, 0), last=None, calendar=CAL, zone=Z)
    assert (late.at, late.edge) == (local(2026, 11, 20, 15, 0), True)
    early = next_due(s, now=local(2026, 11, 20, 13, 0), last=None, calendar=CAL, zone=Z)
    assert early.at == local(2026, 11, 20, 14, 5)
    plain = next_due(
        sets({"at": "14:05"}), now=local(2026, 11, 20, 15, 0), last=None, calendar=CAL, zone=Z
    )
    assert plain.at == local(2026, 11, 21, 14, 5)


def test_untrusted_time_waits_for_at_and_ignores_time_conditions():
    untrusted = {"calendar": CAL, "zone": Z, "time_trusted": False}
    assert next_due(sets({"at": "14:05"}), now=T0, last=None, **untrusted) is None
    assert next_due(sets({"sun": "sunrise"}), now=T0, last=None, **untrusted) is None
    night = local(2026, 11, 20, 3, 0)
    due = next_due(sets({"every": 60, "when": [{"sun": "up"}]}), now=night, last=None, **untrusted)
    assert due.at == night


def test_nothing_due_within_the_horizon_is_none():
    polar = SunCalendar(89.9, 0.0, 0.0, "UTC")
    s = sets({"every": 60, "when": [{"sun": "up"}, {"sun": "down"}]})
    assert next_due(s, now=T0, last=None, calendar=polar, zone=polar.zone) is None


def test_with_night_never_faster_than_day():
    night, day = SunUp(False, 30, 30), SunUp(True, 30, 30)
    out = with_night(
        sets({"every": 10}, {"every": "1h"}, {"at": "14:05"}), night=night, day=day, interval=300
    )
    assert out == frozenset(
        {
            Schedule(Every(10.0), (day,)),
            Schedule(Every(300.0), (night,)),
            Schedule(Every(3600.0), (day,)),
            Schedule(Every(3600.0), (night,)),
            Schedule(At((time(14, 5),))),
        }
    )
    assert with_night(sets({"every": 10}), night=night, day=day, interval=0) == frozenset(
        {Schedule(Every(10.0), (day,))}
    )


def test_last_interval_keeps_every_on_the_monotonic_pace():
    s = sets({"every": 10}, {"at": "12:00"})
    ran = local(2026, 11, 20, 12, 0)
    back = ran - timedelta(hours=1)  # the wall clock went back by an hour right after the run
    due = next_due(s, now=back, last=ran, last_interval=back, calendar=CAL, zone=Z)
    assert due.at == back + timedelta(seconds=10)
    assert due.schedule.trigger == Every(10.0)
    only_at = next_due(
        sets({"at": "12:00"}), now=back, last=ran, last_interval=back, calendar=CAL, zone=Z
    )
    assert only_at.at == local(2026, 11, 21, 12, 0)


class CountingCalendar(SunCalendar):
    asked = 0

    def day_span(self, *args):
        self.asked += 1
        return super().day_span(*args)


NIGHT = {"night": SunUp(False), "day": SunUp(True)}


def test_a_schedule_that_never_comes_costs_no_long_search_beside_one_that_does():
    """Night mode adds a night form to "every, while the sun is up": the two exclude each other."""
    calendar = CountingCalendar(50.0, 8.0, 0.0, "Europe/Berlin")
    s = with_night(sets({"every": 30, "when": [{"sun": "up"}]}), interval=600, **NIGHT)
    due = next_due(s, now=T0, last=T0 - timedelta(seconds=30), calendar=calendar, zone=Z)
    assert (due.at, due.edge) == (T0, False)
    assert calendar.asked < 100  # a search of 400 days asks 1600 times


def test_an_earlier_time_beyond_the_near_days_wins():
    """Only far due times: the short search must not decide between them."""
    polar = SunCalendar(78.2, 15.6, 0.0, "Europe/Oslo")  # the sun is back in mid February
    day = sets({"every": 60, "when": [{"sun": "up"}]})
    event = sets({"sun": "sunrise", "offset_minutes": -60})
    start = local(2026, 12, 1, 12, 0)
    alone = [
        next_due(s, now=start, last=None, calendar=polar, zone=polar.zone) for s in (day, event)
    ]
    both = next_due(day | event, now=start, last=None, calendar=polar, zone=polar.zone)
    assert both == min(alone, key=lambda due: due.at)
    assert both.at > start + timedelta(days=60)


def test_a_run_long_ago_in_the_same_polar_day_still_counts():
    polar = SunCalendar(78.2, 15.6, 0.0, "Europe/Oslo")
    s = sets({"every": "1h", "when": [{"sun": "up"}]})
    last = datetime(2026, 6, 20, 12, 0, tzinfo=UTC)
    now = last + timedelta(days=10, minutes=30)
    due = next_due(s, now=now, last=last, calendar=polar, zone=polar.zone)
    assert (due.at, due.edge, due.missed) == (now + timedelta(minutes=30), False, 240)


def test_the_last_sunny_day_before_the_polar_night_waits_for_its_end():
    """The interval ran until the last sunset; the next span is months away."""
    polar = SunCalendar(78.2, 15.6, 0.0, "Europe/Oslo")
    day = date(2026, 10, 15)
    while polar.times(day + timedelta(days=1)).polar is None:
        day += timedelta(days=1)
    sunset = polar.times(day).sunset
    last = sunset - timedelta(seconds=30)
    s = sets({"every": 60, "when": [{"sun": "up"}]})
    now = sunset + timedelta(minutes=5)
    due = next_due(s, now=now, last=last, calendar=polar, zone=polar.zone)
    assert due.edge
    back = due.at.astimezone(polar.zone).date()
    assert back.month == 2
    assert due.at == polar.times(back).sunrise
    assert polar.times(back - timedelta(days=1)).polar is not None


class Sunny:
    """A calendar whose sun is up in the given spans only, each named by its first day."""

    def __init__(self, *spans):
        self.spans = {start.astimezone(Z).date(): (start, end) for start, end in spans}

    def day_span(self, day, after_sunrise_minutes, before_sunset_minutes):
        return self.spans.get(day, "night")


def test_a_span_that_ends_where_a_search_step_ends_is_not_extended():
    end = T0 + timedelta(days=4)  # the search goes on in steps of four days from the last run
    again = end + timedelta(days=2)
    sun = Sunny((T0 - timedelta(hours=1), end), (again, again + timedelta(hours=1)))
    s = sets({"every": "24h", "when": [{"sun": "up"}]})
    due = next_due(s, now=end + timedelta(minutes=1), last=T0, calendar=sun, zone=Z)
    assert (due.at, due.edge, due.missed) == (again, True, 3)


def test_without_a_place_only_what_needs_the_sun_waits():
    def due(*raw):
        return next_due(sets(*raw), now=T0, last=None, calendar=None, zone=Z)

    assert due({"sun": "sunset"}) is None
    assert due({"every": 60, "when": [{"sun": "up"}]}) is None
    assert due({"every": 60, "when": [{"sun": "down"}]}) is None
    assert due({"sun": "sunset"}, {"at": "14:05"}).at == local(2026, 11, 20, 14, 5)
    assert not condition_holds(SunUp(True, 0, 0), T0, None, Z)
