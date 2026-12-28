"""A counter that catches up after a gap: the view of the energy page counts the gap and the hour
that makes up for it as one, for every quantity or for none."""

import random
from dataclasses import replace
from decimal import Decimal

import pytest
from test_balance import BERLIN, CAL, H, entity, row
from test_balance_view import WINDOWS

from confluxius.core.balance import assign, balance_periods, balance_view
from confluxius.core.balance_hints import hints_of, plausible

MIDNIGHT = WINDOWS["day"][0]
PV = entity("wr", "ac", "pv_production", kind="counter")
IMPORT = entity("net", "import", "grid_import", kind="counter")
EXPORT = entity("net", "export", "grid_export", kind="counter")

# a day in June: 2 kWh in each hour from 8 to 18 o'clock, 0.5 kWh used in every hour
SUN = [Decimal(2 if 8 <= h < 18 else 0) for h in range(24)]
BOUGHT = [Decimal(0) if s else Decimal("0.5") for s in SUN]
SOLD = [Decimal("1.5") if s else Decimal(0) for s in SUN]


def caught_up(values, first, last):
    """The hours from `first` on have no row, `last` carries their increase."""
    return [
        *values[:first],
        *[None] * (last - first),
        sum(values[first : last + 1]),
        *values[last + 1 :],
    ]


def rows_of(uid, values, start=MIDNIGHT):
    return [row(uid, start + i * H, increase=v) for i, v in enumerate(values) if v is not None]


def day(production, bought, sold, *, before=None, span="day", hours=24, spans=None):
    rows = {
        PV.uid: rows_of(PV.uid, production),
        IMPORT.uid: rows_of(IMPORT.uid, bought),
        EXPORT.uid: rows_of(EXPORT.uid, sold),
    }
    for uid, found in (before or {}).items():
        rows[uid] = [*found, *rows[uid]]
    assignment = assign([PV, IMPORT, EXPORT], history=True)
    view = balance_view(
        assignment,
        rows,
        MIDNIGHT,
        MIDNIGHT + hours * H,
        span,
        calendar=CAL,
        zone=BERLIN,
        spans=spans,
    )
    return view, hints_of(view, assignment, located=True)


def figures(view):
    total = view.total
    return (
        total.values["house_consumption"].value_kwh,
        total.kpis["self_consumption_rate"].value,
        round(total.kpis["autarky"].value, 3),
    )


TRUTH = (Decimal(12), Decimal("0.25"), Decimal("0.417"))


@pytest.mark.parametrize(
    "found",
    [
        (SUN, BOUGHT, SOLD),
        (caught_up(SUN, 9, 15), BOUGHT, SOLD),
        (SUN, caught_up(BOUGHT, 9, 15), caught_up(SOLD, 9, 15)),
        (caught_up(SUN, 9, 13), caught_up(BOUGHT, 11, 15), caught_up(SOLD, 11, 15)),
        (caught_up(SUN, 9, 15), caught_up(BOUGHT, 9, 15), caught_up(SOLD, 9, 15)),
    ],
    ids=["no gap", "inverter", "grid meter", "overlapping", "all"],
)
def test_a_gap_that_was_made_up_for_changes_no_sum(found):
    view, hints = day(*found)
    assert figures(view) == TRUTH
    assert view.compared["house_consumption"] == 12
    assert view.total.complete
    assert plausible(hints)
    assert [h.code for h in hints] == (
        [] if found[0] is SUN and found[1] is BOUGHT else ["catch_up"]
    )


def test_the_hours_themselves_stay_unknown():
    view, _ = day(caught_up(SUN, 9, 15), BOUGHT, SOLD)
    house = [item.values["house_consumption"].value_kwh for item in view.items]
    assert house[9:16] == [None] * 7
    assert house[8] == house[16] == Decimal("0.5")


