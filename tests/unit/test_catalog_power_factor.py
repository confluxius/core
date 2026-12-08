"""The power factor is a measurement class of its own: a plain measurement without a role."""

import pytest

from confluxius.core.catalog import CatalogError, default_catalog
from confluxius.plugin_api import API_VERSION
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType


def description(**changes):
    fields = {
        "point": "x",
        "name": "entity.x",
        "entity_type": EntityType.SENSOR,
        "measurement_class": "power_factor",
        "unit": None,
    }
    return EntityDescription(**{**fields, **changes})


def code_of(**changes):
    with pytest.raises(CatalogError) as refused:
        default_catalog().check(description(**changes))
    return refused.value.code


def test_it_needs_no_unit():
    default_catalog().check(description())


def test_it_is_no_counter():
    assert code_of(value_behavior="total_increasing") == "behavior_needs_counter"


def test_it_takes_no_role():
    assert code_of(role="grid_power", sign_convention="positive_import") == "role_class_mismatch"


def test_the_api_version():
    assert API_VERSION == "0.30.0"
