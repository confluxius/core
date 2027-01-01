"""When a deviation is worth a message, and when it is over."""

from decimal import Decimal

from confluxius.integrations.battery_group.stages import Level, Limits, Stages

LIMITS = Limits(Decimal(5), Decimal(10), Decimal(3), 1800.0)
MINUTE = 60


def stages(level=Level.OK):
    return Stages(LIMITS, level)


def feed(watch, start, minutes, value):
    """One step a minute, the last one at the end; the levels that came."""
    value = None if value is None else Decimal(value)
    return [watch.step(start + m * MINUTE, value) for m in range(minutes + 1)]


def test_warning_after_thirty_minutes():
    watch = stages()
    watch.step(0, Decimal(13))
    assert watch.step(1799, Decimal(13)) is Level.OK
    assert watch.step(1800, Decimal(13)) is Level.WARNING


def test_never_a_hint_on_the_way_to_a_warning():
    assert set(feed(stages(), 0, 40, 13)) == {Level.OK, Level.WARNING}


def test_hint_then_warning():
    watch = stages()
    assert feed(watch, 0, 30, 6)[-1] is Level.HINT
    levels = feed(watch, 1860, 30, 11)
    assert levels[-2:] == [Level.HINT, Level.WARNING]


def test_both_limits_count_on_their_own():
    watch = stages()
    feed(watch, 0, 19, 6)
    levels = feed(watch, 1200, 30, 11)  # from minute 20
    assert levels[9:11] == [Level.OK, Level.HINT]
    assert levels[29:] == [Level.HINT, Level.WARNING]


def test_a_gap_starts_the_wait_again():
    watch = stages()
    feed(watch, 0, 20, 13)
    watch.step(1260, None)
    levels = feed(watch, 1320, 30, 13)
    assert levels[-2:] == [Level.OK, Level.WARNING]


def test_a_gap_keeps_the_level():
    assert feed(stages(Level.WARNING), 0, 60, None)[-1] is Level.WARNING


def test_between_clear_and_hint_nothing_changes():
    assert feed(stages(), 0, 60, 4)[-1] is Level.OK
    assert feed(stages(Level.WARNING), 0, 60, 4)[-1] is Level.WARNING
    assert feed(stages(Level.WARNING), 0, 60, 6)[-1] is Level.WARNING


def test_clear_at_once_below_three():
    watch = stages(Level.WARNING)
    assert watch.step(0, Decimal(3)) is Level.WARNING
    assert watch.step(1, Decimal("2.99")) is Level.OK


def test_the_sign_does_not_matter():
    watch = stages()
    feed(watch, 0, 15, 13)
    assert feed(watch, 960, 14, -13)[-1] is Level.WARNING


def test_around_the_limit():
    watch = stages()
    for minute in range(120):
        assert watch.step(minute * MINUTE, Decimal(4 + minute % 2 * 2)) is Level.OK


def test_due():
    watch = stages()
    assert watch.due() is None
    watch.step(100, Decimal(13))
    assert watch.due() == 1900
    watch.step(200, None)
    assert watch.due() is None
    feed(watch, 300, 30, 13)
    assert watch.due() is None  # nothing higher to wait for


def test_level_from_before():
    assert stages(Level.WARNING).step(0, Decimal(2)) is Level.OK
