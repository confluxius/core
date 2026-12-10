"""The six profiles of the SMA families: which values, which roles, how they are asked for, and
what a value of the device becomes. No document of the manufacturer is needed here."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.core.processing import evaluate_group
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.integrations.sma.plugin import SMA
from confluxius.plugin_api import PluginKind, check_setup
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PLUGIN = BUILTIN_ROOT / "sma"
SELECTIONS = Path(__file__).resolve().parents[2] / "tools" / "sma" / "selection"

ONE_PHASE = (
    "status",
    "ac_power",
    "ac_power_l1",
    "ac_voltage_l1",
    "ac_current_l1",
    "ac_frequency",
    "energy_total",
)
THREE_PHASE = (
    *ONE_PHASE,
    *(f"ac_{q}_l{n}" for q in ("power", "voltage", "current") for n in (2, 3)),
)
DC = tuple(f"pv{n}_{q}" for n in (1, 2) for q in ("voltage", "current", "power"))
GRID = ("grid_import_power", "grid_export_power", "grid_import_energy", "grid_export_energy")
BATTERY = (
    "battery_soc",
    "battery_voltage",
    "battery_current",
    "battery_temperature",
    "battery_charge_power",
    "battery_discharge_power",
    "battery_charge_energy",
    "battery_discharge_energy",
)
TODAY = ("energy_today",)
TEMPERATURE = ("inverter_temperature",)
EXPECTED = {
    "sunny_boy": (*ONE_PHASE, *TODAY, *TEMPERATURE, *DC, *GRID),
    "tripower_se": (*THREE_PHASE, *TODAY, *TEMPERATURE, *DC, "pv_power", *GRID, *BATTERY),
    "sunny_boy_storage": (*ONE_PHASE, *TODAY, *TEMPERATURE, *GRID, *BATTERY),
    "sunny_island": (*THREE_PHASE, *GRID, *BATTERY),
    "sunny_island_x": (*THREE_PHASE, *TODAY, *TEMPERATURE, *GRID, *BATTERY),
    "tripower_storage_x": (*THREE_PHASE, *TEMPERATURE, *BATTERY),
}
BATTERY_ROLES = {
    "battery_charge_power": "battery_charge",
    "battery_charge_energy": "battery_charge",
    "battery_discharge_power": "battery_discharge",
    "battery_discharge_energy": "battery_discharge",
}
ROLES = {
    "sunny_boy": {"ac_power": "pv_production", "energy_total": "pv_production"},
    "tripower_se": {"pv_power": "pv_production", **BATTERY_ROLES},
    "sunny_boy_storage": BATTERY_ROLES,
    "sunny_island": BATTERY_ROLES,
    "sunny_island_x": BATTERY_ROLES,
    "tripower_storage_x": BATTERY_ROLES,
}
DEVICE_TYPES = {
    "sunny_boy": (9401, 9402, 9403, 9404, 9405),
    "tripower_se": (19048, 19049, 19050, 19051),
    "sunny_boy_storage": (9356, 9358, 9359, 9360, 9361, 9362),
    "sunny_island": (9332, 9333, 9334, 9474, 9475, 9476),
    "sunny_island_x": (19017, 19018, 19019, 19020, 19021),
    "tripower_storage_x": (19035, 19036, 19037, 19038, 19039),
}
KEYS = tuple(EXPECTED)


def load(key):
    loaded, problems = load_profile(
        PLUGIN / "profiles" / f"{key}.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    return loaded


@pytest.fixture(scope="module", params=KEYS)
def key(request):
    return request.param


@pytest.fixture(scope="module")
def profile(key):
    return load(key)


def requests_of(profile, names):
    variant = profile.variants["modbus"]
    return ModbusReader().plan(point_addresses(profile, variant, names), reader_options(variant))


def evaluate(key, raws):
    profile = load(key)
    return evaluate_group(profile, profile.variants["modbus"], raws, last_valid={})


def test_there_are_exactly_these_profiles():
    assert sorted(p.stem for p in (PLUGIN / "profiles").glob("*.yaml")) == sorted(KEYS)


def test_loads_unverified_without_write_points(profile):
    assert profile.verification.value == "unverified"
    assert profile.write_points() == {}
    assert profile.manufacturer == "SMA"


def test_has_exactly_the_points_of_the_design(profile, key):
    assert profile.entity_points() == frozenset(EXPECTED[key])


def test_roles_are_those_of_the_design(profile, key):
    roles = {
        name: profile.points[name].entity.role
        for name in profile.entity_points()
        if profile.points[name].entity.role not in (None, "none")
    }
    assert roles == ROLES[key]
    assert not [name for name in roles if name.startswith("grid_")]


def test_every_register_is_requested_as_listed(profile):
    addresses = profile.variants["modbus"].points
    assert all(address["table"] == "holding" for address in addresses.values())
    assert addresses["status"]["address"] == 30201
    assert addresses["ac_power"]["address"] == 30775
    assert addresses["energy_total"]["address"] == 30513


def test_the_unit_id_and_the_pause(profile, key):
    setup = profile.variants["modbus"].setup
    assert setup.defaults["address"] == 3
    assert setup.min_pause_seconds == 1.0
    assert ("setup.grid_values" in setup.hints) is (key != "tripower_storage_x")


def test_no_request_carries_more_than_five_values(profile):
    requests = requests_of(profile, sorted(profile.entity_points()))
    assert requests
    assert max(len(request.points) for request in requests) <= 5, [r.points for r in requests]


@pytest.mark.parametrize(
    "code, fits", [(code, key) for key, codes in DEVICE_TYPES.items() for code in codes]
)
def test_exactly_one_profile_matches_a_device_type(code, fits):
    identity = Identity(str(code), None, None, None, True)
    matching = [k for k in KEYS if "model_mismatch" not in profile_checks(load(k), identity)]
    assert matching == [fits]


def test_the_serial_number_is_part_of_the_identity(profile):
    assert (profile.identify.model_point, profile.identify.serial_point) == (
        "device_type",
        "serial",
    )


def test_a_signed_value_without_a_value_gives_none(key):
    outcome = evaluate(key, {"ac_power": (0x8000, 0x0000)})["ac_power"]
    assert outcome.quality is not Quality.VALID
    assert outcome.value is None


def test_a_negative_battery_current_stays_negative():
    outcome = evaluate("sunny_island", {"battery_current": (0xFFFF, 0xCF2C)})["battery_current"]
    assert (outcome.quality, outcome.value) == (Quality.VALID, Decimal("-12.5"))


def test_energy_comes_in_kwh(key):
    outcome = evaluate(key, {"energy_total": (0, 0, 0x00BC, 0x614E)})["energy_total"]
    assert (outcome.quality, outcome.value) == (Quality.VALID, Decimal("12345.678"))


def test_pv_power_is_the_sum_of_both_inputs():
    raws = {"pv1_power": (0, 1000), "pv2_power": (0, 500), "pv_power": (0, 1000)}
    outcome = evaluate("tripower_se", raws)["pv_power"]
    assert (outcome.quality, outcome.value) == (Quality.VALID, Decimal(1500))


def test_the_two_dc_inputs_come_in_different_requests():
    # the platform evaluates over all values read so far, so the sum appears with the second one
    profile = load("tripower_se")
    requests = requests_of(profile, sorted(profile.entity_points()))
    first = next(r for r in requests if "pv1_power" in r.points)
    assert "pv2_power" not in first.points


def test_pv_power_is_missing_without_the_second_input():
    raws = {"pv1_power": (0, 1000), "pv2_power": (0x8000, 0), "pv_power": (0, 1000)}
    outcome = evaluate("tripower_se", raws)["pv_power"]
    assert outcome.quality is not Quality.VALID


def test_an_unknown_status_spoils_only_the_status():
    outcomes = evaluate("sunny_boy", {"status": (0, 999), "ac_power": (0, 1200)})
    assert outcomes["status"].quality is not Quality.VALID
    assert (outcomes["ac_power"].quality, outcomes["ac_power"].value) == (
        Quality.VALID,
        Decimal(1200),
    )


@pytest.mark.parametrize(
    "words, text", [((0, 307), "ok"), ((0, 303), "off"), ((0, 35), "fault"), ((0, 455), "warning")]
)
def test_the_status_codes_of_sma(words, text):
    assert evaluate("sunny_boy", {"status": words})["status"].value == text


def test_the_profile_is_what_the_selection_names(profile, key):
    selection = yaml.safe_load((SELECTIONS / f"{key}.yaml").read_text(encoding="utf-8"))
    assert set(selection["points"]) == profile.entity_points()
    assert profile.identify.model_pattern == selection["device_types"]
    assert profile.model == selection["model"]
    for name, limits in selection["plausible"].items():
        assert dict(profile.points[name].stages["plausible"]) == limits


def test_the_plugin_offers_tcp_only_with_a_unit_id_step():
    assert check_setup(SMA.wizard, None, PluginKind.DEVICE) == []
    assert SMA.wizard.attachment.kinds == ("tcp",)
    assert [mode.adapter for mode in SMA.wizard.attachment.tcp_modes] == ["modbus_tcp"]
    assert "address" in SMA.wizard.steps


def test_the_interval_is_30_seconds_and_at_least_20():
    interval = SMA.settings_schema.fields["interval_seconds"]
    assert (interval.default, interval.minimum, interval.maximum) == (30, 20, 86400)


def test_both_languages_have_the_same_keys_and_every_text():
    texts = {
        language: json.loads((PLUGIN / "locales" / f"{language}.json").read_text(encoding="utf-8"))
        for language in ("de", "en")
    }
    assert texts["de"].keys() == texts["en"].keys()
    for key in KEYS:
        profile = load(key)
        wanted = {profile.points[name].entity.name for name in profile.entity_points()}
        wanted |= set(profile.variants["modbus"].setup.hints)
        assert wanted <= texts["de"].keys()
