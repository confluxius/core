"""Apparent and reactive power have units; they are no active power and take no role."""

import pytest

from confluxius.core.catalog import CatalogError, default_catalog
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType


def description(**changes):
    fields = {
        "point": "x",
        "name": "entity.x",
        "entity_type": EntityType.SENSOR,
        "measurement_class": "other",
        "unit": "VA",
    }
    return EntityDescription(**{**fields, **changes})


@pytest.mark.parametrize("unit", ["VA", "var"])
def test_the_unit_is_known(unit):
    default_catalog().check(description(unit=unit))


@pytest.mark.parametrize("unit", ["VA", "var"])
def test_it_is_no_active_power(unit):
    default_catalog().units.get(unit)  # known, so the refusal below is about the class
    with pytest.raises(CatalogError) as refused:
        default_catalog().check(description(measurement_class="power", unit=unit))
    assert refused.value.code == "unit_not_allowed"
