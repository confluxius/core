"""What a damaged or unusual answer of a device must not turn into."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from confluxius.integrations.tasmota.catalog import RELAY_POINT, build, parse_info

FIXTURES = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "tasmota"


def _doc(**states: str) -> dict[str, Any]:
    document = json.loads((FIXTURES / "sonoff_basic_status0.json").read_text(encoding="utf-8"))
    document["StatusSTS"] = {k: v for k, v in document["StatusSTS"].items() if k != "POWER"}
    document["StatusSTS"].update(states)
    document["StatusSNS"] = {"Time": "2026-11-30T11:15:46"}
    return document


def _points(document: dict[str, Any]) -> set[str]:
    return {e.point for e in build(parse_info(document), document, 10.0).discovery.entities}


@pytest.mark.parametrize(
    "key",
    ["POWER0", "POWER01", "POWER33", "POWER100", "POWER١", "POWER-1", "POWERX", "power1"],
)
def test_a_relay_key_outside_1_to_32_is_no_relay(key: str) -> None:
    assert _points(_doc(**{key: "ON", "POWER1": "OFF"})) == {"relay_1"}


def test_relay_keys_up_to_32_are_taken() -> None:
    assert _points(_doc(POWER1="ON", POWER32="OFF")) == {"relay_1", "relay_32"}


@pytest.mark.parametrize("name", ["relay_0", "relay_01", "relay_33", "relay_١", "relay_"])
def test_the_relay_point_pattern_takes_only_real_channels(name: str) -> None:
    assert RELAY_POINT.fullmatch(name) is None
    assert RELAY_POINT.fullmatch("relay_1") and RELAY_POINT.fullmatch("relay_32")


def test_a_pressure_in_another_unit_than_hpa_is_left_out() -> None:
    document = _doc(POWER1="ON")
    document["StatusSNS"].update(
        {
            "BME280": {"Temperature": 21.5, "Pressure": 760.1},
            "PressureUnit": "mmHg",
            "TempUnit": "C",
        }
    )
    built = build(parse_info(document), document, 10.0)
    assert {e.point for e in built.discovery.entities} == {"relay_1", "bme280_temperature"}
    assert built.unknown == ("BME280",)


def test_a_temperature_in_another_unit_than_celsius_is_left_out() -> None:
    document = _doc(POWER1="ON")
    document["StatusSNS"].update({"DS18B20": {"Temperature": 295.0}, "TempUnit": "K"})
    assert _points(document) == {"relay_1"}
