"""The MPP Solar / Voltronic plugin with its profiles `pi30` and `pi30_revo`: the fields of the
PI30 documents, read only, the read groups split by command, and the identity from QPI, QID and
QVFW."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.processing.chain import evaluate_group
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.mppsolar.plugin import MppSolar
from confluxius.integrations.pi30.reading import Pi30Reader
from confluxius.plugin_api import firmware_numbers
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins.contract import check_plugin
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import CHECK_MODEL_MISMATCH, Identity, profile_checks
from confluxius.plugins.profiles import load_profile

FOLDER = BUILTIN_ROOT / "mppsolar"
# a QPIGS answer of a device without fields 17 to 20 (HS/MS/MSX document): 17 fields
SHORT_QPIGS = (
    "230.0 50.0 230.0 50.0 0460 0400 010 380 52.10 010 085 0035 0003.5 350.0 52.20 00000 00110110"
)


def load(name="pi30"):
    profile, problems = load_profile(
        FOLDER / "profiles" / f"{name}.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    return profile


def discover(settings, name="pi30"):
    profile = load(name)
    context = SimpleNamespace(
        instance_id="axpert", settings=settings, profile=profile, variant=profile.variants["serial"]
    )
    plugin = MppSolar()

    async def scenario():
        await plugin.setup(context)
        return await plugin.discover()

    return asyncio.run(scenario())


def groups(found):
    return {group.name: group for group in found.read_groups}


class Client:
    """The adapter's client: answers every query with the same text (without the bracket)."""

    def __init__(self, answer):
        self.answer = answer

    async def query(self, command):
        return self.answer


def fields_of(answer, command, name="pi30"):
    """The raw texts the PI30 reader picks from an answer for every point of `command`."""
    profile = load(name)
    variant = profile.variants["serial"]
    names = sorted(p for p, address in variant.points.items() if address["command"] == command)
    reader = Pi30Reader()
    (request,) = reader.plan(point_addresses(profile, variant, names), reader_options(variant))
    return asyncio.run(reader.read(Client(answer), request))


def test_profile_loads_and_its_test_cases_pass():
    findings = check_plugin(FOLDER)
    assert [f for f in findings if f.severity != "info"] == []


def test_discover_splits_groups_by_command():
    found = groups(discover({"interval_seconds": 10}))
    assert {"grid_voltage", "mode"} <= set(found["main"].points)
    assert found["main"].interval_seconds == 10
    assert "battery_type" in found["ratings"].points
    assert found["ratings"].interval_seconds == 3600
    assert "pv_energy_total" in found["energy"].points
    assert found["energy"].interval_seconds == 300
    # the optional QPIGS2 has its own group at the interval of main: a timeout there must not
    # end the run that reads mode and fault_active
    assert set(found["pv2"].points) == {"pv2_current", "pv2_voltage"}
    assert found["pv2"].interval_seconds == 10
    assert not {"pv2_current", "pv2_voltage"} & set(found["main"].points)
    # every readable point is in exactly one group
    every = [point for group in found.values() for point in group.points]
    assert len(every) == len(set(every))


def test_interval_setting_sets_main_and_pv2_only():
    found = groups(discover({"interval_seconds": 30}))
    assert found["main"].interval_seconds == 30
    assert found["pv2"].interval_seconds == 30
    assert found["ratings"].interval_seconds == 3600
    assert found["energy"].interval_seconds == 300


def test_the_warning_bits_are_read_with_fault_active():
    # a helper is read only when a group names it; fault_active is computed from it
    found = groups(discover({"interval_seconds": 10}))
    assert {"fault_active", "warnings_raw"} <= set(found["main"].points)


def test_the_identity_points_are_read_by_the_platform_not_by_a_group():
    found = discover({"interval_seconds": 10})
    every = {point for group in found.read_groups for point in group.points}
    assert not every & {"protocol_id", "firmware_text", "serial_text"}
    assert found.device_key == "axpert"


def bits(*chars, length=36):
    return "".join("1" if i in chars else "0" for i in range(length))


@pytest.mark.parametrize(
    ("warnings", "expected"),
    [
        (bits(), False),
        (bits(0), False),  # PV loss (GK/MK, MAX) at night
        (bits(5), False),  # line fail: a warning
        (bits(9, 10, 11, 12, 16), False),  # "compile with a1" and battery low
        (bits(22, 24, 35), False),  # not a fault in every document
        (bits(1), True),  # inverter fault
        (bits(23), True),  # current sensor fail
        ("000", False),  # shorter than the fault positions
        ("0000000001", False),
        ("", False),
    ],
)
def test_fault_active_only_on_a_fault_of_every_document(warnings, expected):
    assert MppSolar().postprocess("fault_active", {"warnings_raw": warnings}) == expected


