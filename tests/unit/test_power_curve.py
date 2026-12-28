"""The curve of a day: means of 15 minutes from the stored powers."""

from datetime import datetime

from test_balance import BERLIN, entity, grid_meters

from confluxius.core.balance import assign
from confluxius.core.power_curve import SLOT_MS, power_curve, slot_means

START = int(datetime(2026, 6, 21, 10, tzinfo=BERLIN).timestamp() * 1000)
MINUTE = 60_000
PV1, PV2 = entity("wr1", "ac", "pv_production"), entity("wr2", "ac", "pv_production", unit="kW")
GRID = entity("net", "p", "grid_power")


def at(minutes, value):
    return (START + int(minutes * MINUTE), None if value is None else float(value))


def every_minute(value, minutes=30):
    return [at(m, value) for m in range(minutes)]


def curve(records, points, minutes=30, night=None, **options):
    by_uid = {r.uid: p for r, p in zip(records, points, strict=True)}
    end = START + minutes * MINUTE
    return power_curve(assign(records), by_uid, START, end, night=night, **options)


def test_a_value_holds_until_the_next_one():
    points = [at(0, 100), at(5, 300), at(10, 200)]
    assert slot_means(points, START, START + SLOT_MS) == [200]


def test_a_value_before_the_window_reaches_into_it():
    points = [at(-1, 100), at(4, 400), at(8, None)]
    assert slot_means(points, START, START + SLOT_MS) == [250]


def test_less_than_half_a_slot_is_no_value():
    points = [at(0, 100), at(4, 100), at(7, None)]
    assert slot_means(points, START, START + SLOT_MS) == [None]
    points = [at(0, 100), at(4, 100), at(8, None)]
    assert slot_means(points, START, START + SLOT_MS) == [100]


def test_a_value_does_not_bridge_a_standstill():
    points = [*every_minute(100, 15), at(60, 100), at(64, 100)]
    assert slot_means(points, START, START + 5 * SLOT_MS) == [100, None, None, None, 100]


def test_the_devices_of_a_quantity_are_summed():
    found = curve([PV1, PV2], [every_minute(500), every_minute("1.2")])
    assert found == {"pv_production": [1700, 1700]}


def test_a_missing_device_leaves_a_gap_except_at_night():
    points = [every_minute(500), every_minute("1.2", 15)]
    assert curve([PV1, PV2], points) == {"pv_production": [1700, None]}
    assert curve([PV1, PV2], points, night=lambda hour: True) == {"pv_production": [1700, 500]}


def test_a_signed_grid_power_gives_both_directions():
    points = [at(0, -500), at(5, 100), at(10, 100)]
    found = curve([GRID], [points], minutes=15)
    assert found == {"grid_import": [67], "grid_export": [167]}


def test_a_meter_without_power_has_no_curve():
    records = [PV1, *grid_meters()]
    assert curve(records, [every_minute(500), [], []]) == {"pv_production": [500, 500]}


def test_a_device_with_a_counter_and_a_power_has_a_curve():
    counter = entity("wr1", "total", "pv_production", kind="counter")
    assert curve([counter, PV1], [[], every_minute(500)]) == {"pv_production": [500, 500]}


def test_the_consumption_follows_from_the_others():
    battery = entity("bat", "p", "battery_power")
    records = [PV1, GRID, battery]
    found = curve(records, [every_minute(2000), every_minute(-300), every_minute(700)])
    assert found["house_consumption"] == [1000, 1000]
    assert found["battery_charge"] == [700, 700]
    gap = curve(records, [every_minute(2000, 15), every_minute(-300), every_minute(700)])
    assert gap["house_consumption"] == [1000, None]


def test_a_measured_consumption_wins():
    house = entity("haus", "p", "house_consumption")
    found = curve([PV1, GRID, house], [every_minute(2000), every_minute(-300), every_minute(900)])
    assert found["house_consumption"] == [900, 900]


def test_no_consumption_without_the_battery_power():
    charge = entity("bat", "in", "battery_charge", kind="counter")
    found = curve([PV1, GRID, charge], [every_minute(2000), every_minute(-300), []])
    assert set(found) == {"pv_production", "grid_import", "grid_export"}


def test_a_quantity_left_out_takes_the_consumption_with_it():
    found = curve([PV1, GRID], [every_minute(2000), every_minute(1)], leave_out={"pv_production"})
    assert set(found) == {"grid_import", "grid_export"}


def test_a_day_with_the_clock_change_has_100_slots():
    start = int(datetime(2026, 10, 25, tzinfo=BERLIN).timestamp() * 1000)
    end = int(datetime(2026, 10, 26, tzinfo=BERLIN).timestamp() * 1000)
    assert len(slot_means([], start, end)) == 100
