"""Discovery and state payloads for Home Assistant."""

import json
import re
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from confluxius.integrations.homeassistant_mqtt.format import (
    OFFLINE,
    Topics,
    classes,
    config_payload,
    described,
    ident,
    state_payload,
)
from confluxius.plugin_api import DeviceInfo, EntityInfo, Quality, StateView

AT = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
TOPICS = Topics("homeassistant", "confluxius/ha", "confluxius_ha1")
STATUS = ("confluxius/ha/status", "online", "offline")


def info(
    measurement_class="power",
    value_behavior="measurement",
    entity_type="sensor",
    unit="W",
    entity_id="sensor.sgi_1_ac_power",
    name="AC-Leistung",
    device=None,
):
    return EntityInfo(
        entity_uid="schueco_inverter:SN1:ac_power",
        entity_id=entity_id,
        name=name,
        entity_type=entity_type,
        measurement_class=measurement_class,
        unit=unit,
        value_behavior=value_behavior,
        device=device or DeviceInfo(uid="schueco_inverter:SN1", name="SGI 1"),
        integration="sgi_1",
        device_key="SN1",
    )


def state(value, quality=Quality.VALID):
    return StateView(
        entity_uid="u",
        entity_id="sensor.x",
        value=value,
        measured_at=AT,
        quality=quality,
    )


@pytest.mark.parametrize(
    ("cls", "behavior", "device_class", "state_class"),
    [
        ("power", "measurement", "power", "measurement"),
        ("energy", "total_increasing", "energy", "total_increasing"),
        ("energy", "total_resetting", "energy", "total_increasing"),
        ("energy", "measurement", "energy", None),
        ("voltage", "measurement", "voltage", "measurement"),
        ("current", "measurement", "current", "measurement"),
        ("frequency", "measurement", "frequency", "measurement"),
        ("temperature", "measurement", "temperature", "measurement"),
        ("battery_level", "measurement", "battery", "measurement"),
        ("price", "measurement", None, "measurement"),
        ("angle", "measurement", None, "measurement"),
        ("other", "total_increasing", None, "total_increasing"),
    ],
)
def test_classes_per_measurement_class_and_behavior(cls, behavior, device_class, state_class):
    units = {
        "power": "W",
        "energy": "kWh",
        "voltage": "V",
        "current": "A",
        "frequency": "Hz",
        "temperature": "°C",
        "battery_level": "%",
        "price": "ct/kWh",
        "angle": "°",
        "other": "Wh",
    }
    result = classes(info(cls, behavior, unit=units[cls]))
    assert result.get("device_class") == device_class
    assert result.get("state_class") == state_class
    assert result["unit_of_measurement"] == units[cls]


@pytest.mark.parametrize(
    ("cls", "unit"),
    [
        ("power", "W"),
        ("power", "kW"),
        ("energy", "Wh"),
        ("energy", "kWh"),
        ("voltage", "V"),
        ("current", "A"),
        ("frequency", "Hz"),
        ("temperature", "°C"),
        ("battery_level", "%"),
    ],
)
def test_every_catalog_unit_fits_its_device_class(cls, unit):
    assert "device_class" in classes(info(cls, unit=unit))


@pytest.mark.parametrize(
    ("cls", "unit"), [("power", "X"), ("energy", "MWh"), ("current", "mA"), ("power", None)]
)
def test_unit_that_does_not_fit_drops_the_device_class(cls, unit):
    result = classes(info(cls, "total_increasing" if cls == "energy" else "measurement", unit=unit))
    assert "device_class" not in result
    assert "state_class" in result


def test_number_gets_classes_like_a_sensor():
    assert classes(info(entity_type="number")) == {
        "device_class": "power",
        "state_class": "measurement",
        "unit_of_measurement": "W",
    }


@pytest.mark.parametrize("entity_type", ["text", "select", "switch"])
def test_text_select_and_switch_have_no_classes_and_no_unit(entity_type):
    assert classes(info(entity_type=entity_type)) == {}


def test_no_unit_no_unit_of_measurement():
    assert "unit_of_measurement" not in classes(info("other", unit=None))


def test_button_is_not_described():
    assert not described(info(entity_type="button"))
    assert described(info())


def test_ident_is_stable_safe_and_distinct():
    first = ident("a:b")
    assert ident("a:b") == first
    assert ident("a:b") != ident("a_b")
    for uid in ("schueco_inverter:SN%2F1:ac_power", "x" * 200, "ä:ö"):
        assert re.fullmatch(r"[a-zA-Z0-9_-]+", ident(uid))
        assert len(ident(uid)) <= 49


def test_topics():
    assert TOPICS.config("abc") == "homeassistant/sensor/confluxius_ha1/abc/config"
    assert TOPICS.state("abc") == "confluxius/ha/confluxius_ha1/abc"
    assert TOPICS.config_filter == "homeassistant/sensor/confluxius_ha1/+/config"
    assert TOPICS.object_of("homeassistant/sensor/confluxius_ha1/abc/config") == "abc"
    assert TOPICS.object_of("homeassistant/sensor/other_node/abc/config") is None
    assert TOPICS.object_of("homeassistant/sensor/confluxius_ha1/abc/state") is None


