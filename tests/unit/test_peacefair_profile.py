"""The two profiles of the Peacefair PZEM modules: the registers of the documents, read only,
the factory line settings (DC two stop bits, AC one) and the limits of the values."""

import json

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

DC = "pzem_003_017"
AC = "pzem_004t_v3"
ADDRESSES = {
    DC: {"voltage": 0, "current": 1, "power": 2, "energy": 4},
    AC: {"voltage": 0, "current": 1, "power": 3, "energy": 5, "frequency": 7, "power_factor": 8},
}
LIMITS = {
    DC: {"voltage": (0, 350), "current": (0, 310), "power": (0, 100000)},
    AC: {
        "voltage": (0, 300),
        "current": (0, 110),
        "power": (0, 25000),
        "frequency": (40, 70),
        "power_factor": (0, 1),
    },
}
STOP_BITS = {DC: 2, AC: 1}


def load(key):
    path = BUILTIN_ROOT / "peacefair" / "profiles" / f"{key}.yaml"
    profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    assert problems == []
    return profile


@pytest.mark.parametrize("key", [DC, AC])
def test_the_documented_registers_are_read_from_the_input_table_without_gaps(key):
    profile = load(key)
    variant = profile.variants["modbus"]
    points = variant.points
    assert {name: points[name]["address"] for name in profile.entity_points()} == ADDRESSES[key]
    assert variant.options["max_gap"] == 0
    assert all(points[name]["table"] == "input" for name in profile.entity_points())


@pytest.mark.parametrize("key", [DC, AC])
def test_it_never_writes(key):
    variant = load(key).variants["modbus"]
    assert all("write" not in point for point in variant.points.values())


@pytest.mark.parametrize("key", [DC, AC])
def test_the_line_settings_are_the_factory_ones(key):
    defaults = load(key).variants["modbus"].setup.defaults
    assert (defaults["baudrate"], defaults["bytesize"], defaults["parity"]) == (9600, 8, "N")
    assert defaults["stopbits"] == STOP_BITS[key]


@pytest.mark.parametrize("key", [DC, AC])
def test_the_32_bit_values_have_the_low_word_first(key):
    profile = load(key)
    assert profile.defaults["word_order"] == "little"
    for name in ("power", "energy"):
        assert profile.points[name].stages["decode"]["type"] == "u32"


@pytest.mark.parametrize(
    "key,name,limits", [(key, name, lim) for key in (DC, AC) for name, lim in LIMITS[key].items()]
)
def test_the_plausible_limits(key, name, limits):
    plausible = load(key).points[name].stages["plausible"]
    assert limits == (plausible["min"], plausible["max"])


@pytest.mark.parametrize("key", [DC, AC])
def test_the_energy_counts_up_and_nothing_has_a_role_or_sign(key):
    points = load(key).points
    assert points["energy"].entity.value_behavior == "total_increasing"
    for name in ADDRESSES[key]:
        assert points[name].entity.sign_convention == "none"


def texts(language):
    path = BUILTIN_ROOT / "peacefair" / "locales" / f"{language}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_dc_hint_names_the_5_volt_supply_of_the_rs485_side(language):
    # the document (5.1, 5.2): the interface is passive, 5 V from outside, below 7 V measured voltage
    # the module needs its own 5 V at the Micro-USB port: without it the module stays silent
    hint = texts(language)[f"profile.{DC}.hint"]
    assert "5 V" in hint and "7 V" in hint


HINTS = {DC: "setup.serial_line_dc", AC: "setup.serial_line_ac"}


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("key", [DC, AC])
def test_the_address_is_not_said_to_be_changeable_at_the_module(language, key):
    # the modules have neither buttons nor a display: only Modbus can change the address
    line = texts(language)[HINTS[key]].lower()
    assert "at the module" not in line and "am modul" not in line
    assert "modbus" in line


@pytest.mark.parametrize("key", [DC, AC])
def test_each_profile_shows_the_serial_hint_of_its_own_module(key):
    hints = load(key).variants["modbus"].setup.hints
    assert HINTS[key] in hints
    assert HINTS[DC if key == AC else AC] not in hints


@pytest.mark.parametrize(
    "language,ac_word,dc_word", [("de", "Wechselstrom", "Gleichstrom"), ("en", "AC", "DC")]
)
def test_a_serial_hint_does_not_talk_about_the_other_module(language, ac_word, dc_word):
    # the list of compatible devices shows the hint at each model: it must fit that model
    assert ac_word not in texts(language)[HINTS[DC]]
    assert dc_word not in texts(language)[HINTS[AC]]


def test_the_ac_hint_says_that_a_ttl_line_is_no_bus():
    assert "kein Bus" in texts("de")[HINTS[AC]]
    assert "no bus" in texts("en")[HINTS[AC]]


def test_the_network_adapter_needs_the_line_settings_of_the_module():
    assert "Netzwerkadapter" in texts("de")[HINTS[DC]]
    assert "network adapter" in texts("en")[HINTS[DC]]
