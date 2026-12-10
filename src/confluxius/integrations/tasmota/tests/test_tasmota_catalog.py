from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from confluxius.core.processing.chain import evaluate_group
from confluxius.integrations.tasmota.catalog import (
    RELAY_POINT,
    Built,
    build,
    device_key,
    parse_info,
)
from confluxius.plugin_api import EntityType, OutputAction, OutputKind, Quality

ROOT = Path(__file__).resolve().parents[5]
FIXTURES = ROOT / "tests" / "fixtures" / "tasmota"
LOCALES = ROOT / "src" / "confluxius" / "integrations" / "tasmota" / "locales"
STATUS_11 = "/cm?cmnd=Status%2011"
STATUS_10 = "/cm?cmnd=Status%2010"


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _built(name: str, interval: float = 10.0, document: dict[str, Any] | None = None) -> Built:
    status0 = document if document is not None else _load(name)
    return build(parse_info(status0), status0, interval)


def _points(built: Built) -> set[str]:
    return {e.point for e in built.discovery.entities}


def _raw(built: Built, document: dict[str, Any]) -> dict[str, Any]:
    """What the reader hands over: the value at the path of every point that is in the answer."""
    found: dict[str, Any] = {}
    for point, address in built.profile.variants["http"].points.items():
        node: Any = document
        for key in str(address["path"]).split("."):
            node = node.get(key) if isinstance(node, dict) else None
        if node is not None:
            found[point] = node
    return found


def test_sonoff_basic_has_one_switch_and_one_temperature() -> None:
    built = _built("sonoff_basic_status0")
    assert _points(built) == {"relay_1", "ds18b20_temperature"}
    variant = built.profile.variants["http"]
    assert variant.addressing == "path"
    assert variant.points["relay_1"] == {"path": "StatusSTS.POWER", "request": STATUS_11}
    assert variant.points["ds18b20_temperature"] == {
        "path": "StatusSNS.DS18B20.Temperature",
        "request": STATUS_10,
    }
    document = {
        "StatusSTS": {"POWER": "ON"},
        "StatusSNS": {"DS18B20": {"Temperature": Decimal("22.9")}},
    }
    outcomes = evaluate_group(built.profile, variant, _raw(built, document), last_valid={})
    assert outcomes["relay_1"].quality is Quality.VALID
    assert outcomes["relay_1"].value is True
    assert outcomes["ds18b20_temperature"].value == Decimal("22.9")
    temperature = next(e for e in built.discovery.entities if e.point == "ds18b20_temperature")
    assert temperature.unit == "\N{DEGREE SIGN}C"
    assert temperature.measurement_class == "temperature"


def test_the_one_relay_is_written_with_limits_0_to_1() -> None:
    built = _built("sonoff_basic_status0")
    (write,) = built.discovery.write_points
    assert write.point == "relay_1" and write.output == "relay_1"
    assert (write.minimum, write.maximum, write.step) == (0, 1, 1)
    assert write.kind is OutputKind.SWITCH and write.action is OutputAction.STATE
    assert not any(e.entity_type is EntityType.BUTTON for e in built.discovery.entities)
    relay = next(e for e in built.discovery.entities if e.point == "relay_1")
    assert relay.entity_type is EntityType.SWITCH
    assert RELAY_POINT.fullmatch("relay_1") and not RELAY_POINT.fullmatch("ds18b20_temperature")


def test_four_relays_become_four_switches() -> None:
    built = _built("four_relays_status0")
    assert _points(built) == {"relay_1", "relay_2", "relay_3", "relay_4"}
    variant = built.profile.variants["http"]
    assert [variant.points[f"relay_{n}"]["path"] for n in (1, 2, 3, 4)] == [
        f"StatusSTS.POWER{n}" for n in (1, 2, 3, 4)
    ]
    assert sorted(w.point for w in built.discovery.write_points) == [
        "relay_1",
        "relay_2",
        "relay_3",
        "relay_4",
    ]


def test_two_sensors_keep_separate_points() -> None:
    built = _built("two_sensors_status0")
    units = {e.point: e.unit for e in built.discovery.entities if e.point != "relay_1"}
    degree = "\N{DEGREE SIGN}C"
    assert units == {
        "ds18b20_1_temperature": degree,
        "ds18b20_2_temperature": degree,
        "bme280_temperature": degree,
        "bme280_humidity": "%",
        "bme280_pressure": "hPa",
    }
    variant = built.profile.variants["http"]
    assert variant.points["bme280_humidity"]["path"] == "StatusSNS.BME280.Humidity"
    names = {e.point: dict(e.name_params) for e in built.discovery.entities}
    assert names["ds18b20_2_temperature"] == {"sensor": "DS18B20-2"}


