"""What a view must say about its numbers: missing, implausible or coarse values."""

from decimal import Decimal

import pytest
from test_balance import BERLIN, CAL, H, entity, row
from test_balance_view import WINDOWS

from confluxius.core.balance import assign, balance_view
from confluxius.core.balance_hints import Hint, hints_of, plausible

START = WINDOWS["day"][0] + 10 * H  # sunshine in every hour used here
PV = entity("wr", "ac", "pv_production", kind="counter")
IMPORT = entity("net", "import", "grid_import", kind="counter")
EXPORT = entity("net", "export", "grid_export", kind="counter")
DISCHARGE = entity("bat", "out", "battery_discharge", kind="counter")


def view_and_plant(amounts, *, located=True, hours=4):
    """`amounts`: per record the increase of each hour (None: no row)."""
    records = [record for record, _ in amounts]
    rows = {
        record.uid: [
            row(record.uid, START + i * H, increase=v) for i, v in enumerate(found) if v is not None
        ]
        for record, found in amounts
    }
    assignment = assign(records)
    view = balance_view(
        assignment,
        rows,
        START,
        START + hours * H,
        "day",
        calendar=CAL if located else None,
        zone=BERLIN,
    )
    return view, assignment


def hints(amounts, *, located=True, hours=4):
    view, assignment = view_and_plant(amounts, located=located, hours=hours)
    return hints_of(view, assignment, located=located)


def codes(amounts, **options):
    return [h.code for h in hints(amounts, **options)]


def fine(total):
    """A meter with fine steps."""
    part = Decimal(str(total)) / 4
    return [part] * 4


def test_nothing_to_say():
    amounts = [(PV, fine("8.42")), (IMPORT, fine("3.3")), (EXPORT, fine("5.1"))]
    assert hints(amounts) == []


def test_export_far_above_the_production():
    second = entity("pvz", "export", "grid_export", kind="counter")
    found = hints(
        [
            (PV, fine("94.4")),
            (IMPORT, [300, 300, 300, 153]),
            (EXPORT, [20, 20, 5, 1]),
            (second, [40, 40, 8, 1]),
        ]
    )
    assert found == [
        Hint("export_exceeds", {"export": "135", "available": "94.4", "tolerance": "3.1"})
    ]
    assert not plausible(found)


def test_a_meter_of_whole_kwh_may_be_one_ahead():
    found = hints([(PV, fine("2.66")), (IMPORT, fine("1.3")), (EXPORT, [1, 1, 1, 0])])
    assert [h.code for h in found] == ["coarse_meter"]
    assert plausible(found)


def test_a_fine_meter_may_not():
    amounts = [(PV, fine("2.66")), (IMPORT, fine("9.3")), (EXPORT, fine("3.0"))]
    assert codes(amounts) == ["export_exceeds"]


def test_a_battery_explains_the_export():
    amounts = [
        (PV, fine("5.2")),
        (IMPORT, fine("0.4")),
        (EXPORT, fine("7.1")),
        (DISCHARGE, fine("3.1")),
    ]
    assert codes(amounts) == []


@pytest.mark.parametrize(
    ("bought", "sold", "expected"),
    [
        ("0.2", [1, 1, 1, 1], ["export_exceeds", "coarse_meter"]),
        ("0.2", [1, 1, 1, 0], ["coarse_meter"]),
    ],
)
def test_a_calculated_consumption_below_zero_is_named_once(bought, sold, expected):
    # production 2.3: a consumption of -1.5 and of -0.5 with a tolerance of 1
    assert codes([(PV, fine("2.3")), (IMPORT, fine(bought)), (EXPORT, sold)]) == expected


def test_a_negative_consumption_without_too_much_export():
    charge = entity("bat", "in", "battery_charge", kind="counter")
    amounts = [
        (PV, fine("5.2")),
        (IMPORT, fine("0.1")),
        (EXPORT, fine("4.1")),
        (charge, fine("4.2")),
    ]
    found = hints(amounts)
    assert found == [Hint("negative_house", {"house": "-3", "tolerance": "0.1"})]
    assert not plausible(found)


def test_a_coarse_meter_is_no_topic_when_the_amounts_are_large():
    amounts = [(PV, fine("94.4")), (IMPORT, [20, 10, 5, 5]), (EXPORT, [20, 20, 5, 1])]
    assert codes(amounts) == []


def test_missing_roles_come_alone():
    amounts = [(PV, fine("5.5")), (IMPORT, fine("1.1"))]
    assert hints(amounts) == [Hint("missing_role", {"quantity": "grid_export"})]


def test_without_a_place_the_nights_look_like_gaps():
    amounts = [(PV, [None, None, 1.5, 1.5]), (IMPORT, fine("3.3")), (EXPORT, fine("1.1"))]
    assert codes(amounts, located=False) == ["location_missing"]
    assert hints(amounts) == [Hint("missing_hours", {"hours": "2"})]


def test_gaps_of_another_meter_count_without_a_place_too():
    amounts = [(PV, fine("5.5")), (IMPORT, [1.5, 1.5, 1.5, None]), (EXPORT, fine("1.1"))]
    assert codes(amounts, located=False) == ["missing_hours"]


def test_no_full_hour_only_names_missing_roles():
    assert codes([(PV, []), (IMPORT, []), (EXPORT, [])], hours=0) == []
    assert codes([(PV, [])], hours=0) == ["missing_role", "missing_role"]


def test_production_and_export_are_compared_in_the_same_hours():
    # two hours of production are missing: 5 kWh in the other two, of which 4 were sold
    amounts = [(PV, [2.5, 2.5, None, None]), (IMPORT, fine("1.1")), (EXPORT, fine("8.4"))]
    assert codes(amounts) == ["missing_hours"]


def test_an_inverter_that_sleeps_at_night_is_no_topic():
    midnight = WINDOWS["day"][0]
    records = [PV, IMPORT, EXPORT]
    rows = {
        PV.uid: [row(PV.uid, midnight + i * H, increase="1.1") for i in (-4, *range(6, 21))],
        IMPORT.uid: [row(IMPORT.uid, midnight + i * H, increase="0.3") for i in range(24)],
        EXPORT.uid: [row(EXPORT.uid, midnight + i * H, increase="0.21") for i in range(24)],
    }
    assignment = assign(records)
    view = balance_view(
        assignment, rows, midnight, midnight + 24 * H, "day", calendar=CAL, zone=BERLIN
    )
    assert hints_of(view, assignment, located=True) == []


def test_a_time_before_the_meter_is_no_missing_role():
    records = [PV, IMPORT, EXPORT]
    rows = {PV.uid: [row(PV.uid, START + i * H, increase="1.1") for i in range(4)]}
    spans = {PV.uid: (START, START + 3 * H), **{r.uid: (START + 99 * H,) * 2 for r in records[1:]}}
    assignment = assign(records)
    view = balance_view(
        assignment, rows, START, START + 4 * H, "day", calendar=CAL, zone=BERLIN, spans=spans
    )
    assert hints_of(view, assignment, located=True) == [
        Hint("not_measured_then", {"quantity": "grid_import"}),
        Hint("not_measured_then", {"quantity": "grid_export"}),
    ]


def test_a_dark_day_with_a_coarse_meter_needs_no_hint():
    assert codes([(PV, [0] * 4), (IMPORT, [9, 8, 8, 9]), (EXPORT, [0] * 4)]) == []