def test_postprocess_has_no_value_for_another_point():
    assert MppSolar().postprocess("mode", {"warnings_raw": bits(1)}) is None


def test_fault_active_without_the_warning_bits_is_no_value():
    assert MppSolar().postprocess("fault_active", {}) is None


def test_another_protocol_is_a_model_mismatch_and_shown_as_the_model():
    profile = load()
    other = Identity("PI16", None, None, None, True)
    assert CHECK_MODEL_MISMATCH in profile_checks(profile, other)
    assert CHECK_MODEL_MISMATCH not in profile_checks(
        profile, Identity("PI30", None, None, None, True)
    )


def test_the_firmware_is_read_from_the_documented_answer():
    identify = load().identify
    assert firmware_numbers("VERFW:00123.01", identify.firmware_pattern) == (123, 1)


@pytest.mark.parametrize("variant", ["serial", "tcp"])
def test_the_identity_is_qpi_qid_and_qvfw_field_0(variant):
    points = load().variants[variant].points
    assert points["protocol_id"] == {"command": "QPI", "field": 0}
    assert points["serial_text"] == {"command": "QID", "field": 0}
    assert points["firmware_text"] == {"command": "QVFW", "field": 0}


def test_the_line_is_2400_8n1():
    defaults = load().variants["serial"].setup.defaults
    assert defaults == {"baudrate": 2400, "bytesize": 8, "parity": "N", "stopbits": 1}


def test_the_profile_only_reads_and_is_unverified_without_roles():
    profile = load()
    assert profile.write_points() == {}
    assert profile.verification.value == "unverified"
    assert all(p.entity is None or p.entity.role in (None, "none") for p in profile.points.values())


def test_a_short_qpigs_leaves_only_the_missing_points_out():
    # Review Focus 2: an older firmware without fields 17 to 20
    profile = load()
    raws = fields_of(SHORT_QPIGS, "QPIGS")
    outcomes = evaluate_group(profile, profile.variants["serial"], raws, last_valid={})
    assert "pv1_power" not in outcomes
    assert outcomes["grid_voltage"].quality is Quality.VALID
    assert outcomes["battery_discharge_current"].quality is Quality.VALID
    assert outcomes["load_on"].value is True
    assert outcomes["battery_power"].value == 521  # 52.10 V * (10 A - 0 A)


def test_the_status_characters_and_the_qpigs2_fields_agree_with_the_documents():
    points = load().variants["serial"].points
    assert {name: points[name].get("char") for name in
            ("load_on", "charging", "charging_solar", "charging_grid")} == {
        "load_on": 3, "charging": 5, "charging_solar": 6, "charging_grid": 7}  # fmt: skip
    assert points["pv2_current"] == {"command": "QPIGS2", "field": 0}
    assert points["pv2_voltage"] == {"command": "QPIGS2", "field": 1}


def test_the_wizard_offers_serial_and_a_serial_bridge_over_the_network():
    attachment = MppSolar.wizard.attachment
    assert attachment.adapter == "pi30" and tuple(attachment.kinds) == ("serial", "tcp")
    (mode,) = attachment.tcp_modes
    assert (mode.adapter, mode.serial_bus, mode.default_port) == ("pi30", True, 8899)
    assert MppSolar.wizard.steps == ("profile", "connection", "test", "name")


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_texts_of_the_profile_exist(language):
    texts = json.loads((FOLDER / "locales" / f"{language}.json").read_text(encoding="utf-8"))
    assert texts["profile.pi30.name"] and texts["profile.pi30.hint"]
    for hint in load().variants["serial"].setup.hints + load().variants["tcp"].setup.hints:
        assert texts[hint], hint


# The example answers of the Revo document (QPIGS: its example line; QPIRI: its example values),
# as the simulator sends them
REVO_QPIGS = (
    "234.0 50.0 230.0 49.9 0000 0736 013 401 50.00 010 081 0026 0622 311.0 53.00 00000"
    " 00010110 00 00 00622 010"
)
REVO_QPIRI = (
    "230.0 20.0 230.0 50.0 20.0 5500 5500 48.0 44.0 40.0 56.0 54.0 1 60 06 1 0 1 6 01 0 0 52.0 0 1"
)


def revo_values(answer, command):
    profile = load("pi30_revo")
    raws = fields_of(answer, command, "pi30_revo")
    outcomes = evaluate_group(profile, profile.variants["serial"], raws, last_valid={})
    return {name: outcome.value for name, outcome in outcomes.items()}


