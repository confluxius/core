"""The display rule of the device list: defaults, choice and what a device offers."""

from confluxius.core.display import (
    MAX_CHOSEN,
    MAX_DEFAULT,
    SUM_POWER,
    EffectiveDisplay,
    basic_display,
    check_display,
    effective_display,
)
from confluxius.plugin_api import Plugin
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType


def entity(point, unit):
    return EntityDescription(
        point=point,
        name=point,
        entity_type=EntityType.SENSOR,
        measurement_class="power",
        unit=unit,
    )


def test_constants():
    assert (SUM_POWER, MAX_DEFAULT, MAX_CHOSEN) == ("sum:power", 5, 12)


def test_basic_display_prefers_power_over_energy():
    entities = [entity("energy", "kWh"), entity("power", "kW"), entity("name", None)]
    assert basic_display(entities) == ("power",)


def test_basic_display_takes_energy_without_power():
    assert basic_display([entity("state", None), entity("energy", "Wh")]) == ("energy",)


def test_basic_display_is_empty_without_power_or_energy():
    assert basic_display([entity("state", None), entity("temp", "°C")]) == ()
    assert basic_display([]) == ()


def test_basic_display_takes_the_first_power_not_the_largest():
    entities = [entity("a", "W"), entity("b", "kW"), entity("c", "W")]
    assert basic_display(entities) == ("a",)


def test_check_display_accepts_a_valid_list():
    assert check_display(["power", SUM_POWER], {"power", "state"}) == []
    assert check_display([], set()) == []


def test_check_display_knows_the_sum_without_a_point():
    assert check_display([SUM_POWER], set()) == []


def test_check_display_not_a_list():
    assert check_display("power", {"power"}) == ["not_a_list"]
    assert check_display(None, {"power"}) == ["not_a_list"]
    assert check_display({"power": 1}, {"power"}) == ["not_a_list"]


def test_check_display_too_many():
    points = {f"p{i}" for i in range(13)}
    assert check_display([f"p{i}" for i in range(13)], points) == ["too_many"]
    assert check_display([f"p{i}" for i in range(12)], points) == []


def test_check_display_not_text():
    assert check_display(["power", 3, ""], {"power"}) == ["not_text", "not_text"]


def test_check_display_duplicate():
    assert check_display(["power", "power"], {"power"}) == ["duplicate"]


def test_check_display_unknown_point():
    assert check_display(["power", "gone"], {"power"}) == ["unknown_point"]


def test_effective_display_chosen_drops_unknown_points():
    entities = [entity("a", "W"), entity("b", None)]
    result = effective_display(entities, ("a",), ["b", "gone", "a"])
    assert result.tokens == ("b", "a")
    assert result.source == "config"


def test_effective_display_chosen_but_all_unknown_is_empty_config():
    result = effective_display([entity("a", "W")], ("a",), ["gone"])
    assert result.tokens == ()
    assert result.source == "config"


def test_effective_display_chosen_empty_is_config():
    result = effective_display([entity("a", "W")], ("a",), [])
    assert (result.tokens, result.source) == ((), "config")


def test_effective_display_plugin_defaults():
    entities = [entity("a", "W"), entity("b", None)]
    result = effective_display(entities, ("b", "gone"), None)
    assert (result.tokens, result.source) == (("b",), "plugin")


def test_effective_display_falls_back_to_the_basic_rule():
    entities = [entity("b", None), entity("a", "W")]
    result = effective_display(entities, (), None)
    assert (result.tokens, result.source) == (("a",), "plugin")
    # defaults that are all unknown fall back, too
    assert effective_display(entities, ("gone",), None).tokens == ("a",)


def test_effective_display_available_with_and_without_the_sum():
    two = [entity("a", "W"), entity("b", "W"), entity("c", None)]
    assert effective_display(two, (), None).available == ("a", "b", "c", SUM_POWER)
    one = [entity("a", "W"), entity("b", None)]
    assert effective_display(one, (), None).available == ("a", "b")
    mixed = [entity("a", "W"), entity("b", "kW")]
    assert effective_display(mixed, (), None).available == ("a", "b", SUM_POWER)
    kilo = [entity("a", "kW"), entity("b", "kW")]
    assert effective_display(kilo, (), None).available == ("a", "b", SUM_POWER)


def test_effective_display_is_a_frozen_value():
    result = effective_display([], (), None)
    assert result == EffectiveDisplay(tokens=(), source="plugin", available=())


def test_a_plugin_without_display_defaults_gives_nothing():
    assert Plugin.display_defaults(None, [entity("a", "W")]) == ()


def test_effective_display_names_the_default_also_under_a_choice():
    entities = [entity("a", "W"), entity("b", None)]
    assert effective_display(entities, ("b",), ["a"]).defaults == ("b",)
    assert effective_display(entities, ("b",), None).defaults == ("b",)
    assert effective_display(entities, (), ["b"]).defaults == ("a",)  # the basic rule
