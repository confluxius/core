import pytest

from confluxius.core.catalog import CatalogError, Directory, default_catalog
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType


def describe(**changes):
    values = {
        "point": "p",
        "name": "P",
        "entity_type": EntityType.SENSOR,
        "measurement_class": "power",
        "unit": "W",
    }
    values.update(changes)
    return EntityDescription(**values)


def code_of(description):
    with pytest.raises(CatalogError) as caught:
        default_catalog().check(description)
    return caught.value.code, caught.value.params


def test_valid_descriptions_pass():
    catalog = default_catalog()
    catalog.check(describe())
    catalog.check(describe(role="grid_power", sign_convention="positive_import"))
    catalog.check(
        describe(
            measurement_class="energy",
            unit="kWh",
            value_behavior="total_increasing",
            role="grid_import",
        )
    )
    catalog.check(describe(measurement_class="other", unit=None))


def test_unknown_entries_are_rejected_with_directory_and_key():
    assert code_of(describe(measurement_class="speed")) == (
        "unknown_entry",
        {"directory": "measurement_classes", "key": "speed"},
    )
    assert code_of(describe(role="sauna")) == (
        "unknown_entry",
        {"directory": "roles", "key": "sauna"},
    )
    assert code_of(describe(unit="PS")) == ("unknown_entry", {"directory": "units", "key": "PS"})


def test_unit_must_fit_the_class():
    assert code_of(describe(unit="kWh")) == (
        "unit_not_allowed",
        {"unit": "kWh", "measurement_class": "power"},
    )
    assert code_of(describe(unit=None))[0] == "unit_not_allowed"


def test_counter_behavior_needs_a_counter_class():
    assert code_of(describe(value_behavior="total_increasing")) == (
        "behavior_needs_counter",
        {"value_behavior": "total_increasing", "measurement_class": "power"},
    )


def test_signed_role_needs_its_sign_convention():
    assert code_of(describe(role="grid_power")) == (
        "sign_convention_mismatch",
        {"role": "grid_power", "expected": "positive_import"},
    )


def test_role_must_fit_the_class():
    assert code_of(describe(measurement_class="voltage", unit="V", role="grid_import")) == (
        "role_class_mismatch",
        {"role": "grid_import", "measurement_class": "voltage"},
    )


def test_source_rank_starts_at_one():
    assert code_of(describe(source_rank=0)) == ("invalid_source_rank", {"source_rank": 0})


def test_directory_rejects_duplicates_and_lists_sorted_keys():
    directory = Directory("units")
    directory.register("W", "W")
    directory.register("A", "A")
    with pytest.raises(CatalogError) as caught:
        directory.register("W", "W")
    assert caught.value.code == "duplicate_entry"
    assert directory.keys() == ["A", "W"]
    assert "W" in directory and "X" not in directory


def test_each_default_catalog_is_independent():
    first = default_catalog()
    first.units.register("bar", "bar")
    assert "bar" not in default_catalog().units


def test_angle_class_takes_degrees():
    catalog = default_catalog()
    catalog.check(describe(measurement_class="angle", unit="\N{DEGREE SIGN}"))
    assert code_of(describe(measurement_class="angle", unit="W"))[0] == "unit_not_allowed"
