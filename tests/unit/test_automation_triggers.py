"""Tracking of value triggers and the next time of time and sun triggers (Automationen 2a)."""

from datetime import UTC, date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from confluxius.core.automation_rules import SunTrigger, TimeTrigger, ValueTrigger
from confluxius.core.automation_triggers import ValueTracker, next_occurrence
from confluxius.core.sun import SunTimes

BERLIN = ZoneInfo("Europe/Berlin")
D = Decimal


def below(limit, minutes=0):
    return ValueTracker(ValueTrigger("soc", None, D(limit), None, minutes))


def test_first_value_is_only_a_baseline():
    tracker = below(20)
    assert tracker.update(0, D(10)) is False  # already satisfied: no firing
    assert tracker.update(1, D(5)) is False


def test_transition_fires_once():
    tracker = below(20)
    tracker.update(0, D(30))
    assert tracker.update(1, D(10)) is True
    assert tracker.update(2, D(9)) is False
    assert tracker.update(3, D(30)) is False
    assert tracker.update(4, D(10)) is True


def test_unknown_then_satisfied_does_not_fire():
    tracker = below(20)
    tracker.update(0, D(30))
    assert tracker.update(1, None) is False
    assert tracker.update(2, D(10)) is False
    assert tracker.update(3, D(30)) is False
    assert tracker.update(4, D(10)) is True


def test_a_start_with_an_unknown_value_has_an_unknown_baseline():
    tracker = below(20)
    assert tracker.update(0, None) is False
    assert tracker.update(1, D(10)) is False


def test_for_minutes_waits_and_fires_once():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    assert tracker.update(10, D(10)) is False
    assert tracker.deadline() == 10 + 300
    assert tracker.due(309) is False
    assert tracker.due(310) is True
    assert tracker.due(311) is False
    assert tracker.deadline() is None


def test_for_minutes_is_dropped_when_the_value_leaves():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    tracker.update(10, D(10))
    tracker.update(100, D(25))
    assert tracker.deadline() is None
    assert tracker.due(400) is False


def test_for_minutes_is_dropped_by_unknown():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    tracker.update(10, D(10))
    tracker.update(100, None)
    assert tracker.due(400) is False


def test_for_minutes_starts_again_after_a_gap():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    tracker.update(10, D(10))
    tracker.update(100, None)
    assert tracker.update(200, D(10)) is False
    assert tracker.deadline() == 200 + 300  # the whole time again, not the rest of it
    tracker.update(250, D(9))
    assert tracker.due(499) is False
    assert tracker.due(500) is True


def test_for_minutes_starts_when_the_limit_was_passed_during_a_gap():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    tracker.update(10, None)
    tracker.update(100, D(10))
    assert tracker.due(400) is True


def test_a_gap_does_not_repeat_a_firing():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    tracker.update(10, D(10))
    assert tracker.due(310) is True
    tracker.update(400, None)
    tracker.update(500, D(10))
    assert tracker.deadline() is None
    tracker.update(600, D(30))  # back to normal: the next time counts again
    tracker.update(700, D(10))
    assert tracker.due(1000) is True


def test_satisfied_since_the_start_does_not_fire_after_a_gap():
    tracker = below(20, 5)
    tracker.update(0, D(10))
    tracker.update(10, None)
    tracker.update(20, D(10))
    assert tracker.deadline() is None


def test_a_further_value_inside_the_range_keeps_the_deadline():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    tracker.update(10, D(10))
    tracker.update(100, D(9))
    assert tracker.deadline() == 310


def test_reset_forgets_everything():
    tracker = below(20, 5)
    tracker.update(0, D(30))
    tracker.update(10, D(10))
    tracker.reset()
    assert tracker.deadline() is None
    assert tracker.update(20, D(10)) is False  # a new baseline


def test_equals_with_text():
    tracker = ValueTracker(ValueTrigger("modus", None, None, "auto", 0))
    tracker.update(0, "hand")
    assert tracker.update(1, "auto") is True
    assert tracker.update(2, "auto") is False


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_time_next_occurrence_with_days():
    trigger = TimeTrigger(time(7, 0), frozenset({0}))  # Mondays
    after = datetime(2026, 11, 29, 12, 0, tzinfo=BERLIN)  # a Sunday
    assert next_occurrence(trigger, after, BERLIN, None) == utc(2026, 11, 30, 6, 0)


def test_time_is_after_not_at():
    trigger = TimeTrigger(time(7, 0), frozenset())
    at = datetime(2026, 11, 29, 7, 0, tzinfo=BERLIN)
    assert next_occurrence(trigger, at, BERLIN, None) == utc(2026, 11, 30, 6, 0)


def test_time_on_spring_forward_day_is_skipped():
    trigger = TimeTrigger(time(2, 30), frozenset())
    after = datetime(2026, 3, 28, 12, 0, tzinfo=BERLIN)
    # 29 March 2026 has no 02:30 in Berlin: the next one is on the 30th (00:30 UTC)
    assert next_occurrence(trigger, after, BERLIN, None) == utc(2026, 3, 30, 0, 30)


def test_time_on_fall_back_day_fires_once():
    trigger = TimeTrigger(time(2, 30), frozenset())
    after = datetime(2026, 10, 25, 0, 0, tzinfo=BERLIN)
    first = next_occurrence(trigger, after, BERLIN, None)
    assert first == utc(2026, 10, 25, 0, 30)  # the earlier 02:30 (CEST)
    assert next_occurrence(trigger, first.astimezone(BERLIN), BERLIN, None) == utc(
        2026, 10, 26, 1, 30
    )


class Calendar:
    def __init__(self, days):
        self.days = days  # date -> SunTimes

    def times(self, day):
        return self.days.get(day, SunTimes(None, None, "night"))


def sun(day, rise_hour, set_hour):
    return SunTimes(
        utc(day.year, day.month, day.day, rise_hour),
        utc(day.year, day.month, day.day, set_hour),
        None,
    )


def test_sun_with_offset():
    day = date(2026, 11, 29)
    calendar = Calendar({day: sun(day, 7, 15), date(2026, 11, 30): sun(date(2026, 11, 30), 7, 15)})
    after = utc(2026, 11, 29, 12, 0)
    assert next_occurrence(SunTrigger("sunset", 15), after, BERLIN, calendar) == utc(
        2026, 11, 29, 15, 15
    )
    assert next_occurrence(SunTrigger("sunset", -30), after, BERLIN, calendar) == utc(
        2026, 11, 29, 14, 30
    )
    # sunrise today is past: the next day
    assert next_occurrence(SunTrigger("sunrise", 0), after, BERLIN, calendar) == utc(
        2026, 11, 30, 7, 0
    )


def test_sun_polar_day_has_none_today_but_a_later_day():
    later = date(2026, 12, 2)
    calendar = Calendar({date(2026, 11, d): SunTimes(None, None, "day") for d in (29, 30)})
    calendar.days[date(2026, 12, 1)] = SunTimes(None, None, "day")
    calendar.days[later] = sun(later, 9, 14)
    result = next_occurrence(SunTrigger("sunset", 0), utc(2026, 11, 29, 12), BERLIN, calendar)
    assert result == utc(2026, 12, 2, 14, 0)


def test_sun_with_no_event_for_eight_days_is_none():
    calendar = Calendar({})
    assert next_occurrence(SunTrigger("sunset", 0), utc(2026, 11, 29, 12), BERLIN, calendar) is None


def test_sun_without_a_calendar_is_none():
    assert next_occurrence(SunTrigger("sunset", 0), utc(2026, 11, 29, 12), BERLIN, None) is None
