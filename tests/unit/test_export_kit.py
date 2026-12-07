from datetime import UTC, datetime
from decimal import Decimal

from confluxius.plugin_api import Quality, StateView
from confluxius.plugin_api.export import (
    SELECTION_SCHEMA,
    Backoff,
    LatestPending,
    Selection,
)
from confluxius.plugin_api.schema import validate

AT = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def view(entity_id="sensor.a", value=1, *, integration="dev1", device_key="SN1", uid=None):
    return StateView(
        entity_uid=uid or f"uid:{entity_id}",
        entity_id=entity_id,
        value=Decimal(value),
        measured_at=AT,
        quality=Quality.VALID,
        unit="W",
        integration=integration,
        device_key=device_key,
    )


def selection(include=None, exclude=None):
    inc, _ = validate(SELECTION_SCHEMA, include or {})
    exc, _ = validate(SELECTION_SCHEMA, exclude or {})
    return Selection.from_settings(inc, exc)


def test_schema_defaults_are_empty_lists():
    values, issues = validate(SELECTION_SCHEMA, {})
    assert issues == []
    assert values == {"integrations": [], "devices": [], "entities": []}


def test_without_rules_everything_is_selected():
    assert selection().selects(view())


def test_exclude_integration_device_and_pattern():
    chosen = selection(
        exclude={
            "integrations": ["bus_load"],
            "devices": ["shelly1/abc"],
            "entities": ["sensor.*_temperature_2", "sensor.sgi_b_?ower"],
        }
    )
    assert not chosen.selects(view(integration="bus_load"))
    assert chosen.selects(view(integration="bus_load2"))
    assert not chosen.selects(view(integration="shelly1", device_key="abc"))
    assert chosen.selects(view(integration="shelly1", device_key="abd"))
    assert not chosen.selects(view("sensor.room_temperature_2"))
    assert chosen.selects(view("sensor.room_temperature_3"))
    assert not chosen.selects(view("sensor.sgi_b_power"))
    assert chosen.selects(view("sensor.sgi_b_reactive_power"))


def test_patterns_are_case_sensitive():
    assert selection(exclude={"entities": ["sensor.A*"]}).selects(view("sensor.a1"))


def test_include_limits_and_exclude_wins():
    chosen = selection(
        include={"devices": ["sgi/SN1"], "entities": ["sensor.meter_*"]},
        exclude={"entities": ["sensor.meter_temp"]},
    )
    assert chosen.selects(view("sensor.sgi_power", integration="sgi", device_key="SN1"))
    assert chosen.selects(view("sensor.meter_energy", integration="m", device_key="X"))
    assert not chosen.selects(view("sensor.meter_temp", integration="m", device_key="X"))
    assert not chosen.selects(view("sensor.other", integration="sgi", device_key="SN2"))
    only_exclude = selection(exclude={"entities": ["sensor.meter_temp"]})
    assert only_exclude.selects(view("sensor.other"))
    assert not only_exclude.selects(view("sensor.meter_temp"))


def test_include_by_integration():
    chosen = selection(include={"integrations": ["sgi"]})
    assert chosen.selects(view(integration="sgi"))
    assert not chosen.selects(view(integration="meter"))


def test_unknown_owner_is_held_back_only_with_owner_rules():
    unknown = view(integration="")
    assert not selection(exclude={"integrations": ["x"]}).selects(unknown)
    assert not selection(exclude={"devices": ["x/1"]}).selects(unknown)
    assert not selection(include={"devices": ["x/1"]}).selects(unknown)
    assert selection(exclude={"entities": ["sensor.zzz"]}).selects(unknown)
    assert selection(include={"entities": ["sensor.*"]}).selects(unknown)
    assert selection().selects(unknown)


def test_ten_thousand_values_for_ten_entities_leave_ten():
    pending = LatestPending()
    replaced = 0
    for index in range(10_000):
        replaced += pending.put(view(f"sensor.e{index % 10}", index))
    assert len(pending) == 10
    assert replaced == 9_990
    latest = {}
    while (item := pending.take()) is not None:
        latest[item.entity_id] = item.value
    assert latest == {f"sensor.e{n}": Decimal(9_990 + n) for n in range(10)}


def test_order_is_first_arrival():
    pending = LatestPending()
    pending.put(view("sensor.a", 1))
    pending.put(view("sensor.b", 1))
    pending.put(view("sensor.a", 2))  # replaced, keeps its place
    assert [pending.take().entity_id, pending.take().entity_id] == ["sensor.a", "sensor.b"]
    assert pending.take() is None


def test_put_back_goes_first_and_does_not_override_a_newer_value():
    pending = LatestPending()
    pending.put(view("sensor.a", 1))
    pending.put(view("sensor.b", 1))
    taken = pending.take()
    pending.put_back(taken)
    assert pending.take().entity_id == "sensor.a"
    pending.put(view("sensor.a", 5))
    pending.put_back(view("sensor.a", 1))  # an older value of the same entity is dropped
    assert len(pending) == 2
    values = {}
    while (item := pending.take()) is not None:
        values[item.entity_id] = item.value
    assert values["sensor.a"] == Decimal(5)


def test_put_back_of_a_new_entity_goes_to_the_front():
    pending = LatestPending()
    pending.put(view("sensor.b", 1))
    pending.put_back(view("sensor.a", 1))
    assert pending.take().entity_id == "sensor.a"


def test_backoff_doubles_up_to_sixty():
    backoff = Backoff()
    assert [backoff.next() for _ in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]
    backoff.reset()
    assert backoff.next() == 1
