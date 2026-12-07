from decimal import Decimal

from confluxius.storage.statistics_accumulator import Accumulator, HourSums

H = 3600
BASE = 100 * H  # an hour boundary far from zero


def mean(sums: HourSums) -> Decimal:
    return sums.weighted / sums.seconds


def test_a_measurement_is_a_time_weighted_mean_with_minimum_and_maximum():
    acc = Accumulator("measurement")
    acc.update(Decimal(10), True, BASE)
    acc.update(Decimal(30), True, BASE + 1800)
    acc.close(BASE + H)

    (hour,) = acc.take()

    assert hour.hour_start == BASE
    assert hour.seconds == 3600
    assert mean(hour) == 20
    assert (hour.minimum, hour.maximum) == (10, 30)


def test_a_segment_across_the_hour_boundary_is_split():
    acc = Accumulator("measurement")
    acc.update(Decimal(100), True, BASE + 3570)
    acc.close(BASE + 3630)

    first, second = acc.take()

    assert (first.hour_start, first.seconds, first.weighted) == (BASE, 30, 3000)
    assert (second.hour_start, second.seconds, second.weighted) == (BASE + H, 30, 3000)


def test_stale_and_unavailable_intervals_bring_no_valid_seconds():
    acc = Accumulator("measurement")
    acc.update(Decimal(50), True, BASE)
    acc.update(Decimal(50), False, BASE + 600)  # stale: no longer counted
    acc.update(Decimal(70), True, BASE + 3000)
    acc.close(BASE + H)

    (hour,) = acc.take()

    assert hour.seconds == 1200
    assert mean(hour) == 60


def test_a_pure_unavailable_interval_gives_no_hour():
    acc = Accumulator("measurement")
    acc.update(None, False, BASE)
    acc.close(BASE + H)

    assert acc.take() == []


def test_valid_seconds_never_exceed_the_hour_even_with_updates_at_the_same_time():
    acc = Accumulator("measurement")
    acc.update(Decimal(1), True, BASE)
    acc.update(Decimal(2), True, BASE)
    acc.update(Decimal(3), True, BASE)
    acc.close(BASE + H + 5000)  # a flush long after the hour ended

    hours = acc.take()

    assert all(h.seconds <= H for h in hours)
    assert sum(h.seconds for h in hours) == H + 5000


def test_a_power_gets_the_energy_of_each_direction():
    acc = Accumulator("power")
    acc.update(Decimal(400), True, BASE)
    acc.update(Decimal(-200), True, BASE + 1800)
    acc.close(BASE + H)

    (hour,) = acc.take()

    assert hour.energy_positive == 200  # 400 W for half an hour
    assert hour.energy_negative == 100


def test_an_unsigned_power_has_no_negative_energy():
    acc = Accumulator("power")
    acc.update(Decimal(600), True, BASE)
    acc.close(BASE + H)

    (hour,) = acc.take()

    assert hour.energy_positive == 600
    assert hour.energy_negative == 0


def test_a_counter_adds_up_the_steps_and_treats_a_drop_as_a_reset():
    acc = Accumulator("counter", baseline=Decimal(95))
    acc.update(Decimal(100), True, BASE + 10)  # +5 against the baseline
    acc.update(Decimal(130), True, BASE + 20)  # +30
    acc.update(Decimal(20), True, BASE + 30)  # reset or a swapped meter: counts 20
    acc.update(Decimal(25), True, BASE + 40)  # +5
    acc.close(BASE + 50)

    (hour,) = acc.take()

    assert hour.increase == 60
    assert hour.minimum is None and hour.maximum is None


def test_the_first_counter_value_without_a_baseline_brings_no_increase():
    acc = Accumulator("counter")
    acc.update(Decimal(1000), True, BASE + 10)
    acc.update(Decimal(1003), True, BASE + 20)
    acc.close(BASE + 30)

    (hour,) = acc.take()

    assert hour.increase == 3


def test_an_invalid_counter_reading_does_not_change_the_baseline():
    acc = Accumulator("counter", baseline=Decimal(100))
    acc.update(Decimal(0), False, BASE + 10)  # a stale or unavailable event carries no reading
    acc.update(Decimal(104), True, BASE + 20)
    acc.close(BASE + 30)

    (hour,) = acc.take()

    assert hour.increase == 4


