"""The inverters without a battery (XS, DNS, MS, SDT G2): values, scaling and roles."""

from decimal import Decimal

from goodwe_helpers import evaluate, profile, roles, text, u16, u32, uncovered_registers

from confluxius.plugin_api.vocabulary import Quality

NAME = "xs_ms_sdt"


def test_values_of_a_plant():
    found = evaluate(
        NAME,
        {
            "ac_power": u16(2870),
            "energy_total": u32(123456, "abcd"),
            "energy_today": u16(123),
            "status": u16(1),
            "temperature": u16(412),
            "serial_id": text("53000XSU000W0001", 8),
            "model_name": text("GW3000-XS", 5),
        },
    )
    assert found["ac_power"] == (Quality.VALID, Decimal(2870))
    assert found["energy_total"] == (Quality.VALID, Decimal("12345.6"))
    assert found["energy_today"] == (Quality.VALID, Decimal("12.3"))
    assert found["status"] == (Quality.VALID, "feed_in")
    assert found["temperature"] == (Quality.VALID, Decimal("41.2"))
    assert found["serial_id"] == (Quality.VALID, "53000XSU000W0001")


def test_roles_are_those_of_the_design():
    loaded = profile(NAME)
    assert roles(loaded) == {"ac_power": "pv_production", "energy_total": "pv_production"}
    assert loaded.verification.value == "unverified"


def test_the_serial_number_is_identity_only():
    assert "serial" not in profile(NAME).points


def test_all_ones_are_not_counted():
    found = evaluate(
        NAME,
        {
            "ac_power": u16(0xFFFF),
            "energy_total": u32(0xFFFFFFFF, "abcd"),
            "energy_today": u16(0xFFFF),
        },
    )
    for point in ("ac_power", "energy_total", "energy_today"):
        assert found[point][0] is not Quality.VALID, point


def test_requests_touch_only_named_registers():
    assert uncovered_registers(profile(NAME)) == []


def test_setup_names_the_serial_line_and_the_factory_address():
    # the wizard takes the line settings into the serial resource and offers the address (247
    # ex works in both register lists) as the unit id of the device
    for name in (NAME, "hybrid_et_eh"):
        setup = profile(name).variants["modbus"].setup
        assert dict(setup.defaults) == {
            "baudrate": 9600,
            "bytesize": 8,
            "parity": "N",
            "stopbits": 1,
            "address": 247,
        }
