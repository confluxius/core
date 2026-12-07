"""The pause between two requests that a profile asks for, and what a connection makes of it."""

from test_profiles import EXAMPLE

from confluxius.core.catalog import default_catalog
from confluxius.plugins.profiles import load_profile, variant_pause

MODBUS_HEAD = "    transport: modbus\n    addressing: register\n"


def profile_with(tmp_path, setup="    setup: {min_pause_seconds: 0.85}\n"):
    text = EXAMPLE.replace(MODBUS_HEAD, MODBUS_HEAD + setup, 1)
    path = tmp_path / "ex_1000.yaml"
    path.write_text(text, encoding="utf-8")
    profile, problems = load_profile(path, default_catalog(), allow_unverified=False)
    assert problems == []
    return profile


def test_the_variant_by_name(tmp_path):
    profile = profile_with(tmp_path)
    assert variant_pause([profile], "ex_1000", "modbus") == 0.85


def test_a_variant_without_a_pause_has_none(tmp_path):
    profile = profile_with(tmp_path)
    assert variant_pause([profile], "ex_1000", "http") is None


def test_the_only_variant_needs_no_name(tmp_path):
    profile = profile_with(tmp_path)
    only = type(profile)(
        **{
            **{f: getattr(profile, f) for f in profile.__slots__},
            "variants": {"modbus": profile.variants["modbus"]},
        }
    )
    assert variant_pause([only], "ex_1000", "") == 0.85
    assert variant_pause([profile], "ex_1000", "") is None  # two variants and no name


def test_an_unknown_profile_or_variant_has_none(tmp_path):
    profile = profile_with(tmp_path)
    assert variant_pause([profile], "other", "modbus") is None
    assert variant_pause([profile], "ex_1000", "other") is None
    assert variant_pause([], "ex_1000", "modbus") is None
