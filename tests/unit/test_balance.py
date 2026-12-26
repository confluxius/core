"""The energy balance: assignment by role, energy per hour from the hourly statistics,
periods in local time, house consumption, key figures and coverage."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from confluxius.core.balance import assign, balance_periods
from confluxius.core.registry import EntityRecord
from confluxius.core.statistics import StatRow
from confluxius.core.suncalendar import SunCalendar
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType

BERLIN = ZoneInfo("Europe/Berlin")
CAL = SunCalendar(50.0, 8.0, 0.0, "Europe/Berlin")
H = 3600


def entity(device, point, role, *, kind="power", unit=None, rank=1, sign="none"):
    counter = kind == "counter"
    description = EntityDescription(
        point=point,
        name=point,
        entity_type=EntityType.SENSOR,
        measurement_class="energy" if counter else "power",
        unit=unit or ("kWh" if counter else "W"),
        value_behavior="total_increasing" if counter else "measurement",
        role=role,
        sign_convention=sign,
        source_rank=rank,
    )
    return EntityRecord(
        uid=f"{device}:{point}",
        device_uid=device,
        entity_id=f"sensor.{device}_{point}",
        description=description,
    )


def row(uid, start, *, increase=None, positive=None, negative=None, offset=7200, valid=H):
    """An hourly row; the offset is summer time in Berlin."""
    return StatRow(
        entity_uid=uid,
        period_start=start,
        utc_offset_seconds=offset,
        valid_ms=valid * 1000,
        mean=None,
        minimum=None,
        maximum=None,
        increase=None if increase is None else Decimal(str(increase)),
        energy_positive=None if positive is None else Decimal(str(positive)),
        energy_negative=None if negative is None else Decimal(str(negative)),
    )


def ts(*args):
    return int(datetime(*args, tzinfo=UTC).timestamp())


NOON = ts(2026, 6, 21, 10)  # 12:00 local in summer


def grid_meters():
    return [
        entity("meter", "import", "grid_import", kind="counter"),
        entity("meter", "export", "grid_export", kind="counter"),
    ]


def rows_for(records, hours, start=NOON, **values):
    """One row per hour for each record; `values[uid]` is the field dict of every row."""
    found = {}
    for record in records:
        fields = values.get(record.uid, {})
        found[record.uid] = [row(record.uid, start + i * H, **fields) for i in range(hours)]
    return found


def one_hour(records, values, start=NOON, calendar=CAL):
    rows = {r.uid: [row(r.uid, start, **values.get(r.uid, {}))] for r in records}
    [period] = balance_periods(
        assign(records), rows, start, start + H, "hour", calendar=calendar, zone=BERLIN
    )
    return period


def test_two_inverters_are_summed():
    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("sgi2", "ac_power", "pv_production"),
        *grid_meters(),
    ]
    period = one_hour(
        records,
        {
            "sgi1:ac_power": {"positive": 1500},
            "sgi2:ac_power": {"positive": 500},
            "meter:import": {"increase": "0.2"},
            "meter:export": {"increase": "1.0"},
        },
    )
    assert period.values["pv_production"].value_kwh == Decimal("2.0")
    assert period.values["pv_production"].status == "complete"


def test_a_device_with_power_and_counter_of_one_quantity_counts_once():
    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("sgi1", "yield", "pv_production", kind="counter"),
        *grid_meters(),
    ]
    assignment = assign(records)
    assert [s.entity_uid for s in assignment.sources["pv_production"]] == ["sgi1:yield"]
    period = one_hour(
        records,
        {
            "sgi1:ac_power": {"positive": 2000},
            "sgi1:yield": {"increase": "1.9"},
            "meter:import": {"increase": 0},
            "meter:export": {"increase": 0},
        },
    )
    assert period.values["pv_production"].value_kwh == Decimal("1.9")


def test_a_better_rank_wins_over_the_counter():
    records = [
        entity("sgi1", "ac_power", "pv_production", rank=1),
        entity("sgi1", "yield", "pv_production", kind="counter", rank=2),
    ]
    assert [s.entity_uid for s in assign(records).sources["pv_production"]] == ["sgi1:ac_power"]


def test_grid_power_gives_import_and_export_from_the_two_directions():
    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("meter", "power", "grid_power", sign="positive_import"),
    ]
    period = one_hour(
        records,
        {"sgi1:ac_power": {"positive": 1000}, "meter:power": {"positive": 400, "negative": 300}},
    )
    assert period.values["grid_import"].value_kwh == Decimal("0.4")
    assert period.values["grid_export"].value_kwh == Decimal("0.3")
    assert period.values["house_consumption"].value_kwh == Decimal("1.1")


def test_a_device_with_grid_power_and_counters_gives_each_direction_once():
    records = [
        entity("meter", "power", "grid_power", sign="positive_import"),
        *grid_meters(),
    ]
    sources = assign(records).sources
    assert [s.entity_uid for s in sources["grid_import"]] == ["meter:import"]
    assert [s.entity_uid for s in sources["grid_export"]] == ["meter:export"]


def test_units_are_converted_to_kwh():
    records = [
        entity("sgi1", "ac_power", "pv_production", unit="kW"),
        entity("meter", "import", "grid_import", kind="counter", unit="Wh"),
        entity("meter", "export", "grid_export", kind="counter"),
    ]
    period = one_hour(
        records,
        {
            "sgi1:ac_power": {"positive": "1.5"},
            "meter:import": {"increase": 250},
            "meter:export": {"increase": "0.5"},
        },
    )
    values = period.values
    assert values["pv_production"].value_kwh == Decimal("1.5")
    assert values["grid_import"].value_kwh == Decimal("0.25")


def test_house_consumption_calculated_or_measured():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    values = {
        "sgi1:ac_power": {"positive": 3000},
        "meter:import": {"increase": "0.5"},
        "meter:export": {"increase": "2.0"},
    }
    house = one_hour(records, values).values["house_consumption"]
    assert (house.value_kwh, house.origin) == (Decimal("1.5"), "calculated")
    records.append(entity("house", "power", "house_consumption"))
    values["house:power"] = {"positive": 1600}
    house = one_hour(records, values).values["house_consumption"]
    assert (house.value_kwh, house.origin) == (Decimal("1.6"), "measured")


def test_key_figures():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    period = one_hour(
        records,
        {
            "sgi1:ac_power": {"positive": 4000},
            "meter:import": {"increase": 1},
            "meter:export": {"increase": 3},
        },
    )
    # own use 1 kWh of 4 produced; house 4 + 1 - 3 = 2, from the grid 1 -> autarky 0.5
    assert period.kpis["self_consumption"].value == Decimal(1)
    assert period.kpis["self_consumption_rate"].value == Decimal("0.25")
    assert period.kpis["autarky"].value == Decimal("0.5")


def metered(production, bought, sold, *, charge=None, discharge=None):
    """The key figures of one hour in kWh, with a battery if one of its values is given."""
    records = [
        entity("sgi1", "energy", "pv_production", kind="counter"),
        *grid_meters(),
    ]
    values = {
        "sgi1:energy": {"increase": production},
        "meter:import": {"increase": bought},
        "meter:export": {"increase": sold},
    }
    for point, amount in (("battery_charge", charge), ("battery_discharge", discharge)):
        if amount is not None:
            records.append(entity("battery", point, point, kind="counter"))
            values[f"battery:{point}"] = {"increase": amount}
    return one_hour(records, values).kpis


def test_a_negative_house_consumption_has_no_autarky():
    # coarse counters: 0 + 0.02 - 0.05 leaves the house with less than nothing
    autarky = metered(0, "0.02", "0.05")["autarky"]
    assert (autarky.value, autarky.reason) == (None, "no_consumption")


def test_autarky_is_zero_when_the_grid_also_charges_the_battery():
    autarky = metered(0, 3, 0, charge=2, discharge=0)["autarky"]
    assert (autarky.value, autarky.reason) == (Decimal(0), None)


def test_own_use_is_zero_when_the_battery_feeds_the_grid():
    kpis = metered(1, 0, 3, charge=0, discharge="2.5")
    assert kpis["self_consumption"].value == Decimal(0)
    assert kpis["self_consumption_rate"].value == Decimal(0)


def test_no_production_has_no_rate():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    period = one_hour(
        records,
        {
            "sgi1:ac_power": {"positive": 0},
            "meter:import": {"increase": 1},
            "meter:export": {"increase": 0},
        },
    )
    rate = period.kpis["self_consumption_rate"]
    assert (rate.value, rate.reason) == (None, "no_production")


def test_missing_roles_make_the_balance_incomplete():
    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("meter", "import", "grid_import", kind="counter"),
    ]
    assignment = assign(records)
    assert assignment.missing == ["grid_export"]
    period = one_hour(
        records, {"sgi1:ac_power": {"positive": 1000}, "meter:import": {"increase": 1}}
    )
    assert period.complete is False
    assert period.values["grid_export"].status == "not_assigned"
    assert period.values["house_consumption"].status == "not_computable"
    assert period.values["battery_charge"].status == "not_assigned"
    assert period.values["pv_production"].status == "complete"


def test_without_a_battery_the_balance_is_complete():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    period = one_hour(
        records,
        {
            "sgi1:ac_power": {"positive": 1000},
            "meter:import": {"increase": 0},
            "meter:export": {"increase": 0},
        },
    )
    assert period.complete is True


def test_thirty_days_with_gaps():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    start = ts(2026, 5, 31, 22)  # 00:00 local on 1 June
    hours = 30 * 24
    rows = rows_for(
        records,
        hours,
        start,
        **{
            "sgi1:ac_power": {"positive": 100},
            "meter:import": {"increase": "0.1"},
            "meter:export": {"increase": "0.05"},
        },
    )
    gap = {start + (5 * 24 + h) * H for h in range(3)}  # 3 h on 6 June, 00:00 to 03:00 local
    rows["meter:import"] = [r for r in rows["meter:import"] if r.period_start not in gap]
    days = balance_periods(
        assign(records), rows, start, start + hours * H, "day", calendar=CAL, zone=BERLIN
    )
    assert [d.start for d in days][:2] == ["2026-06-01", "2026-06-02"]
    assert len(days) == 30
    full = days[0].values["grid_import"]
    assert (full.value_kwh, full.status, full.missing_hours) == (Decimal("2.4"), "complete", 0)
    sixth = days[5].values["grid_import"]
    assert (sixth.value_kwh, sixth.status, sixth.missing_hours) == (Decimal("2.1"), "partial", 3)
    assert sixth.first_missing == [
        "2026-06-05T22:00:00Z",
        "2026-06-05T23:00:00Z",
        "2026-06-06T00:00:00Z",
    ]
    assert sixth.catch_up_hours == ["2026-06-06T01:00:00Z"]
    assert days[5].complete is False and days[6].complete is True
    assert days[0].values["pv_production"].value_kwh == Decimal("2.4")


def test_a_silent_inverter_at_night_is_no_gap_with_a_place():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    start = ts(2026, 6, 20, 22)  # 00:00 local on 21 June
    rows = rows_for(
        records,
        24,
        start,
        **{"meter:import": {"increase": "0.1"}, "meter:export": {"increase": 0}},
    )
    rows["sgi1:ac_power"] = [
        row("sgi1:ac_power", start + h * H, positive=500) for h in range(8, 20)
    ]  # 08:00 to 20:00 local; the sun is up from 05:18 to 21:40
    [day] = balance_periods(
        assign(records), rows, start, start + 24 * H, "day", calendar=CAL, zone=BERLIN
    )
    pv = day.values["pv_production"]
    # within an hour of sunrise and sunset an inverter may sleep: only 07:00 is a gap
    assert (pv.missing_hours, pv.reason) == (1, None)
    [day] = balance_periods(
        assign(records), rows, start, start + 24 * H, "day", calendar=None, zone=BERLIN
    )
    pv = day.values["pv_production"]
    assert (pv.missing_hours, pv.reason) == (12, "location_missing")


def test_a_day_with_the_clock_change_has_25_hours():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    start = ts(2026, 10, 24, 22)  # 00:00 CEST on 25 October
    offsets = [7200 if h < 3 else 3600 for h in range(25)]
    rows = {
        record.uid: [
            row(record.uid, start + h * H, increase=1, positive=0, offset=offsets[h])
            for h in range(25)
        ]
        for record in records
    }
    days = balance_periods(
        assign(records), rows, start, start + 25 * H, "day", calendar=CAL, zone=BERLIN
    )
    assert [(d.start, d.hours) for d in days] == [("2026-10-25", 25)]
    assert days[0].values["grid_import"].value_kwh == Decimal(25)


def state(uid, value, quality="valid"):
    from confluxius.core.state import State
    from confluxius.plugin_api import Quality

    at = datetime(2026, 6, 21, 10, tzinfo=UTC)
    number = None if value is None else Decimal(str(value))
    return State(
        entity_uid=uid, value=number, measured_at=at, received_at=at, quality=Quality(quality)
    )


def now(records, states):
    from confluxius.core.balance import balance_now

    return balance_now(assign(records), {s.entity_uid: s for s in states})


def test_momentary_powers_are_summed_and_grid_power_split():
    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("sgi2", "ac_power", "pv_production", unit="kW"),
        entity("meter", "power", "grid_power", sign="positive_import"),
    ]
    result = now(
        records,
        [state("sgi1:ac_power", 1500), state("sgi2:ac_power", "0.5"), state("meter:power", -500)],
    )
    values = result.values
    assert values["pv_production"].watts == Decimal(2000)
    assert (values["grid_import"].watts, values["grid_export"].watts) == (0, Decimal(500))
    house = values["house_consumption"]
    assert (house.watts, house.origin, house.status) == (Decimal(1500), "calculated", "valid")
    assert values["battery_charge"].status == "not_assigned"
    assert result.complete is True


def test_a_quantity_with_counters_only_is_not_available_now():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    result = now(records, [state("sgi1:ac_power", 800)])
    assert result.values["grid_import"].status == "not_available"
    assert result.values["house_consumption"].status == "not_computable"
    assert result.complete is False


def test_the_power_of_a_device_counts_now_even_if_its_counter_counts_for_energy():
    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("sgi1", "yield", "pv_production", kind="counter"),
    ]
    result = now(records, [state("sgi1:ac_power", 700)])
    assert result.values["pv_production"].watts == Decimal(700)


def test_an_assigned_entity_without_a_valid_state_makes_it_not_computable():
    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("sgi2", "ac_power", "pv_production"),
    ]
    result = now(
        records, [state("sgi1:ac_power", 800), state("sgi2:ac_power", None, "unavailable")]
    )
    pv = result.values["pv_production"]
    assert (pv.watts, pv.status) == (None, "not_computable")
    result = now(records, [state("sgi1:ac_power", 800)])
    assert result.values["pv_production"].status == "not_computable"


def test_energy_is_rounded_to_microwatt_hours_and_huge_values_do_not_raise():
    records = [entity("sgi1", "ac_power", "pv_production"), *grid_meters()]
    period = one_hour(
        records,
        {
            "sgi1:ac_power": {"positive": "999.9999999999999999999999997"},
            "meter:import": {"increase": "1E+30"},
            "meter:export": {"increase": 0},
        },
    )
    assert period.values["pv_production"].value_kwh == Decimal("1.000000000")
    assert period.values["grid_import"].value_kwh == Decimal("1E+30")


def test_assignment_findings_and_power_sources():
    from dataclasses import replace

    from confluxius.core.balance import AssignmentFinding

    records = [
        entity("sgi1", "ac_power", "pv_production"),
        entity("sgi1", "grid", "grid_power", sign="consumer"),
        entity("sgi1", "pv_energy", "pv_production", kind="counter"),
        entity("odd", "apparent", "pv_production", unit="VA"),
        entity("m1", "import", "grid_import", kind="counter"),
        entity("m1", "import_power", "grid_import", rank=2),
        replace(entity("gone", "p", "pv_production"), orphaned=True),
        entity("x", "unrelated", "none"),
    ]
    assignment = assign(records)
    assert assignment.findings == [
        AssignmentFinding("unit_unconvertible", "odd:apparent", "odd", "VA", "sensor.odd_apparent"),
        AssignmentFinding(
            "possible_double_count",
            "sgi1:pv_energy",
            "sgi1",
            "grid_import,grid_export",
            "sensor.sgi1_pv_energy",
        ),
    ]
    assert {q: [s.entity_uid for s in found] for q, found in assignment.sources.items()} == {
        "pv_production": ["sgi1:pv_energy"],
        "grid_import": ["m1:import", "sgi1:grid"],
        "grid_export": ["sgi1:grid"],
        "battery_charge": [],
        "battery_discharge": [],
        "house_consumption": [],
    }
    assert {
        q: {device: s.entity_uid for device, s in found.items()}
        for q, found in assignment.power.items()
    } == {
        "pv_production": {"sgi1": "sgi1:ac_power"},
        "grid_import": {"m1": "m1:import_power", "sgi1": "sgi1:grid"},
        "grid_export": {"sgi1": "sgi1:grid"},
        "battery_charge": {},
        "battery_discharge": {},
        "house_consumption": {},
    }
    assert assignment.missing == []
    assert [s.field for s in assignment.sources["grid_export"]] == ["energy_negative"]


# -- devices that came or went: the past stays as it was ------------------------------------

LATER = NOON + 24 * H


def history(records, rows, spans, start=NOON, hours=24):
    [period] = balance_periods(
        assign(records, history=True),
        rows,
        start,
        start + hours * H,
        "year",
        calendar=None,
        zone=BERLIN,
        spans=spans,
    )
    return period


def plant(*inverters):
    """Two days: 1 kWh per hour from every counter that has rows then."""
    records = [*inverters, *grid_meters()]
    rows = rows_for(records, 48, **{r.uid: {"increase": 1} for r in records})
    return records, rows


def spans_of(rows):
    return {uid: (r[0].period_start, r[-1].period_start) for uid, r in rows.items() if r}


def inverter(name, **changes):
    return replace(entity(name, "energy", "pv_production", kind="counter"), **changes)


def test_a_removed_device_stays_in_the_days_it_measured():
    records, rows = plant(inverter("sgi1"), inverter("sgi2", orphaned=True))
    rows["sgi2:energy"] = rows["sgi2:energy"][:24]
    first = history(records, rows, spans_of(rows))
    second = history(records, rows, spans_of(rows), LATER)
    assert (first.values["pv_production"].value_kwh, first.complete) == (Decimal(48), True)
    assert (second.values["pv_production"].value_kwh, second.complete) == (Decimal(24), True)
    assert first.entities["pv_production"] == ["sensor.sgi1_energy", "sensor.sgi2_energy"]
    assert second.entities["pv_production"] == ["sensor.sgi1_energy"]


def test_a_new_device_is_no_gap_in_the_days_before_it():
    records, rows = plant(inverter("sgi1"), inverter("sgi2"))
    rows["sgi2:energy"] = rows["sgi2:energy"][30:]
    first = history(records, rows, spans_of(rows))
    second = history(records, rows, spans_of(rows), LATER)
    assert (first.values["pv_production"].value_kwh, first.complete) == (Decimal(24), True)
    assert (second.values["pv_production"].value_kwh, second.complete) == (Decimal(42), True)
    assert first.values["pv_production"].valid_share == 1


def test_a_silent_device_is_still_a_gap():
    records, rows = plant(inverter("sgi1"), inverter("sgi2"))
    rows["sgi2:energy"] = rows["sgi2:energy"][:30]
    second = history(records, rows, spans_of(rows), LATER)
    assert second.values["pv_production"].missing_hours == 18


def test_a_battery_added_later_leaves_the_days_before_it_alone():
    battery = entity("battery", "in", "battery_charge", kind="counter")
    records, rows = plant(inverter("sgi1"), battery)
    rows["battery:in"] = rows["battery:in"][24:]
    first = history(records, rows, spans_of(rows))
    assert first.values["battery_charge"].status == "not_assigned"
    assert first.values["house_consumption"].value_kwh == Decimal(24)
    assert first.complete is True


def test_a_removed_grid_meter_without_a_successor_is_missing():
    records, rows = plant(inverter("sgi1"))
    records = [replace(r, orphaned=r.device_uid == "meter") for r in records]
    for uid in ("meter:import", "meter:export"):
        rows[uid] = rows[uid][:24]
    second = history(records, rows, spans_of(rows), LATER)
    assert second.values["grid_import"].status == "not_assigned"
    assert second.values["house_consumption"].status == "not_computable"
    assert second.complete is False


def test_the_house_is_calculated_for_the_days_before_its_own_meter():
    records, rows = plant(
        inverter("sgi1"), entity("house", "e", "house_consumption", kind="counter")
    )
    rows["house:e"] = rows["house:e"][24:]
    first = history(records, rows, spans_of(rows)).values["house_consumption"]
    second = history(records, rows, spans_of(rows), LATER).values["house_consumption"]
    assert (first.origin, first.value_kwh) == ("calculated", Decimal(24))
    assert second.origin == "measured"


def test_a_point_that_replaces_another_of_its_device_does_not_hide_the_time_before():
    old = inverter("sgi1", orphaned=True)
    records, rows = plant(old, entity("sgi1", "ac_power", "pv_production"))
    rows["sgi1:ac_power"] = [row("sgi1:ac_power", LATER + i * H, positive=1000) for i in range(24)]
    first = history(records, rows, spans_of(rows))
    second = history(records, rows, spans_of(rows), LATER)
    assert first.values["pv_production"].missing_hours == 24
    assert second.values["pv_production"].value_kwh == Decimal(24)


def test_only_the_history_knows_removed_entities():
    gone = inverter("sgi2", orphaned=True)
    assert assign([gone]).sources["pv_production"] == []
    assert len(assign([gone], history=True).sources["pv_production"]) == 1