def test_a_counter_step_belongs_to_the_hour_of_the_new_value():
    acc = Accumulator("counter", baseline=Decimal(100))
    acc.update(Decimal(100), True, BASE + 3599)
    acc.update(Decimal(107), True, BASE + 3601)
    acc.close(BASE + 3700)

    first, second = acc.take()

    assert first.hour_start == BASE and not first.increase
    assert second.hour_start == BASE + H and second.increase == 7
    assert first.seconds + second.seconds == 3700 - 3599  # valid time from the first reading


def events():
    return [
        (Decimal(10), True, BASE),
        (Decimal(30), True, BASE + 700),
        (Decimal(30), False, BASE + 1500),
        (Decimal(-5), True, BASE + 2500),
        (Decimal(40), True, BASE + 3700),
        (Decimal(12), True, BASE + 5000),
    ]


def run_events(kind, take_each):
    acc = Accumulator(kind, baseline=Decimal(0) if kind == "counter" else None)
    parts = []
    for value, valid, now in events():
        acc.update(value, valid, now)
        if take_each:
            acc.close(now)
            parts.extend(acc.take())
    acc.close(BASE + 2 * H)
    parts.extend(acc.take())
    return parts


def total(parts):
    by_hour = {}
    for part in parts:
        entry = by_hour.setdefault(
            part.hour_start, [Decimal(0), Decimal(0), None, None, Decimal(0), Decimal(0)]
        )
        entry[0] += part.seconds
        entry[1] += part.weighted
        if part.minimum is not None:
            entry[2] = part.minimum if entry[2] is None else min(entry[2], part.minimum)
        if part.maximum is not None:
            entry[3] = part.maximum if entry[3] is None else max(entry[3], part.maximum)
        entry[4] += part.increase or 0
        entry[5] += part.energy_positive or 0
    for entry in by_hour.values():
        entry[5] = round(entry[5], 12)  # each part divides by 3600 once: equal to 28 digits
    return by_hour


def test_taking_in_pieces_gives_the_same_totals_as_taking_once():
    for kind in ("measurement", "power", "counter"):
        assert total(run_events(kind, take_each=True)) == total(
            run_events(kind, take_each=False)
        ), kind


def test_numbers_at_the_decimal_limit_do_not_raise():
    for kind in ("measurement", "power", "counter"):
        acc = Accumulator(kind, baseline=Decimal(1) if kind == "counter" else None)
        acc.update(Decimal("9E+999999"), True, BASE)
        acc.update(Decimal("-9E+999999"), True, BASE + 100)
        acc.update(Decimal(5), True, BASE + 200)
        acc.close(BASE + 300)
        acc.take()

        assert acc.errors >= 1, kind


def test_a_negative_counter_value_is_ignored_and_does_not_become_the_baseline():
    acc = Accumulator("counter", baseline=Decimal(1000))
    acc.update(Decimal(-1), True, BASE + 10)  # a read error that a meter passes through
    acc.update(Decimal(1001), True, BASE + 20)
    acc.close(BASE + 30)

    (hour,) = acc.take()

    assert hour.increase == 1
    assert acc.errors == 1


def test_the_energy_of_many_segments_has_no_rounding_residue():
    acc = Accumulator("power")
    for i in range(36):
        acc.update(Decimal(10), True, BASE + i * 100)
    acc.close(BASE + H)

    (hour,) = acc.take()

    assert hour.energy_positive == 10  # 10 W for an hour, exactly


def test_parts_of_odd_length_add_up_to_exactly_the_hour():
    acc = Accumulator("measurement")
    acc.update(Decimal(5), True, BASE)
    parts = []
    now = BASE
    while now < BASE + H:
        now = min(now + 300.004, BASE + H)
        acc.close(now)
        parts.extend(acc.take())

    assert sum(part.seconds for part in parts) == 3600


def test_the_counter_can_be_asked_for_its_last_value():
    acc = Accumulator("counter", baseline=Decimal(5))
    assert acc.last_counter == 5
    acc.update(Decimal(9), True, BASE)
    assert acc.last_counter == 9