def test_a_gap_from_the_day_before_counts_for_nothing_but_its_own_sum():
    # no row since 20:00 of the day before; 10:00 carries it all
    late = [None] * 10 + [Decimal(9)] + BOUGHT[11:]
    before = {IMPORT.uid: rows_of(IMPORT.uid, [Decimal("0.5")], MIDNIGHT - 4 * H)}
    view, hints = day(SUN, late, SOLD, before=before)
    total = view.total
    assert total.values["grid_import"].value_kwh == 9 + sum(BOUGHT[11:])
    assert total.values["house_consumption"].value_kwh == Decimal("6.5")  # 11 to 24 o'clock
    assert total.values["house_consumption"].status == "partial"
    assert total.kpis["autarky"].reason == "partial"
    assert [h.code for h in hints] == ["coarse_meter", "missing_hours", "catch_up"]


def test_a_gap_that_ended_at_midnight_is_seen_too():
    late = [Decimal(5), *BOUGHT[1:]]
    before = {IMPORT.uid: rows_of(IMPORT.uid, [Decimal("0.5")], MIDNIGHT - 4 * H)}
    view, _ = day(SUN, late, SOLD, before=before)
    assert view.total.values["house_consumption"].value_kwh == Decimal("11.5")


def test_a_gap_longer_than_the_rows_read_is_seen_by_its_first_row():
    spans = {
        uid: (MIDNIGHT - 900 * H, MIDNIGHT + 23 * H) for uid in (PV.uid, IMPORT.uid, EXPORT.uid)
    }
    before = {
        uid: rows_of(uid, [Decimal(0)] * 24, MIDNIGHT - 24 * H) for uid in (PV.uid, EXPORT.uid)
    }
    view, _ = day(SUN, [Decimal(300), *BOUGHT[1:]], SOLD, before=before, spans=spans)
    assert view.total.values["house_consumption"].value_kwh == Decimal("11.5")


def test_the_second_device_of_a_quantity_keeps_its_hours():
    other = entity("wr2", "ac", "pv_production", kind="counter")
    records = [PV, other, IMPORT, EXPORT]
    half = [v / 2 for v in SUN]
    rows = {
        PV.uid: rows_of(PV.uid, caught_up(half, 9, 15)),
        other.uid: rows_of(other.uid, half),
        IMPORT.uid: rows_of(IMPORT.uid, BOUGHT),
        EXPORT.uid: rows_of(EXPORT.uid, SOLD),
    }
    view = balance_view(
        assign(records), rows, MIDNIGHT, MIDNIGHT + 24 * H, "day", calendar=CAL, zone=BERLIN
    )
    assert view.total.values["pv_production"].value_kwh == 20
    assert figures(view) == TRUTH


def test_a_gap_nothing_makes_up_for_leaves_out_all_of_it():
    # the inverter only knows its power and lost 10 to 12; the meter was away from 9 to 15
    power = entity("wr", "ac", "pv_production")
    sun = [
        row(power.uid, MIDNIGHT + h * H, positive=SUN[h] * 1000)
        for h in range(24)
        if h not in (10, 11)
    ]
    rows = {
        power.uid: sun,
        IMPORT.uid: rows_of(IMPORT.uid, caught_up(BOUGHT, 9, 15)),
        EXPORT.uid: rows_of(EXPORT.uid, caught_up(SOLD, 9, 15)),
    }
    assignment = assign([power, IMPORT, EXPORT])
    view = balance_view(
        assignment, rows, MIDNIGHT, MIDNIGHT + 24 * H, "day", calendar=CAL, zone=BERLIN
    )
    total = view.total
    assert total.values["house_consumption"].value_kwh == Decimal("8.5")  # 17 known hours
    assert total.values["grid_export"].value_kwh == 15
    assert plausible(hints_of(view, assignment, located=True))


def test_the_night_of_an_inverter_is_no_gap():
    asleep = [v if 6 <= h < 21 else None for h, v in enumerate(SUN)]
    before = {PV.uid: rows_of(PV.uid, [Decimal("0.1")], MIDNIGHT - 4 * H)}
    view, hints = day(asleep, BOUGHT, SOLD, before=before)
    assert figures(view) == TRUTH
    assert hints == []


