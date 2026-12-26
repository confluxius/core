"""A new level of a value is taken over after a while (meter swapped, one absurd reading)."""

from decimal import Decimal

import pytest

from confluxius.core.processing import Outcome, Step
from confluxius.core.processing.levels import NEW_LEVEL_READINGS, NEW_LEVEL_SECONDS, LevelWatch
from confluxius.plugin_api.vocabulary import Quality

COUNTER = {"min": 0, "monotonic": True}
POWER = {"max_step": 1000}


def rejected(value, reason="decreasing"):
    return Outcome(Decimal(1), Quality.IMPLAUSIBLE, reason, (Step("decode", Decimal(value)),))


def feed(watch, memory, readings, spec=COUNTER, reason="decreasing", every=60.0):
    """Hand in rejected readings, one per `every` seconds; whether each ended the old level."""
    return [
        watch.learn(memory, "p", rejected(value, reason), spec, number * every)
        for number, value in enumerate(readings)
    ]


def test_a_steady_lower_counter_becomes_the_new_level():
    memory = {"p": Decimal(9000)}
    ended = feed(LevelWatch(), memory, range(100, 111))
    assert ended == [False] * 10 + [True]  # after ten minutes
    assert "p" not in memory  # the next reading is checked like the first after a start


def test_many_readings_in_a_short_time_are_not_enough():
    memory = {"p": Decimal(9000)}
    ended = feed(LevelWatch(), memory, [0] * 100, every=1.0)
    assert not any(ended) and memory == {"p": Decimal(9000)}


def test_few_readings_over_a_long_time_are_not_enough():
    memory = {"p": Decimal(9000)}
    ended = feed(LevelWatch(), memory, [100] * NEW_LEVEL_READINGS, every=NEW_LEVEL_SECONDS)
    assert ended == [False] * (NEW_LEVEL_READINGS - 1) + [True]


def test_a_valid_reading_starts_the_wait_again():
    watch, memory = LevelWatch(), {"p": Decimal(9000)}
    feed(watch, memory, [100] * 9)
    good = Outcome(Decimal(9001), Quality.VALID, None, ())
    assert watch.learn(memory, "p", good, COUNTER, 550.0) is False
    assert memory == {"p": Decimal(9001)}
    assert watch.learn(memory, "p", rejected(100), COUNTER, 700.0) is False


def test_readings_that_contradict_each_other_are_no_level():
    memory = {"p": Decimal(0)}
    ended = feed(LevelWatch(), memory, [5000, 9000] * 10, POWER, "step_too_large")
    assert not any(ended)


def test_a_steady_power_beyond_the_step_becomes_the_new_level():
    memory = {"p": Decimal(100)}
    ended = feed(LevelWatch(), memory, [5000, 5010] * 6, POWER, "step_too_large")
    assert True in ended


@pytest.mark.parametrize("reason", ["out_of_range", "undecodable", "helper_invalid"])
def test_other_failures_never_make_a_level(reason):
    memory = {"p": Decimal(100)}
    assert not any(feed(LevelWatch(), memory, [5000] * 20, COUNTER, reason))
    assert memory == {"p": Decimal(100)}