def test_config_payload():
    entity = info(
        "energy",
        "total_increasing",
        unit="kWh",
        name="Ertrag Süd",
        device=DeviceInfo(
            uid="schueco_inverter:SN1", name="SGI 1", manufacturer="Schüco", firmware="1.2"
        ),
    )
    raw = config_payload(entity, TOPICS, node_id="confluxius_ha1", status=STATUS, version="0.1.0")
    assert "Süd".encode() in raw  # UTF-8, not escaped
    data = json.loads(raw)
    object_id = ident(entity.entity_uid)
    state_topic = f"confluxius/ha/confluxius_ha1/{object_id}"
    assert data == {
        "name": "Ertrag Süd",
        "unique_id": f"confluxius_ha1_{object_id}",
        "state_topic": state_topic,
        "value_template": "{{ value_json.value }}",
        "availability": [
            {
                "topic": "confluxius/ha/status",
                "payload_available": "online",
                "payload_not_available": "offline",
            },
            {"topic": state_topic, "value_template": "{{ value_json.available }}"},
        ],
        "availability_mode": "all",
        "device": {
            "identifiers": [f"confluxius_ha1_{ident('schueco_inverter:SN1')}"],
            "name": "SGI 1",
            "manufacturer": "Schüco",
            "sw_version": "1.2",
        },
        "origin": {"name": "confluxius", "sw": "0.1.0"},
        "device_class": "energy",
        "state_class": "total_increasing",
        "unit_of_measurement": "kWh",
    }


def test_unique_id_stays_when_the_entity_id_changes():
    def unique(entity):
        raw = config_payload(entity, TOPICS, node_id="n", status=STATUS, version="0")
        return json.loads(raw)["unique_id"], json.loads(raw)["state_topic"]

    assert unique(info(entity_id="sensor.a")) == unique(info(entity_id="sensor.b"))


@pytest.mark.parametrize(
    ("value", "quality", "entity_type", "expected"),
    [
        (Decimal(1921), Quality.VALID, "sensor", {"value": 1921, "available": "online"}),
        (Decimal("0.1"), Quality.VALID, "sensor", {"value": 0.1, "available": "online"}),
        (Decimal(5), Quality.STALE, "sensor", {"value": None, "available": "offline"}),
        (None, Quality.VALID, "sensor", {"value": None, "available": "offline"}),
        (True, Quality.VALID, "switch", {"value": "on", "available": "online"}),
        (False, Quality.VALID, "switch", {"value": "off", "available": "online"}),
        (True, Quality.VALID, "sensor", {"value": True, "available": "online"}),
        ("mpp_search", Quality.VALID, "text", {"value": "mpp_search", "available": "online"}),
        ("x" * 300, Quality.VALID, "text", {"value": "x" * 255, "available": "online"}),
    ],
)
def test_state_payload(value, quality, entity_type, expected):
    assert json.loads(state_payload(state(value, quality), entity_type)) == expected


def test_offline_marker():
    assert json.loads(OFFLINE) == {"value": None, "available": "offline"}


def test_origin_without_a_known_version():
    raw = config_payload(info(), TOPICS, node_id="n", status=STATUS, version="")
    assert json.loads(raw)["origin"] == {"name": "confluxius"}


def test_sensor_without_unit_or_class_gets_no_state_class():
    # Shelly inputs and roller states are sensors with bool or text values; Home Assistant
    # turns a sensor with a state class and a non-numeric value unavailable
    assert classes(info("other", "measurement", unit=None)) == {}


def test_sensor_of_class_other_with_a_unit_keeps_its_state_class():
    assert classes(info("other", "measurement", unit="ppm"))["state_class"] == "measurement"


@pytest.mark.parametrize(("unit", "shown"), [(None, {}), ("%", {"unit_of_measurement": "%"})])
def test_the_power_factor_has_a_device_class_and_statistics(unit, shown):
    assert classes(info("power_factor", unit=unit)) == {
        "device_class": "power_factor",
        "state_class": "measurement",
        **shown,
    }


def test_a_power_factor_with_a_foreign_unit_drops_the_device_class():
    assert classes(info("power_factor", unit="W")) == {
        "state_class": "measurement",
        "unit_of_measurement": "W",
    }


@pytest.mark.parametrize(
    ("unit", "device_class"), [("VA", "apparent_power"), ("var", "reactive_power")]
)
def test_apparent_and_reactive_power_are_known_by_their_unit(unit, device_class):
    assert classes(info("other", unit=unit)) == {
        "device_class": device_class,
        "state_class": "measurement",
        "unit_of_measurement": unit,
    }


@pytest.mark.parametrize("unit", ["VA", "var"])
def test_a_counter_in_va_or_var_gets_no_device_class(unit):
    result = classes(info("other", "total_increasing", unit=unit))
    assert "device_class" not in result
    assert result["state_class"] == "total_increasing"


def test_other_without_a_unit_stays_without_any_class():
    assert classes(info("other", unit=None)) == {}


@pytest.mark.parametrize("entity_type", ["text", "switch"])
def test_a_power_factor_that_is_no_number_has_no_classes(entity_type):
    assert classes(info("power_factor", entity_type=entity_type, unit=None)) == {}