def test_a_day_of_a_month_does_not_carry_the_gap_of_another():
    production = [*SUN[:15], *[None] * 18, sum(SUN[15:]) + SUN[8] + SUN[9], *SUN[10:]]
    start, end = MIDNIGHT, MIDNIGHT + 48 * H
    assert len(production) == 48
    rows = {
        PV.uid: rows_of(PV.uid, production),
        IMPORT.uid: rows_of(IMPORT.uid, BOUGHT * 2),
        EXPORT.uid: rows_of(EXPORT.uid, SOLD * 2),
    }
    assignment = assign([PV, IMPORT, EXPORT])
    view = balance_view(assignment, rows, start, end, "month", calendar=CAL, zone=BERLIN)
    assert view.total.values["house_consumption"].value_kwh == 24
    first, second = (i.values["house_consumption"] for i in view.items)
    assert (first.status, second.status) == ("partial", "partial")
    assert second.value_kwh == 7  # 10 to 24 o'clock


def test_the_balance_of_the_interface_stays_as_it_was():
    rows = {
        PV.uid: rows_of(PV.uid, caught_up(SUN, 9, 15)),
        IMPORT.uid: rows_of(IMPORT.uid, BOUGHT),
        EXPORT.uid: rows_of(EXPORT.uid, SOLD),
    }
    [found] = balance_periods(
        assign([PV, IMPORT, EXPORT]),
        rows,
        MIDNIGHT,
        MIDNIGHT + 24 * H,
        "day",
        calendar=CAL,
        zone=BERLIN,
    )
    assert found.values["house_consumption"].missing_hours == 6


def test_a_removed_only_meter_is_a_missing_role():
    gone = [replace(IMPORT, orphaned=True), replace(EXPORT, orphaned=True)]
    old = (MIDNIGHT - 900 * H, MIDNIGHT - 5 * H)
    spans = {PV.uid: (MIDNIGHT - 9000 * H, MIDNIGHT + 23 * H), IMPORT.uid: old, EXPORT.uid: old}
    assignment = assign([PV, *gone], history=True)
    options = {"calendar": CAL, "zone": BERLIN, "spans": spans}

    def codes(start):
        rows = {PV.uid: rows_of(PV.uid, SUN * 2, start - 24 * H)}
        view = balance_view(assignment, rows, start, start + 24 * H, "day", **options)
        return [(h.code, h.params) for h in hints_of(view, assignment, located=True)]

    quantities = [{"quantity": "grid_import"}, {"quantity": "grid_export"}]
    assert codes(MIDNIGHT) == [("missing_role", q) for q in quantities]
    assert codes(MIDNIGHT - 2400 * H) == [("not_measured_then", q) for q in quantities]


def test_a_coarse_production_meter_may_lag_too():
    sun = [Decimal(1) if h in (10, 14) else Decimal(0) for h in range(24)]
    sold = [Decimal("0.24") if 8 <= h < 18 else Decimal(0) for h in range(24)]
    _, hints = day(sun, [Decimal("0.3")] * 24, sold)
    assert [h.code for h in hints] == ["coarse_meter"]


@pytest.mark.parametrize("seed", range(30))
def test_random_gaps_inside_the_day_change_no_sum(seed):
    rng = random.Random(seed)

    def with_gaps(values):
        for _ in range(rng.randrange(3)):
            first = rng.randrange(1, 20)
            last = rng.randrange(first + 1, 24)
            part = values[first : last + 1]
            if values[first - 1] is not None and None not in part:
                values = caught_up(values, first, last)
        return values

    view, hints = day(with_gaps(SUN), with_gaps(BOUGHT), with_gaps(SOLD))
    assert figures(view) == TRUTH
    assert view.compared == {
        "pv_production": 20,
        "grid_import": 7,
        "grid_export": 15,
        "house_consumption": 12,
    }
    assert {h.code for h in hints} <= {"catch_up", "coarse_meter"}
