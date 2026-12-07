"""Entity names in the platform language, as export plugins see them."""

import json

from confluxius.app import entity_namer
from confluxius.core.catalog import default_catalog
from confluxius.core.registry import EntityOverrides, Registry, entity_uid
from confluxius.i18n import Translator
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType


def setup(tmp_path):
    for language, text in (("en", "Switch {channel} current"), ("de", "Schalter {channel} Strom")):
        (tmp_path / f"{language}.json").write_text(
            json.dumps({"shelly.point.switch_current": text}), encoding="utf-8"
        )
    translator = Translator()
    translator.load_namespace("plugin.shelly", tmp_path)
    registry = Registry(default_catalog())
    device = registry.add_device("shelly", "D48A", name="Plug")
    registry.sync_entities(
        device.uid,
        (
            EntityDescription(
                point="switch_0_current",
                name="shelly.point.switch_current",
                entity_type=EntityType.SENSOR,
                measurement_class="current",
                unit="A",
                name_params={"channel": "0"},
            ),
        ),
    )
    return translator, registry, registry.entity(entity_uid("shelly", "D48A", "switch_0_current"))


def test_plugin_text_in_the_platform_language(tmp_path):
    translator, registry, record = setup(tmp_path)
    assert entity_namer(registry, translator, "de")(record) == "Schalter 0 Strom"
    assert entity_namer(registry, translator, "en")(record) == "Switch 0 current"


def test_the_users_name_wins(tmp_path):
    translator, registry, record = setup(tmp_path)
    registry.set_overrides(record.uid, EntityOverrides(name="Kaffeemaschine"))
    assert entity_namer(registry, translator, "de")(registry.entity(record.uid)) == "Kaffeemaschine"


def test_unknown_text_falls_back_to_the_key(tmp_path):
    _translator, registry, record = setup(tmp_path)
    assert entity_namer(registry, Translator(), "de")(record) == "shelly.point.switch_current"


def test_the_language_may_change_while_the_namer_lives(tmp_path):
    translator, registry, record = setup(tmp_path)
    language = ["de"]
    namer = entity_namer(registry, translator, lambda: language[0])
    assert namer(record) == "Schalter 0 Strom"
    language[0] = "en"
    assert namer(record) == "Switch 0 current"
