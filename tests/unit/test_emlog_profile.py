"""The three profiles of the Emlog data logger: one per meter, the paths of its JSON export,
read only, never a request that is not a GET of the export of its own meter."""

import json

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

KEYS = ("zaehler_1", "zaehler_2", "zaehler_3")
PATHS = {
    "energy_import": "Zaehlerstand_Bezug.Stand180",
    "energy_import_t1": "Zaehlerstand_Bezug.Stand181",
    "energy_import_t2": "Zaehlerstand_Bezug.Stand182",
    "energy_export": "Zaehlerstand_Lieferung.Stand280",
    "energy_export_t1": "Zaehlerstand_Lieferung.Stand281",
    "energy_export_t2": "Zaehlerstand_Lieferung.Stand282",
    "power_import": "Wirkleistung_Bezug.Leistung170",
    "power_import_l1": "Wirkleistung_Bezug.Leistung171",
    "power_import_l2": "Wirkleistung_Bezug.Leistung172",
    "power_import_l3": "Wirkleistung_Bezug.Leistung173",
    "power_export": "Wirkleistung_Lieferung.Leistung270",
    "power_export_l1": "Wirkleistung_Lieferung.Leistung271",
    "power_export_l2": "Wirkleistung_Lieferung.Leistung272",
    "power_export_l3": "Wirkleistung_Lieferung.Leistung273",
}


def load(key):
    path = BUILTIN_ROOT / "emlog" / "profiles" / f"{key}.yaml"
    profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    assert problems == []
    return profile


def texts(language):
    path = BUILTIN_ROOT / "emlog" / "locales" / f"{language}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("number,key", list(enumerate(KEYS, start=1)))
def test_each_profile_asks_the_export_of_its_own_meter(number, key):
    variant = load(key).variants["http"]
    assert variant.addressing == "path"
    assert variant.options["request"] == f"/pages/getinformation.php?export&meterindex={number}"


@pytest.mark.parametrize("key", KEYS)
def test_the_paths_are_those_of_the_document(key):
    points = load(key).variants["http"].points
    assert {name: points[name]["path"] for name in PATHS} == PATHS


@pytest.mark.parametrize("key", KEYS)
def test_the_net_power_is_import_minus_export_with_the_import_positive(key):
    profile = load(key)
    point = profile.points["grid_power"]
    assert point.entity.sign_convention == "positive_import"
    assert profile.points["grid_power"].stages["formula"]["expr"] == "power_import - power_export"


@pytest.mark.parametrize("key", KEYS)
def test_the_meter_readings_only_rise_and_the_powers_are_in_watts(key):
    profile = load(key)
    for name in PATHS:
        entity = profile.points[name].entity
        if name.startswith("energy"):
            assert entity.value_behavior == "total_increasing" and entity.unit == "kWh"
        else:
            assert entity.unit == "W"


@pytest.mark.parametrize("key", KEYS)
def test_a_profile_never_writes_and_is_unverified(key):
    profile = load(key)
    assert profile.write_points() == {}
    assert profile.verification.value == "unverified"


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("key", KEYS)
def test_each_profile_has_a_name_a_hint_and_a_group(language, key):
    for suffix in ("name", "hint", "group"):
        assert texts(language)[f"profile.{key}.{suffix}"]


def test_the_wizard_offers_the_fields_for_a_user_name_and_a_password():
    # the hint of every profile tells a user with a password to enter it: the field must exist
    from confluxius.integrations.emlog.plugin import Emlog

    assert Emlog.wizard.attachment.auth is True


@pytest.mark.parametrize("number,key", list(enumerate(KEYS, start=1)))
def test_each_meter_has_its_number_as_the_address_at_the_shared_connection(number, key):
    # several meters of one logger share the connection of its address: the number tells them apart
    assert load(key).variants["http"].setup.defaults["address"] == number


def test_the_wizard_may_use_one_connection_for_several_meters():
    from confluxius.integrations.emlog.plugin import Emlog

    assert Emlog.wizard.attachment.shared is True
