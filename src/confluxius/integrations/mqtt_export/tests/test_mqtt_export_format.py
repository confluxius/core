import json
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from confluxius.integrations.mqtt_export.format import payload_for, topic_for
from confluxius.plugin_api import Quality, StateView

AT = datetime(2026, 11, 20, 16, 5, 0, 250000, tzinfo=UTC)


def view(value, quality=Quality.VALID, unit="W", measured_at=AT):
    return StateView(
        entity_uid="u",
        entity_id="sensor.sgi_a_power",
        value=value,
        measured_at=measured_at,
        quality=quality,
        unit=unit,
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("1234.5"), b"1234.5"),
        (Decimal("1E+3"), b"1000"),
        (Decimal("0.000001"), b"0.000001"),
        (Decimal(42), b"42"),
        (Decimal("-0.10"), b"-0.10"),
        (True, b"true"),
        (False, b"false"),
        ("Störung", "Störung".encode()),
        ("", b""),
    ],
)
def test_payload_value_mode(value, expected):
    assert payload_for(view(value), "value") == expected


def test_payload_value_mode_without_value_is_not_sent():
    assert payload_for(view(None), "value") is None


@pytest.mark.parametrize("quality", [Quality.STALE, Quality.IMPLAUSIBLE, Quality.UNAVAILABLE])
def test_payload_value_mode_sends_valid_quality_only(quality):
    assert payload_for(view(Decimal(1), quality), "value") is None


def test_payload_json_mode():
    data = json.loads(payload_for(view(Decimal("1234.5")), "json"))
    assert data == {
        "value": 1234.5,
        "unit": "W",
        "quality": "valid",
        "measured_at": "2026-11-20T16:05:00Z",
    }


def test_payload_json_numbers_only_when_lossless():
    assert json.loads(payload_for(view(Decimal("0.1")), "json"))["value"] == 0.1
    big = Decimal("12345678901234567890.123")
    assert json.loads(payload_for(view(big), "json"))["value"] == "12345678901234567890.123"
    assert json.loads(payload_for(view(Decimal("NaN")), "json"))["value"] == "NaN"


def test_payload_json_other_values_and_every_quality():
    stale = json.loads(payload_for(view(Decimal(3), Quality.STALE), "json"))
    assert stale["quality"] == "stale" and stale["value"] == 3
    missing = json.loads(payload_for(view(None, Quality.UNAVAILABLE, unit=None), "json"))
    assert missing["value"] is None and missing["unit"] is None
    assert json.loads(payload_for(view(True), "json"))["value"] is True
    assert json.loads(payload_for(view("Störung"), "json"))["value"] == "Störung"


def test_payload_json_time_is_utc():
    local = AT.astimezone(timezone(timedelta(hours=1)))
    assert json.loads(payload_for(view(Decimal(1), measured_at=local), "json"))["measured_at"] == (
        "2026-11-20T16:05:00Z"
    )


def test_topic_for():
    assert topic_for("confluxius", "sensor.sgi_a_power") == "confluxius/sensor.sgi_a_power"
    assert topic_for("home/energy", "sensor.x") == "home/energy/sensor.x"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal(42), 42),
        (Decimal("1E+3"), 1000),
        (Decimal("-0"), 0),
        (Decimal(2**60), 2**60),
        (Decimal("0.1"), 0.1),
        (Decimal("1234.5"), 1234.5),
        (Decimal("164.9090909090909090909090909"), 164.909090909),
        (Decimal("NaN"), "NaN"),
    ],
)
def test_export_numbers_in_json(value, expected):
    from confluxius.plugin_api.export import json_value

    result = json_value(value)
    assert result == expected and type(result) is type(expected)


def test_a_computed_value_is_shortened_in_value_mode():
    assert payload_for(view(Decimal("164.9090909090909090909090909")), "value") == b"164.909090909"
    assert payload_for(view(Decimal("230.1")), "value") == b"230.1"