def test_fahrenheit_leaves_temperature_out() -> None:
    document = _load("two_sensors_status0")
    document["StatusSNS"]["TempUnit"] = "F"
    built = _built("", document=document)
    assert not any(point.endswith("_temperature") for point in _points(built))
    assert "bme280_humidity" in _points(built)
    assert set(built.unknown) == {"DS18B20-1", "DS18B20-2", "BME280"}


def test_non_numbers_are_no_sensor_values() -> None:
    document = _load("sonoff_basic_status0")
    document["StatusSNS"]["DS18B20"] = {"Temperature": None, "Humidity": True, "Pressure": "x"}
    built = _built("", document=document)
    assert _points(built) == {"relay_1"}


def test_device_identity_comes_from_the_mac() -> None:
    built = _built("sonoff_basic_status0")
    assert built.discovery.device_key == "AABBCCDDEEFF"
    assert device_key("aa:bb:cc:dd:ee:ff") == "AABBCCDDEEFF"
    assert device_key("") == ""


def test_parse_info_fields() -> None:
    info = parse_info(_load("sonoff_basic_status0"))
    assert info.mac == "AA:BB:CC:DD:EE:FF"
    assert info.firmware == "9.5.0"
    assert info.module == 4
    assert info.name == "Tasmota"
    built = _built("sonoff_basic_status0")
    assert built.discovery.model == "Module 4"
    assert built.discovery.manufacturer == "Tasmota"
    assert built.profile.key == "tasmota_module_4"


def test_read_groups_follow_the_targets() -> None:
    built = _built("sonoff_basic_status0", interval=5.0)
    groups = {g.name: g for g in built.discovery.read_groups}
    assert set(groups) == {"status", "sensors"}
    assert groups["status"].points == ("relay_1",)
    assert groups["sensors"].points == ("ds18b20_temperature",)
    assert all(g.interval_seconds == 5.0 for g in groups.values())


@pytest.mark.parametrize(
    "name", ["sonoff_basic_status0", "four_relays_status0", "two_sensors_status0"]
)
@pytest.mark.parametrize("language", ["de", "en"])
def test_texts_exist_in_both_languages(name: str, language: str) -> None:
    texts = json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))
    for entity in _built(name).discovery.entities:
        assert entity.name in texts


def _plug(energy: dict[str, Any]) -> dict[str, Any]:
    document = _load("sonoff_basic_status0")
    document["StatusSNS"]["ENERGY"] = energy
    return document


def test_the_energy_monitor_of_a_plug_gives_its_points() -> None:
    energy = {
        "TotalStartTime": "2026-01-01T00:00:00",
        "Total": 12.345,
        "Today": 0.5,
        "Power": 230,
        "Voltage": 229,
        "Current": 1.004,
    }
    document = _plug(energy)
    built = _built("plug", document=document)
    assert {"energy_power", "energy_voltage", "energy_current", "energy_total"} <= _points(built)
    entities = {e.point: e for e in built.discovery.entities}
    total = entities["energy_total"]
    assert (total.measurement_class, total.unit, total.value_behavior) == (
        "energy",
        "kWh",
        "total_increasing",
    )
    assert entities["energy_power"].unit == "W"
    assert built.unknown == ()
    variant = built.profile.variants["http"]
    assert variant.points["energy_total"] == {
        "path": "StatusSNS.ENERGY.Total",
        "request": STATUS_10,
    }
    sensors = next(g for g in built.discovery.read_groups if g.name == "sensors")
    assert "energy_power" in sensors.points
    outcomes = evaluate_group(built.profile, variant, _raw(built, document), last_valid={})
    assert outcomes["energy_total"].value == Decimal("12.345")
    assert outcomes["energy_power"].quality is Quality.VALID


def test_a_multi_phase_energy_monitor_keeps_only_its_single_numbers() -> None:
    built = _built(
        "plug", document=_plug({"Total": 3.0, "Power": [100, 200], "Voltage": [230, 231]})
    )
    points = _points(built)
    assert "energy_total" in points
    assert "energy_power" not in points and "energy_voltage" not in points


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_energy_texts_exist(language: str) -> None:
    texts = json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))
    built = _built("plug", document=_plug({"Total": 1.0, "Power": 1, "Voltage": 1, "Current": 1}))
    for entity in built.discovery.entities:
        assert entity.name in texts
