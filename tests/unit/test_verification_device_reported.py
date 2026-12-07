"""The verification level `device_reported`: only profiles built in code carry it (8b2)."""

from dataclasses import replace
from pathlib import Path

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugin_api import API_VERSION, Verification
from confluxius.plugins.profiles import load_profile

EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "plugins"
    / "example_device"
    / "profiles"
    / "ex_1000.yaml"
)


def loaded(tmp_path, verification, *, allow):
    text = EXAMPLE.read_text(encoding="utf-8").replace(
        "verification: field_tested", f"verification: {verification}"
    )
    path = tmp_path / "p.yaml"
    path.write_text(text, encoding="utf-8")
    return load_profile(path, default_catalog(), allow_unverified=allow)


def test_device_reported_profile_exposes_write_points(tmp_path):
    profile, problems = loaded(tmp_path, "field_tested", allow=False)
    assert problems == []
    reported = replace(profile, verification=Verification.DEVICE_REPORTED)

    assert reported.writable is True
    assert reported.write_points() == profile.write_points() != {}


def test_unverified_profile_still_exposes_none(tmp_path):
    profile, _ = loaded(tmp_path, "field_tested", allow=False)

    assert replace(profile, verification=Verification.UNVERIFIED).write_points() == {}


@pytest.mark.parametrize("allow", [False, True])
def test_a_yaml_profile_cannot_claim_device_reported(tmp_path, allow):
    profile, problems = loaded(tmp_path, "device_reported", allow=allow)

    assert profile is None
    assert [p.path for p in problems] == [("verification",)]


def test_api_version_is_0_13_0():
    assert API_VERSION == "0.29.0"
