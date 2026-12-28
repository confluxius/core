"""One view of the energy page: total, series and share per device in one pass."""

import random
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest
from test_balance import BERLIN, CAL, H, entity, grid_meters, row

from confluxius.core.balance import SPANS, BalanceView, assign, balance_periods, balance_view


def local(*args):
    return int(datetime(*args, tzinfo=BERLIN).timestamp())


WINDOWS = {
    "day": (local(2026, 6, 21), local(2026, 6, 22)),
    "month": (local(2026, 3, 1), local(2026, 4, 1)),
    "year": (local(2026, 1, 1), local(2027, 1, 1)),
}


def offset(hour):
    return int(datetime.fromtimestamp(hour, BERLIN).utcoffset().total_seconds())


def plant(rng):
    records = [entity("wr1", "ac", "pv_production"), entity("wr2", "ac", "pv_production")]
    if rng.random() < 0.5:
        records.append(entity("net", "p", "grid_power", sign="import_positive"))
    else:
        records += grid_meters()
    if rng.random() < 0.5:
        records.append(entity("bat", "p", "battery_power", sign="charge_positive"))
    if rng.random() < 0.3:
        records[1] = replace(records[1], orphaned=True)
    return records


def random_rows(rng, records, start, end):
    rows = {}
    for record in records:
        first = start + rng.randrange(0, 30) * H
        last = end - rng.randrange(0, 30) * H if record.orphaned else end
        rows[record.uid] = [
            row(
                record.uid,
                hour,
                increase=rng.randrange(0, 3000) / 1000,
                positive=rng.random() * 2000,
                negative=rng.random() * 500,
                offset=offset(hour),
            )
            for hour in range(first, last, H)
            if rng.random() > 0.05 or record.description.value_behavior != "measurement"
        ]
    return rows


@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("span", ["day", "month"])
def test_total_and_items_equal_the_balance(span, seed):
    rng = random.Random(seed)
    records = plant(rng)
    start, end = WINDOWS[span]
    rows = random_rows(rng, records, start, end)
    spans = {u: (r[0].period_start, r[-1].period_start) for u, r in rows.items() if r}
    assignment = assign(records, history=True)
    options = {"calendar": rng.choice([CAL, None]), "zone": BERLIN, "spans": spans}
    view = balance_view(assignment, rows, start, end, span, **options)
    whole, series = SPANS[span]
    [total] = balance_periods(assignment, rows, start, end, whole, **options)
    assert view.total == total
    assert view.items == balance_periods(assignment, rows, start, end, series, **options)


def test_a_year_has_twelve_months():
    rng = random.Random(1)
    records = plant(rng)
    start, end = WINDOWS["year"]
    rows = random_rows(rng, records, start, end)
    options = {"calendar": CAL, "zone": BERLIN}
    assignment = assign(records, history=True)
    view = balance_view(assignment, rows, start, end, "year", **options)
    assert [i.start for i in view.items] == [f"2026-{m:02}" for m in range(1, 13)]
    [total] = balance_periods(assignment, rows, start, end, "year", **options)
    assert view.total == total


@pytest.mark.parametrize(("day", "hours"), [((2026, 10, 25), 25), ((2026, 3, 29), 23)])
def test_clock_change_days(day, hours):
    start = local(*day)
    view = balance_view(
        assign(grid_meters()), {}, start, start + hours * H, "day", calendar=CAL, zone=BERLIN
    )
    assert view.total.hours == hours
    assert len(view.items) == hours


def view_of(records, rows, hours=24):
    start = WINDOWS["day"][0]
    return balance_view(
        assign(records), rows, start, start + hours * H, "day", calendar=CAL, zone=BERLIN
    )


def test_shares_name_each_device():
    start = WINDOWS["day"][0]
    records = [entity(d, "export", "grid_export", kind="counter") for d in ("a", "b", "still")]
    rows = {
        "a:export": [row("a:export", start, increase=89), row("a:export", start + H, increase=0)],
        "b:export": [row("b:export", start, increase=40), row("b:export", start + H, increase=6)],
    }
    view = view_of(records, rows, hours=2)
    found = {s.source.device_uid: s.energy_kwh for s in view.shares}
    assert found == {"a": Decimal(89), "b": Decimal(46), "still": None}
    both = view_of(records[:2], rows, hours=2)
    assert both.total.values["grid_export"].value_kwh == Decimal(135)


@pytest.mark.parametrize(
    ("unit", "increases", "whole"),
    [
        ("Wh", [1000, 0, 2000, 1000], True),
        ("kWh", [1], True),
        ("Wh", [1000, 1200, 2000], False),
        ("kWh", [0, 0], False),
    ],
)
def test_a_meter_of_whole_kwh_is_recognised(unit, increases, whole):
    start = WINDOWS["day"][0]
    records = [entity("m", "export", "grid_export", kind="counter", unit=unit)]
    rows = {
        "m:export": [row("m:export", start + i * H, increase=v) for i, v in enumerate(increases)]
    }
    [share] = view_of(records, rows).shares
    assert share.whole_kwh is whole


def test_a_power_is_never_a_meter_of_whole_kwh():
    start = WINDOWS["day"][0]
    rows = {"wr:ac": [row("wr:ac", start, positive=1000)]}
    [share] = view_of([entity("wr", "ac", "pv_production")], rows).shares
    assert (share.energy_kwh, share.whole_kwh) == (Decimal(1), False)


def test_no_full_hour_yet():
    start = WINDOWS["day"][0]
    view = balance_view(
        assign(grid_meters()), {}, start, start + H - 1, "day", calendar=CAL, zone=BERLIN
    )
    assert view == BalanceView(None, [], [])


def test_hours_stored_with_another_offset_stay_in_the_total():
    start = WINDOWS["day"][0]
    rows = {"m:import": [row("m:import", start + i * H, increase=1, offset=0) for i in range(24)]}
    records = [entity("m", "import", "grid_import", kind="counter")]
    view = view_of(records, rows)
    assert view.total.start == "2026-06-21"
    assert view.total.values["grid_import"].value_kwh == 24
