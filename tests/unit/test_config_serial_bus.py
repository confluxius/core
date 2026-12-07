import pytest

from confluxius.config.validation import (
    CORE_SCHEMA,
    RESOURCE_SCHEMA,
    is_serial_bus,
    resource_checks,
)
from confluxius.core.clock import FakeClock
from confluxius.core.transport import byte_seconds, frame_gap
from confluxius.plugin_api.schema import validate
from confluxius.transports import create_transports, resource_spec
from confluxius.transports.resolver import Resolver


def stage2(*entries):
    config, issues = validate(CORE_SCHEMA, {"resources": list(entries)})
    assert issues == []
    return config, resource_checks(config)


def codes(*entries):
    _, issues = stage2(*entries)
    return [(issue.path, issue.code) for issue in issues]


def validated(**fields):
    base = {"id": "r", "kind": "tcp", "host": "gw", "adapter": "modbus_tcp"}
    entry, issues = validate(RESOURCE_SCHEMA, {**base, **fields})
    assert issues == []
    return entry


def test_modbus_rtu_over_tcp_is_a_serial_bus():
    entry = validated(adapter="modbus_rtu")
    assert is_serial_bus(entry) is True
    assert codes({"id": "g", "kind": "tcp", "host": "gw", "adapter": "modbus_rtu"}) == []
    assert codes(
        {"id": "g", "kind": "tcp", "host": "gw", "adapter": "modbus_rtu", "connections": 2}
    ) == [(("resources", 0, "connections"), "connections_not_allowed")]


def test_serial_bus_true_limits_connections_for_any_adapter():
    assert codes(
        {
            "id": "g",
            "kind": "tcp",
            "host": "gw",
            "adapter": "schueco",
            "serial_bus": True,
            "connections": 2,
        }
    ) == [(("resources", 0, "connections"), "connections_not_allowed")]


def test_plain_tcp_is_no_serial_bus():
    assert is_serial_bus(validated()) is False
    assert is_serial_bus(validated(adapter="schueco", serial_bus=False)) is False
    assert is_serial_bus(validated(adapter="schueco", serial_bus=True)) is True
    assert is_serial_bus({"kind": "http", "adapter": "modbus_rtu", "serial_bus": True}) is False


def test_modbus_rtu_with_serial_bus_false_is_invalid():
    assert codes(
        {"id": "g", "kind": "tcp", "host": "gw", "adapter": "modbus_rtu", "serial_bus": False}
    ) == [(("resources", 0, "serial_bus"), "serial_bus_required")]


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "http", "host": "web", "adapter": "http"},
        {"kind": "serial", "device": "COM3", "adapter": "modbus_rtu"},
    ],
)
def test_serial_bus_on_other_kind_is_invalid(fields, value):
    assert codes({"id": "g", **fields, "serial_bus": value}) == [
        (("resources", 0, "serial_bus"), "serial_bus_only_tcp")
    ]


@pytest.mark.parametrize(
    "fields",
    [{"serial_bus": True}, {"adapter": "modbus_rtu"}],
)
def test_serial_bus_gap_from_baudrate(fields):
    per_byte = byte_seconds(9600, 8, "N", 1)
    spec = resource_spec(validated(baudrate=9600, **fields))
    assert spec.limits.frame_gap == frame_gap(9600, per_byte)
    assert spec.limits.frame_gap > 0


def test_modbus_tcp_keeps_no_gap():
    assert resource_spec(validated(adapter="modbus_tcp", baudrate=9600)).limits.frame_gap == 0.0
    assert resource_spec(validated(serial_bus=False, baudrate=9600)).limits.frame_gap == 0.0


def test_serial_bus_explicit_gap_wins():
    entry = validated(serial_bus=True, baudrate=9600, frame_gap_seconds=0.05)
    assert resource_spec(entry).limits.frame_gap == 0.05


def test_serial_bus_transport_byte_seconds():
    resolver = Resolver()
    try:
        bus = create_transports(validated(serial_bus=True, baudrate=9600), FakeClock(), resolver)
        rtu = create_transports(
            validated(adapter="modbus_rtu", baudrate=9600), FakeClock(), resolver
        )
        plain = create_transports(validated(baudrate=9600), FakeClock(), resolver)
    finally:
        resolver.close()
    expected = byte_seconds(9600, 8, "N", 1)
    assert bus[0].byte_seconds == expected
    assert rtu[0].byte_seconds == expected
    assert plain[0].byte_seconds == 0.0


def test_a_broker_waits_at_most_a_minute_unless_set():
    def spec(**fields):
        entry, issues = validate(
            RESOURCE_SCHEMA,
            {"id": "b", "kind": "mqtt", "host": "broker", "adapter": "mqtt", **fields},
        )
        assert issues == []
        return resource_spec(entry)

    assert spec().backoff.maximum == 60
    assert spec(device_retry_max_seconds=300).backoff.maximum == 300
    assert resource_spec(validated()).backoff.maximum == 600
