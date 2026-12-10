"""The KOSTAL Smart Energy Meter: import and export become one signed grid power; it answers a
register its document does not name with an error, so no request may bridge a gap."""

from decimal import Decimal

import pytest
from kostal_helpers import (
    evaluate,
    profile,
    report,
    roles,
    text,
    u16,
    u32,
    u64,
    uncovered_registers,
)

from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.plugin_api.vocabulary import Quality


def u32_big(value):
    return u32(value, "abcd")


@pytest.mark.parametrize(
    ("imported", "exported", "power"), [(0, 15000, -1500), (20000, 0, 2000), (0, 0, 0)]
)
def test_grid_power_is_import_minus_export(imported, exported, power):
    found = evaluate(
        "ksem",
        {
            "power_import": u32_big(imported),
            "power_export": u32_big(exported),
            "grid_power": u32_big(imported),
        },
    )
    assert found["grid_power"] == (Quality.VALID, Decimal(power))


def test_energy_comes_in_kwh():
    found = evaluate("ksem", {"grid_import_energy": u64(123450000), "grid_export_energy": u64(0)})
    assert found["grid_import_energy"] == (Quality.VALID, Decimal(12345))
    assert found["grid_export_energy"] == (Quality.VALID, Decimal(0))


@pytest.mark.parametrize(
    ("raw", "version"),
    [
        (0x0206, "2.6"),
        (0x0103, "1.3"),
        (0x030A, "3.10"),
        (0x0215, "2.21"),
        (0x0563, "5.99"),
        (0x0603, "6.3"),
        (0x0264, "2.100"),
        (0x09FF, "9.255"),
    ],
)
def test_the_firmware_is_a_version_text(raw, version):
    assert evaluate("ksem", {"firmware": u16(raw)})["firmware"] == (Quality.VALID, version)


def test_a_firmware_nobody_listed_is_unavailable_and_the_rest_stays():
    found = evaluate("ksem", {"firmware": u16(0x0A00), "product_name": text("KSEM", 16)})
    assert found["firmware"][0] is not Quality.VALID
    assert found["product_name"] == (Quality.VALID, "KSEM")


@pytest.mark.parametrize(("product", "generation"), [(0x4842, 1), (0x4852, 2), (0x4862, 3)])
def test_the_product_id_names_the_meter(product, generation):
    quality, model = evaluate("ksem", {"product_id": u16(product)})["product_id"]
    assert (quality, model) == (Quality.VALID, f"KOSTAL Smart Energy Meter (HW {generation})")
    assert report("ksem", model).checks == ()


def test_roles_are_those_of_the_grid():
    loaded = profile("ksem")
    assert roles(loaded) == {
        "grid_power": "grid_power",
        "grid_import_energy": "grid_import",
        "grid_export_energy": "grid_export",
    }
    assert loaded.verification.value == "unverified"


def test_no_request_touches_a_register_nobody_named():
    loaded = profile("ksem")
    assert uncovered_registers(loaded) == []
    variant = loaded.variants["modbus"]
    plan = ModbusReader().plan(
        point_addresses(loaded, variant, sorted(variant.points)), reader_options(variant)
    )
    asked = {r for q in plan for r in range(q.data["start"], q.data["start"] + q.data["count"])}
    assert not asked & (set(range(4, 26)) | {8194})


def test_it_is_not_suggested_for_a_plenticore():
    assert report("plenticore", "PLENTICORE/PIKO IQ (ABCD)").suggestions == ("plenticore_sunspec",)


def test_setup_suggests_port_and_unit_id():
    setup = profile("ksem").variants["modbus"].setup
    assert dict(setup.defaults) == {"port": 502, "address": 1}
    assert "setup.meter_modbus" in setup.hints