def test_revo_profile_loads_and_its_test_cases_pass():
    # the contract kit runs the test cases of every profile of the plugin, both included
    profile = load("pi30_revo")
    assert set(profile.variants) == {"serial", "tcp"}
    assert profile.verification.value == "unverified"
    assert profile.write_points() == {}
    findings = check_plugin(FOLDER)
    assert [f for f in findings if f.severity != "info"] == []


@pytest.mark.parametrize("variant", ["serial", "tcp"])
def test_revo_has_no_pv_current_and_no_discharge_current(variant):
    points = load("pi30_revo").variants[variant].points
    missing = {
        "pv1_current",  # field 12 is the PV power
        "battery_discharge_current",  # field 15 is the energy of the day
        "output_apparent_power",  # field 4 reserved
        "heatsink_temperature",  # field 11 reserved
        "load_on",  # status bit b4 not in the Revo document
        "pv1_power",  # field 19 left out
        "battery_power",  # no discharge current: only the unsigned battery_charge_power
        "battery_recharge_voltage",  # QPIRI field 8 is the low voltage alarm
        "max_grid_charge_current",
        "max_charge_current",
        "output_priority",
        "charger_priority",
        "warnings_raw",  # a helper in pi30 and not read at all here
        "fault_active",
    }
    assert not missing & set(points)
    assert not {"QPIWS", "QPIGS2", "QET"} & {address["command"] for address in points.values()}


def test_revo_reads_the_qpigs_example_of_its_document():
    values = revo_values(REVO_QPIGS, "QPIGS")
    assert values["pv_power"] == 622
    assert values["output_power"] == 736
    assert values["energy_today"] == 0
    assert values["pv1_voltage"] == 311
    assert values["battery_voltage_scc"] == 53
    assert values["battery_soc"] == 81
    assert values["bus_voltage"] == 401
    assert values["battery_charge_power"] == 500  # 50.00 V * 10 A, charging only
    assert (values["charging"], values["charging_solar"], values["charging_grid"]) == (
        True,
        True,
        False,
    )


def test_revo_reads_the_qpiri_example_of_its_document():
    values = revo_values(REVO_QPIRI, "QPIRI")
    assert values == {
        "rated_power": 5500,
        "battery_rated_voltage": 48,
        "battery_under_voltage": 40,
        "battery_bulk_voltage": 56,
        "battery_float_voltage": 54,
        "battery_type": "flooded",
    }


def test_revo_discover_has_no_energy_group():
    found = groups(discover({"interval_seconds": 10}, "pi30_revo"))
    assert set(found) == {"main", "ratings"}
    assert {"pv_power", "energy_today", "mode"} <= set(found["main"].points)


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_texts_of_the_revo_profile_exist(language):
    texts = json.loads((FOLDER / "locales" / f"{language}.json").read_text(encoding="utf-8"))
    assert texts["profile.pi30_revo.name"] and texts["profile.pi30_revo.hint"]
    profile = load("pi30_revo")
    for hint in profile.variants["serial"].setup.hints + profile.variants["tcp"].setup.hints:
        assert texts[hint], hint
    assert "setup.revo" in profile.variants["serial"].setup.hints
    assert texts["entity.pv_power"] and texts["entity.energy_today"]
    assert texts["entity.battery_charge_power"]
    assert texts["profile.pi30_revo.hint"] != texts["setup.revo"]


def test_role_suggestions_name_only_points_of_the_signed_profile():
    suggested = MppSolar.suggested_roles
    assert suggested == {"pv1_power": "pv_production", "battery_power": "battery_power"}
    assert set(suggested) <= set(load("pi30").points)
    # the Revo has neither point: nothing of it is suggested, least of all its charge power
    assert not set(suggested) & set(load("pi30_revo").points)


YES_NO_POINTS = {
    "pi30": {"load_on", "charging", "charging_solar", "charging_grid", "fault_inverter",
             "warning_line_fail", "warning_over_temperature", "warning_battery_high",
             "warning_battery_low", "warning_overload", "warning_fan_locked",
             "fault_battery_open"},
    "pi30_revo": {"charging", "charging_solar", "charging_grid"},
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(YES_NO_POINTS))
def test_yes_no_points_are_bool(name):
    # shown as on/off in the language of the interface, like Shelly's overtemperature
    points = load(name).points
    for point in YES_NO_POINTS[name]:
        assert points[point].stages["decode"]["type"] == "bool", point
        assert "map" not in points[point].stages, point
        assert points[point].entity.entity_type.value == "sensor", point


def test_no_point_maps_to_on_or_off_text():
    for name in YES_NO_POINTS:
        for point in load(name).points.values():
            values = point.stages.get("map", {}).get("values", {})
            assert not {"on", "off"} & set(values.values()), point.name


def test_warning_bits_are_a_helper():
    assert load().points["warnings_raw"].entity is None  # a helper point has no entity
