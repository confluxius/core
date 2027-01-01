"""The charge of a group of batteries, from the values of its members."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from confluxius.integrations.battery_group.rules import (
    Battery,
    Charge,
    Gap,
    Reading,
    charge_of,
    percent,
    power_of,
    strands,
)

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
AGE = timedelta(minutes=5)


def battery(strand=0, remaining="r", capacity="c", typed=None):
    typed = None if typed is None else Decimal(typed)
    return Battery("s", remaining, capacity, typed, strand)


def readings(old=timedelta(0), **values):
    found = {k: Reading(None if v is None else Decimal(v), NOW - old) for k, v in values.items()}
    return found.get


def charge(which, read):
    return charge_of(which, read, NOW, AGE)


def bank(*parts):
    """Batteries from (strand, remaining, capacity)."""
    batteries = [battery(strand) for strand, _, _ in parts]
    charges = [Charge(Decimal(r), Decimal(c), NOW) for _, r, c in parts]
    return strands(batteries, charges)


def test_parallel_batteries_add_up():
    whole = bank((0, 70, 100), (0, 68, 100), (0, 67, 100), (0, 67, 100))
    assert (whole.remaining, whole.capacity) == (272, 400)
    assert percent(whole) == 68


def test_a_strand_counts_its_weakest():
    whole = bank((1, 40, 100), (1, 60, 100), (2, 40, 100), (2, 60, 100))
    assert (whole.remaining, whole.capacity) == (80, 200)
    assert percent(whole) == 40


def test_capacity_typed_in():
    found = charge(battery(remaining="", capacity="", typed=200), readings(s=50))
    assert (found.remaining, found.capacity) == (100, 200)


def test_remaining_reported_capacity_typed_in():
    found = charge(battery(capacity="", typed=100), readings(s=80, r=90))
    assert (found.remaining, found.capacity) == (90, 100)


def test_reported_capacity_wins():
    found = charge(battery(typed=100), readings(s=50, r=49, c=98))
    assert found.capacity == 98


def test_slightly_overfull_counts_as_full():
    assert charge(battery(), readings(s=100, r=105, c=100)).remaining == 100
    assert charge(battery(), readings(s=100, r="105.01", c=100)) is Gap.IMPLAUSIBLE


@pytest.mark.parametrize(
    ("values", "gap"),
    [
        ({"s": 50, "r": 50}, Gap.MISSING),
        ({"r": 50, "c": 100}, Gap.MISSING),
        ({"s": 50, "r": None, "c": 100}, Gap.INVALID),
        ({"s": None, "r": 50, "c": 100}, Gap.INVALID),
        ({"s": 50, "r": 50, "c": 0}, Gap.IMPLAUSIBLE),
        ({"s": 50, "r": -1, "c": 100}, Gap.IMPLAUSIBLE),
        ({"s": 101, "r": 50, "c": 100}, Gap.IMPLAUSIBLE),
    ],
)
def test_gaps(values, gap):
    assert charge(battery(), readings(**values)) is gap


def test_every_used_value_may_be_too_old():
    assert isinstance(charge(battery(), readings(s=50, r=50, c=100, old=AGE)), Charge)
    fresh = {k: Reading(Decimal(v), NOW) for k, v in {"s": 50, "r": 50, "c": 100}.items()}
    for key, value in fresh.items():
        late = Reading(value.value, NOW - AGE - timedelta(seconds=1))
        assert charge(battery(), {**fresh, key: late}.get) is Gap.OLD
        assert charge(battery(), {**fresh, key: Reading(value.value, None)}.get) is Gap.OLD


def test_measured_at_is_the_oldest():
    early = NOW - timedelta(minutes=3)
    values = {"s": Reading(Decimal(50), NOW), "r": Reading(Decimal(50), early)}
    values["c"] = Reading(Decimal(100), NOW)
    one = charge(battery(), values.get)
    assert one.measured_at == early
    other = Charge(Decimal(1), Decimal(2), NOW)
    assert strands([battery(), battery()], [other, one]).measured_at == early


def test_a_time_in_the_future_is_not_old():
    ahead = readings(s=50, r=50, c=100, old=-timedelta(minutes=1))
    assert isinstance(charge(battery(), ahead), Charge)


def test_a_value_that_went_stale_is_old_not_wrong():
    """The platform takes the number away once a source is silent for long; what happened is
    still that it is silent."""
    late = Reading(None, NOW - AGE - timedelta(seconds=1))
    assert charge(battery(), {"s": late}.get) is Gap.OLD


def powers(count=4):
    return [Battery(f"s{i}", "", "", Decimal(100), 0, f"p{i}") for i in range(count)]


def flow(read, batteries=None):
    return power_of(batteries or powers(), read, NOW, AGE)


def test_powers_add_up():
    values = dict(zip(("p0", "p1", "p2", "p3"), (200, 210, 190, 250), strict=True))
    fresh = readings(**values)
    older = Reading(Decimal(190), NOW - timedelta(minutes=2))
    found = flow(lambda uid: older if uid == "p2" else fresh(uid))
    assert (found.watts, found.measured_at) == (850, NOW - timedelta(minutes=2))


def test_opposite_powers_cancel():
    assert flow(readings(p0=300, p1=300, p2=-300, p3=-300)).watts == 0


def test_no_power_without_all():
    assert flow(readings(p0=1, p1=1, p2=1)) is None
    assert flow(readings(p0=1, p1=1, p2=1, p3=None)) is None
    every = {"p0": 1, "p1": 1, "p2": 1, "p3": 1}
    assert flow(readings(old=AGE, **every)).watts == 4
    assert flow(readings(old=AGE + timedelta(seconds=1), **every)) is None
    assert flow(readings(**every), [*powers(3), battery()]) is None  # one has no source
