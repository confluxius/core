"""Identification points and firmware ranges per point in the device profile (API 0.9)."""

import json
from pathlib import Path

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugin_api import API_VERSION
from confluxius.plugins.profiles import load_profile

BASE = """\
manufacturer: Example
model: EX-1000
verification: field_tested
{identify}
points:
  model_text:
    helper: true
    stages: {{decode: {{type: string}}}}
  firmware_text:
    helper: true
    stages: {{decode: {{type: string}}}}
  serial_text:
    helper: true
    stages: {{decode: {{type: string}}}}
  battery_power:
    entity: {{name: entity.battery_power, entity_type: sensor, measurement_class: power, unit: W,
             role: battery_power, sign_convention: positive_charge}}
    stages: {{decode: {{type: s16}}}}
{firmware}
variants:
  modbus:
    transport: modbus
    addressing: register
    points:
{addresses}
"""

IDENTIFY = r"""identify:
  model: {point: model_text, pattern: "EX-1000.*"}
  firmware: {point: firmware_text, pattern: "V(\\d+)\\.(\\d+)"}
  serial: {point: serial_text}
"""

ADDRESSES = """\
      model_text: {address: 100, length: 8}
      firmware_text: {address: 110, length: 4}
      serial_text: {address: 120, length: 8}
      battery_power: {address: 200}
"""

POINT_FIRMWARE = """\
    firmware: {from: "2.0", to: null}
"""


def build(tmp_path: Path, *, identify=IDENTIFY, firmware="", addresses=ADDRESSES):
    # `firmware` is the text of an optional line under battery_power (4-space indent)
    text = BASE.format(identify=identify, firmware=firmware, addresses=addresses)
    path = tmp_path / "ex_1000.yaml"
    path.write_text(text, encoding="utf-8")
    return load_profile(path, default_catalog(), allow_unverified=False)


def codes(problems):
    return [(p.code, p.path) for p in problems]


def test_point_firmware_range_loaded(tmp_path):
    profile, problems = build(tmp_path, firmware=POINT_FIRMWARE)
    assert problems == []
    point = profile.points["battery_power"]
    assert point.firmware_from == "2.0"
    assert point.firmware_to is None


def test_identify_loaded(tmp_path):
    profile, problems = build(tmp_path)
    assert problems == []
    identify = profile.identify
    assert identify.model_point == "model_text"
    assert identify.model_pattern == "EX-1000.*"
    assert identify.firmware_point == "firmware_text"
    assert identify.firmware_pattern == r"V(\d+)\.(\d+)"
    assert identify.serial_point == "serial_text"


def test_profile_without_identify_has_none(tmp_path):
    profile, problems = build(tmp_path, identify="")
    assert problems == []
    assert profile.identify is None


def test_identify_point_must_be_helper(tmp_path):
    identify = "identify:\n  model: {point: battery_power}\n"
    _, problems = build(tmp_path, identify=identify)
    assert ("identify_point_not_helper", ("identify", "model", "point")) in codes(problems)


def test_identify_point_must_be_addressed(tmp_path):
    addresses = ADDRESSES.replace("      serial_text: {address: 120, length: 8}\n", "")
    _, problems = build(tmp_path, addresses=addresses)
    assert codes(problems) == [("identify_point_not_addressed", ("variants", "modbus", "points"))]


def test_identify_point_may_be_unsupported(tmp_path):
    addresses = ADDRESSES.replace("      serial_text: {address: 120, length: 8}\n", "")
    addresses += "    unsupported: [serial_text]\n"
    profile, problems = build(tmp_path, addresses=addresses)
    assert problems == []
    assert profile is not None


def test_identify_unknown_point(tmp_path):
    identify = "identify:\n  model: {point: nowhere}\n"
    _, problems = build(tmp_path, identify=identify)
    assert ("unknown_point", ("identify", "model", "point")) in codes(problems)


@pytest.mark.parametrize("pattern", ["(", "a" * 201])
def test_identify_bad_pattern(tmp_path, pattern):
    identify = f'identify:\n  model: {{point: model_text, pattern: "{pattern}"}}\n'
    _, problems = build(tmp_path, identify=identify)
    assert codes(problems) == [("pattern_invalid", ("identify", "model", "pattern"))]


def test_firmware_pattern_without_group_is_invalid(tmp_path):
    identify = 'identify:\n  firmware: {point: firmware_text, pattern: "V2"}\n'
    _, problems = build(tmp_path, identify=identify)
    assert codes(problems) == [("pattern_invalid", ("identify", "firmware", "pattern"))]


def test_model_pattern_may_have_no_group(tmp_path):
    identify = 'identify:\n  model: {point: model_text, pattern: "EX.*"}\n'
    _, problems = build(tmp_path, identify=identify)
    assert problems == []


def test_point_firmware_bounds_must_be_readable(tmp_path):
    firmware = '    firmware: {from: "abc"}\n'
    _, problems = build(tmp_path, firmware=firmware)
    assert codes(problems) == [
        ("firmware_invalid", ("points", "battery_power", "firmware", "from"))
    ]


def test_point_firmware_from_after_to(tmp_path):
    firmware = '    firmware: {from: "2.0", to: "1.0"}\n'
    _, problems = build(tmp_path, firmware=firmware)
    assert codes(problems) == [("firmware_invalid", ("points", "battery_power", "firmware"))]


def test_point_firmware_equal_bounds_are_fine(tmp_path):
    firmware = '    firmware: {from: "2.0", to: "2"}\n'
    _, problems = build(tmp_path, firmware=firmware)
    assert problems == []


def test_profile_codes_translated():
    root = Path(__file__).resolve().parents[2] / "src" / "confluxius" / "i18n" / "locales"
    for language in ("en", "de"):
        texts = json.loads((root / f"{language}.json").read_text(encoding="utf-8"))
        for code in (
            "identify_point_not_helper",
            "identify_point_not_addressed",
            "pattern_invalid",
            "firmware_invalid",
        ):
            assert texts.get(f"profile.error.{code}"), (language, code)


def test_api_version_is_0_9_0():
    assert API_VERSION == "0.31.0"


def test_identify_pattern_needs_its_point(tmp_path):
    identify = 'identify:\n  model: {pattern: "EX.*"}\n'
    _, problems = build(tmp_path, identify=identify)
    assert codes(problems) == [("required", ("identify", "model", "point"))]


def test_test_case_without_point_is_required(tmp_path):
    build(tmp_path)
    path = tmp_path / "ex_1000.yaml"
    path.write_text(
        path.read_text(encoding="utf-8")
        + "test_cases:"
        + chr(10)
        + "  - {variant: modbus, raw: {battery_power: [1]}, expected: '1'}"
        + chr(10),
        encoding="utf-8",
    )
    _, problems = load_profile(path, default_catalog(), allow_unverified=False)
    assert codes(problems) == [("required", ("test_cases", 0, "point"))]
