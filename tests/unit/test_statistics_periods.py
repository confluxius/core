from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from confluxius.core.statistics import StatRow
from confluxius.core.timezones import use_bundled_timezones, zone
from confluxius.storage.statistics_periods import aggregate

use_bundled_timezones()
BERLIN = zone("Europe/Berlin")


def epoch(moment: datetime) -> int:
    return int(moment.timestamp())


def row(start: int, offset: int = 3600, valid: int = 3600, **changes) -> StatRow:
    values = {
        "mean": Decimal(10),
        "minimum": Decimal(5),
        "maximum": Decimal(15),
        "increase": None,
        "energy_positive": None,
        "energy_negative": None,
    }
    values.update(changes)
    return StatRow("e1", start, offset, valid * 1000, **values)  # `valid` in seconds


def berlin_rows(first: datetime, last: datetime):
    """One row per UTC hour with the real offset of Europe/Berlin."""
    rows = []
    moment = first
    while moment <= last:
        offset = int(moment.astimezone(BERLIN).utcoffset().total_seconds())
        rows.append(row(epoch(moment), offset))
        moment += timedelta(hours=1)
    return rows


def test_a_day_of_24_hours_is_summed_and_the_mean_is_weighted():
    start = epoch(datetime(2026, 6, 10, 0, 0, tzinfo=UTC))
    rows = [
        row(start + i * 3600, 7200, mean=Decimal(i), increase=Decimal(1), minimum=Decimal(i))
        for i in range(24)
    ]
    # local day: 2026-06-10 02:00 .. 2026-06-11 02:00; look at the 10th only
    (first, second) = aggregate(rows, "day")

    assert (first.start, first.hours) == ("2026-06-10", 22)
    assert (second.start, second.hours) == ("2026-06-11", 2)
    assert first.increase == 22
    assert first.minimum == 0
    assert first.mean == Decimal(sum(range(22))) / 22


def test_the_day_the_summer_time_starts_has_23_hours_and_the_day_it_ends_has_25():
    spring = aggregate(
        berlin_rows(datetime(2026, 3, 28, 12, tzinfo=UTC), datetime(2026, 3, 30, 12, tzinfo=UTC)),
        "day",
    )
    autumn = aggregate(
        berlin_rows(datetime(2026, 10, 24, 12, tzinfo=UTC), datetime(2026, 10, 26, 12, tzinfo=UTC)),
        "day",
    )

    assert {p.start: p.hours for p in spring}["2026-03-29"] == 23
    assert {p.start: p.hours for p in autumn}["2026-10-25"] == 25


def test_a_change_of_the_time_zone_does_not_move_the_days_that_are_already_stored():
    old = datetime(2026, 1, 10, 0, tzinfo=UTC)
    rows = [row(epoch(old) + i * 3600, 3600) for i in range(24)]  # stored with +1 h
    later = epoch(datetime(2026, 1, 12, 0, tzinfo=UTC))
    rows += [row(later + i * 3600, 0) for i in range(24)]  # after the change: UTC

    days = {p.start: p.hours for p in aggregate(rows, "day")}

    assert days == {"2026-01-10": 23, "2026-01-11": 1, "2026-01-12": 24}


def test_months_and_years_use_the_local_date():
    last_hour_of_january = epoch(datetime(2026, 1, 31, 22, tzinfo=UTC))  # 23:00 in Berlin
    first_hour_of_february = last_hour_of_january + 3600  # 00:00 in Berlin
    new_year = epoch(datetime(2026, 12, 31, 23, tzinfo=UTC))  # 00:00 of 2027 in Berlin
    rows = [row(last_hour_of_january), row(first_hour_of_february), row(new_year)]

    months = {p.start: p.hours for p in aggregate(rows, "month")}
    years = {p.start: p.hours for p in aggregate(rows, "year")}

    assert months == {"2026-01": 1, "2026-02": 1, "2027-01": 1}
    assert years == {"2026": 2, "2027": 1}


def test_an_hour_is_returned_one_to_one_with_its_utc_time():
    start = epoch(datetime(2026, 11, 21, 10, tzinfo=UTC))

    (hour,) = aggregate([row(start, mean=Decimal("12.5"))], "hour")

    assert hour.start == "2026-11-21T10:00:00Z"
    assert hour.hours == 1 and hour.mean == Decimal("12.5") and hour.valid_seconds == 3600


def test_rows_without_a_mean_do_not_spoil_the_mean_and_zero_seconds_do_not_divide():
    start = epoch(datetime(2026, 6, 10, 10, tzinfo=UTC))
    counter = row(start, mean=None, minimum=None, maximum=None, increase=Decimal(4))
    measured = row(start + 3600, mean=Decimal(8), valid=1800)
    empty = row(start + 7200, valid=0, mean=None, minimum=None, maximum=None)

    (day,) = aggregate([counter, measured, empty], "day")

    assert day.mean == 8
    assert day.increase == 4
    assert day.valid_seconds == 3600 + 1800
    assert day.hours == 3


def test_nothing_in_nothing_out_and_an_unknown_period_is_rejected():
    assert aggregate([], "day") == []
    with pytest.raises(ValueError):
        aggregate([], "week")


def test_numbers_at_the_decimal_limit_leave_the_mean_out_instead_of_raising():
    start = epoch(datetime(2026, 6, 10, 10, tzinfo=UTC))
    rows = [row(start, mean=Decimal("9E+999999")), row(start + 3600, mean=Decimal("9E+999999"))]

    (day,) = aggregate(rows, "day")

    assert day.mean is None
    assert day.hours == 2
