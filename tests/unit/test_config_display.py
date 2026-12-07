import pytest

from confluxius.config import CORE_CROSS_CHECKS, load_config
from confluxius.core.readplan import instance_display
from confluxius.i18n import CORE_LOCALES, Translator

BASE = (
    "resources:\n"
    "  - {id: bus1, kind: serial, device: COM3, adapter: modbus_rtu}\n"
    "integrations:\n"
    "  - id: a\n    plugin: x\n    connection: {resource: bus1, address: 1}\n"
)


def codes(tmp_path, extra):
    path = tmp_path / "confluxius.yaml"
    path.write_text(BASE + extra, encoding="utf-8")
    result = load_config(path, cross_checks=CORE_CROSS_CHECKS)
    return {(issue.path, issue.code, tuple(issue.params.items())) for issue in result.issues}


PATH = ("integrations", 0, "devices", "d", "display")


def test_a_valid_display_and_an_empty_one_are_fine(tmp_path):
    assert codes(tmp_path, "    devices: {d: {display: [relay_0, 'sum:power']}}\n") == set()
    assert codes(tmp_path, "    devices: {d: {display: []}}\n") == set()


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("relay_0", "not_a_list"),
        ("[1]", "not_text"),
        ("[a, a]", "duplicate"),
        ("[" + ", ".join(f"p{n}" for n in range(13)) + "]", "too_many"),
    ],
)
def test_an_invalid_display_is_one_finding(tmp_path, value, reason):
    found = codes(tmp_path, f"    devices: {{d: {{display: {value}}}}}\n")
    assert found == {(PATH, "display_invalid", (("reason", reason),))}


def test_an_unknown_key_under_a_device_stays_condition_invalid(tmp_path):
    found = codes(tmp_path, "    devices: {d: {colour: red}}\n")
    assert {(path, code) for path, code, _ in found} == {
        (("integrations", 0, "devices", "d", "colour"), "condition_invalid")
    }


def test_instance_display_reads_the_lists_per_device():
    entry = {
        "devices": {
            "shelly-1": {"display": ["relay_0", "power_0"]},
            "other": {"schedules": []},
            "empty": {"display": []},
        }
    }
    assert instance_display(entry) == {
        "device_display": {"shelly-1": ("relay_0", "power_0"), "empty": ()}
    }
    assert instance_display({}) == {"device_display": {}}


def test_display_invalid_has_english_and_german_text():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    for kind in ("error", "hint"):
        key = f"core.config.{kind}.display_invalid"
        assert translator.translate(key, "en") != key
        assert translator.translate(key, "de") != translator.translate(key, "en")
