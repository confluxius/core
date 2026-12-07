"""The profile built from what a plant reports, and the values it gives."""

import json
from decimal import Decimal
from pathlib import Path

from confluxius.core.processing.chain import evaluate_group
from confluxius.integrations.fronius.answers import Flow, Inverter
from confluxius.integrations.fronius.catalog import build, learn, raws

LOCALES = Path(__file__).parents[1] / "locales"


def flow(mode="bidirectional", types=None, soc=None, **site):
    values = dict.fromkeys(
        ("grid_power", "house_power", "energy_day", "energy_year", "self_consumption", "autonomy")
    )
    values.update(
        pv_power=Decimal(900), battery_power=Decimal(0), energy_total=Decimal("7604385.5")
    )
    values.update({name: None if v is None else Decimal(v) for name, v in site.items()})
    return Flow(mode, values, {"1": 102} if types is None else types, soc or {})


def inverter(number="1", model="Fronius Primo 8.2-1", serial="29301000", status="Running"):
    return Inverter(number, model, serial, status)


def entities(plant):
    _profile, discovery = build(plant, "dach", 15)
    return {entity.point: entity for entity in discovery.entities}


def values(plant, current):
    profile, _discovery = build(plant, "dach", 15)
    outcomes = evaluate_group(
        profile, profile.variants["stream"], raws(plant, current), last_valid={}
    )
    return {
        name: outcome.value for name, outcome in outcomes.items() if name in raws(plant, current)
    }


def test_a_plant_without_meter_has_no_grid_house_or_battery():
    found = entities(learn(flow("produce-only"), (inverter(),), "", None))
    assert {"pv_power", "energy_total", "inverter_1_model", "inverter_1_serial"} <= set(found)
    assert not {"grid_power", "house_power", "battery_power", "autonomy"} & set(found)


def test_a_meter_adds_grid_house_and_the_shares():
    found = entities(learn(flow("meter"), None, "", None))
    assert (found["grid_power"].role, found["grid_power"].sign_convention) == (
        "grid_power",
        "positive_import",
    )
    assert found["house_power"].role == "none"
    assert {"self_consumption", "autonomy"} <= set(found)
    assert "battery_power" not in found


def test_a_battery_adds_its_power_and_charge():
    found = entities(learn(flow(soc={"1": Decimal(63)}), None, "", None))
    assert (found["battery_power"].role, found["battery_power"].sign_convention) == (
        "battery_power",
        "positive_charge",
    )
    assert found["inverter_1_soc"].unit == "%"


def test_the_roles_and_units_of_pv_and_energy():
    found = entities(learn(flow(), None, "", None))
    assert (found["pv_power"].role, found["pv_power"].unit) == ("pv_production", "W")
    assert (found["energy_total"].role, found["energy_total"].unit) == ("none", "kWh")


def test_the_values_come_out_with_the_energy_in_kwh():
    current = flow("meter", grid_power="-511.9")
    got = values(learn(current, (inverter(),), "", None), current)
    assert got["energy_total"] == Decimal("7604.3855")
    assert (got["pv_power"], got["grid_power"]) == (Decimal(900), Decimal("-511.9"))
    assert got["inverter_1_serial"] == "29301000"
    assert got["inverter_1_model"] == "Fronius Primo 8.2-1"
    assert "house_power" not in got  # no value, so nothing is handed on


def test_a_gen24_offers_day_and_year_only_once_it_tells_numbers():
    plant = learn(flow(types={"1": 1}), None, "", None)
    assert not {"energy_day", "energy_year"} & set(entities(plant))
    later = learn(flow(types={"1": 1}, energy_day=1000, energy_year=2000), None, "", plant)
    again = learn(flow(types={"1": 1}), None, "", later)
    assert {"energy_day", "energy_year"} <= set(entities(again))


def test_before_the_inverter_info_the_model_comes_from_the_power_flow():
    current = flow(types={"1": 1})
    plant = learn(current, None, "", None)
    found = entities(plant)
    assert "inverter_1_model" in found
    assert not {"inverter_1_serial", "inverter_1_status"} & set(found)
    assert raws(plant, current)["inverter_1_model"] == "GEN24"


def test_the_device_is_named_by_its_inverters():
    plant = learn(
        flow(types={"1": 102, "2": 102}),
        (inverter(), inverter("2", serial="2")),
        "3.14.1-10",
        None,
    )
    _profile, discovery = build(plant, "dach", 15)
    assert (discovery.device_key, discovery.manufacturer) == ("dach", "Fronius")
    assert discovery.model == "Fronius Primo 8.2-1"
    assert discovery.firmware == "3.14.1-10"
    assert discovery.push_interval_seconds == 15
    assert discovery.read_groups == ()


def test_a_gone_inverter_keeps_its_points_without_values():
    both = flow(types={"1": 102, "2": 99})
    first = learn(both, (inverter(), inverter("2", serial="2")), "3.1", None)
    one = flow(types={"1": 102})
    plant = learn(one, (inverter(),), "", first)
    assert "inverter_2_serial" in entities(plant)
    assert not [name for name in raws(plant, one) if name.startswith("inverter_2_")]
    assert plant.firmware == "3.1"  # once told, it is kept


def test_a_new_inverter_is_added_and_a_meter_once_seen_stays():
    first = learn(flow(), None, "", None)
    plant = learn(flow("produce-only", types={"1": 102, "3": 99}), None, "", first)
    assert {"inverter_3_model", "grid_power", "battery_power"} <= set(entities(plant))


def test_every_name_has_a_text_in_both_languages():
    full = learn(flow(soc={"1": Decimal(1)}, energy_day=1, energy_year=1), (inverter(),), "", None)
    names = {entity.name for entity in entities(full).values()}
    for language in ("de", "en"):
        texts = json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))
        assert names | {"name", "description"} <= set(texts), language


def test_a_datalogger_plant_offers_day_and_year_also_at_night():
    plant = learn(flow(types={"1": 102}), None, "", None)  # e.g. the first round after a restart
    assert {"energy_day", "energy_year"} <= set(entities(plant))
    asleep = learn(flow(types={}), (inverter(),), "", None)  # known from the inverter info alone
    assert {"energy_day", "energy_year"} <= set(entities(asleep))
