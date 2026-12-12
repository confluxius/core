"""Every code a bundled profile maps a device value to has a German and an English text."""

import re

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.i18n import Translator, value_texts
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profiles

CODE = re.compile(r"[a-z][a-z0-9_]*")
# texts that are the same word as their code in German too
SAME_AS_CODE = {"agm", "bypass", "mpp", "soltaro", "weco"}  # brands and loanwords


def plugins_with_profiles():
    return sorted(d.name for d in BUILTIN_ROOT.iterdir() if (d / "profiles").is_dir())


def codes(plugin):
    """(profile, point, code) of every map value that looks like a code."""
    profiles, problems = load_profiles(
        BUILTIN_ROOT / plugin / "profiles", default_catalog(), allow_unverified=True
    )
    assert not problems, plugin
    for profile in profiles:
        for point in profile.points.values():
            values = point.stages.get("map", {}).get("values", {})
            for code in sorted({str(v) for v in values.values()}):
                if CODE.fullmatch(code):
                    yield profile.key, point.name, code


def translator_of(plugin, language):
    """A translator with only `language`: a missing German text must not fall back to English."""
    translator = Translator(fallback=language)
    translator.load_namespace(f"plugin.{plugin}", BUILTIN_ROOT / plugin / "locales")
    return translator


@pytest.mark.parametrize("plugin", plugins_with_profiles())
@pytest.mark.parametrize("language", ["de", "en"])
def test_every_choice_code_has_texts(plugin, language):
    translator = translator_of(plugin, language)
    missing = [
        f"{plugin}/{profile}/{point}/{code}"
        for profile, point, code in codes(plugin)
        if code not in value_texts(translator, plugin, point, language)
    ]
    assert not missing, f"{language}: {missing}"


@pytest.mark.parametrize("plugin", plugins_with_profiles())
def test_german_texts_are_not_the_codes(plugin):
    translator = translator_of(plugin, "de")
    same = [
        f"{plugin}/{point}/{code}"
        for _, point, code in codes(plugin)
        if code not in SAME_AS_CODE
        and value_texts(translator, plugin, point, "de").get(code, "").lower() == code
    ]
    assert not same
