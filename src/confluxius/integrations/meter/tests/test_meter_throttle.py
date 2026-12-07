from decimal import Decimal

from confluxius.integrations.meter.throttle import Throttle


def run(throttle, counter):
    return [
        throttle.offer("p", Decimal(value), now, counter=counter)
        for now, value in ((0, 10), (5, 20), (10, 30))
    ]


def test_throttle_average_and_last():
    assert run(Throttle(10, {}), counter=False) == [Decimal(10), None, Decimal(25)]
    assert run(Throttle(10, {}), counter=True) == [Decimal(10), None, Decimal(30)]


def test_throttle_per_point_and_zero():
    throttle = Throttle(10, {"fast": 0, "slow": 100})
    for now in range(5):
        assert throttle.offer("fast", Decimal(now), now, counter=False) == now
    assert throttle.offer("slow", Decimal(1), 0, counter=False) == 1
    assert throttle.offer("slow", Decimal(2), 50, counter=False) is None
    assert throttle.offer("slow", Decimal(3), 100, counter=False) == Decimal("2.5")
    assert Throttle(0, {}).offer("p", Decimal(7), 0, counter=False) == 7
    assert Throttle(0, {}).offer("p", Decimal(8), 0, counter=False) == 8


def test_publications_stay_on_the_interval_grid_when_telegrams_are_off_the_beat():
    throttle = Throttle(10, {})
    published = 0
    for step in range(int(600 / 0.98)):
        now = step * 0.98
        if throttle.offer("p", Decimal(step), now, counter=False) is not None:
            published += 1
    assert 59 <= published <= 61  # drifting on the time of the last telegram gave about 55


def test_grid_resyncs_after_a_long_gap():
    throttle = Throttle(10, {})
    assert throttle.offer("p", Decimal(1), 0, counter=True) == 1
    assert throttle.offer("p", Decimal(2), 100, counter=True) == 2  # long gap: publish at once
    assert throttle.offer("p", Decimal(3), 105, counter=True) is None
    assert throttle.offer("p", Decimal(4), 110, counter=True) == 4  # a new grid from 100
