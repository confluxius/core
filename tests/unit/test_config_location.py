import pytest

from confluxius.config import CORE_CROSS_CHECKS, load_config
from confluxius.i18n import CORE_LOCALES, Translator

LOCATION = "location: {latitude: 52.52, longitude: 13.405, timezone: Europe/Berlin}\n"
INTEGRATION = (
    "integrations:\n"
    "  - id: wr\n"
    "    plugin: example_service\n"
    "    availability: {offline_at_night: true}\n"
)


def load(tmp_path, text):
    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path, cross_checks=CORE_CROSS_CHECKS)


def codes(result):
    return [(issue.path, issue.code) for issue in result.issues]


def test_only_latitude_is_incomplete(tmp_path):
    result = load(tmp_path, "location: {latitude: 52.5}\n")
    assert codes(result) == [(("location",), "location_incomplete")]


def test_only_longitude_is_incomplete(tmp_path):
    result = load(tmp_path, "location: {longitude: 13.4, timezone: Europe/Berlin}\n")
    assert codes(result) == [(("location",), "location_incomplete")]


def test_directory_name_is_no_time_zone(tmp_path):
    result = load(tmp_path, "location: {timezone: Europe}\n")
    assert codes(result) == [(("location", "timezone"), "timezone_unknown")]


def test_night_without_location_is_refused(tmp_path):
    result = load(tmp_path, INTEGRATION)
    assert codes(result) == [
        (("integrations", 0, "availability", "offline_at_night"), "requires_location")
    ]


def test_night_with_only_a_timezone_is_refused(tmp_path):
    result = load(tmp_path, "location: {timezone: Europe/Berlin}\n" + INTEGRATION)
    assert [code for _, code in codes(result)] == ["requires_location"]


def test_valid_night_configuration(tmp_path):
    result = load(tmp_path, LOCATION + INTEGRATION)
    assert result.ok
    assert result.config["integrations"][0]["availability"] == {
        "offline_at_night": True,
        "after_sunset_minutes": 0,
        "before_sunrise_minutes": 0,
        "night_interval_seconds": 300,
    }
    assert result.config["location"]["elevation"] == 0


def test_defaults_without_location(tmp_path):
    result = load(tmp_path, "language: en\n")
    assert result.ok
    assert result.config["location"] == {
        "latitude": None,
        "longitude": None,
        "elevation": 0,
        "timezone": None,
    }


def test_ranges_are_checked(tmp_path):
    result = load(tmp_path, "location: {latitude: 91, longitude: 0, timezone: UTC}\n")
    assert [code for _, code in codes(result)] == ["too_large"]


@pytest.mark.parametrize("code", ["location_incomplete", "timezone_unknown", "requires_location"])
def test_location_codes_translated(code):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    for language in ("en", "de"):
        for kind in ("error", "hint"):
            key = f"core.config.{kind}.{code}"
            assert translator.translate(key, language) != key
