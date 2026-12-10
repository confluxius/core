"""The texts of a profile in the list of the wizard: title, hint and group from the plugin."""

import json
import shutil
from pathlib import Path

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import SetupService

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"
NAMESPACE = "plugin.example_device"
TEXTS = {
    "de": {
        "profile.ex_1000.name": "Beispiel EX-1000",
        "profile.ex_1000.hint": "einphasig, ohne Akku",
        "profile.ex_1000.group": "Einphasig",
    },
    "en": {
        "profile.ex_1000.name": "Example EX-1000",
        "profile.ex_1000.hint": "single phase, no battery",
        "profile.ex_1000.group": "Single phase",
    },
}


def service_of(tmp_path, texts=True):
    root = tmp_path / "plugins"
    shutil.copytree(EXAMPLES / "example_device", root / "example_device")
    if texts:
        for language, added in TEXTS.items():
            file = root / "example_device" / "locales" / f"{language}.json"
            current = json.loads(file.read_text(encoding="utf-8"))
            file.write_text(json.dumps({**current, **added}), encoding="utf-8")
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT, root])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=True)
    (tmp_path / "config").mkdir()

    async def ports():
        return []

    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: {"language": "de", "plugins": {"search_paths": []}},
        clock=FakeClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
    )
    candidate = next(c for c in candidates if c.manifest.id == "example_device")
    return service, candidate.profiles[0]


@pytest.mark.parametrize("language", ["de", "en"])
def test_a_profile_is_shown_with_its_translated_texts(tmp_path, language):
    service, profile = service_of(tmp_path)
    shown = service._profile_shown(profile, NAMESPACE, language)
    assert (shown["title"], shown["hint"], shown["group"]) == (
        TEXTS[language]["profile.ex_1000.name"],
        TEXTS[language]["profile.ex_1000.hint"],
        TEXTS[language]["profile.ex_1000.group"],
    )


def test_a_profile_without_texts_falls_back_to_manufacturer_and_model(tmp_path):
    service, profile = service_of(tmp_path, texts=False)
    shown = service._profile_shown(profile, NAMESPACE, "de")
    assert (shown["title"], shown["hint"], shown["group"]) == ("Example EX-1000", "", "")


def test_a_profile_with_only_a_name_has_no_hint_and_no_group(tmp_path):
    service, profile = service_of(tmp_path, texts=False)
    file = tmp_path / "plugins" / "example_device" / "locales" / "de.json"
    service._translator.load_namespace(NAMESPACE, file.parent)  # again, with the name added below
    current = json.loads(file.read_text(encoding="utf-8"))
    file.write_text(json.dumps({**current, "profile.ex_1000.name": "Nur Name"}), encoding="utf-8")
    service._translator.load_namespace(NAMESPACE, file.parent)
    shown = service._profile_shown(profile, NAMESPACE, "de")
    assert (shown["title"], shown["hint"], shown["group"]) == ("Nur Name", "", "")


@pytest.mark.parametrize(
    ("plugin", "profile", "produces"),
    [("schueco_inverter", "sgi_3502", True), ("daly_bms", "bms", False), ("eastron", None, False)],
)
def test_a_profile_says_whether_it_produces_solar_power(plugin, profile, produces):
    candidates = find_plugins([BUILTIN_ROOT])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, Translator(), default_catalog(), allow_unverified=True)
    found = next(c for c in candidates if c.manifest.id == plugin).profiles
    chosen = next(p for p in found if profile is None or p.key == profile)
    assert SetupService._profile(chosen)["produces_pv"] is produces


def test_the_other_keys_stay(tmp_path):
    service, profile = service_of(tmp_path)
    shown = service._profile_shown(profile, NAMESPACE, "de")
    base = SetupService._profile(profile)
    assert {key: shown[key] for key in base} == base
    assert shown["verification"] == "field_tested"
