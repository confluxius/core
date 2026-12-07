"""The export selection of a target: its form, what it allows and how a change is stored."""

import pytest

from confluxius.config import CORE_CROSS_CHECKS, load_config
from confluxius.core.export_selection import (
    ExportSelection,
    changed_selection,
    new_selection,
    selection_problem,
)
from confluxius.core.registry import device_uid
from confluxius.i18n import CORE_LOCALES, Translator


def test_a_device_without_an_entry_follows_the_switch():
    assert ExportSelection.from_entry({"new_devices": True}).allows("m:a", "p")
    assert not ExportSelection.from_entry({"new_devices": False}).allows("m:a", "p")


def test_no_block_is_no_selection():
    assert ExportSelection.from_entry(None) is None
    assert selection_problem(None) is None


def test_all_none_and_chosen_points():
    raw = {"new_devices": True, "devices": {"m:a": "all", "m:b": "none", "m:c": ["p"]}}
    selection = ExportSelection.from_entry(raw)
    assert selection.allows("m:a", "later") and not selection.allows("m:b", "p")
    assert selection.allows("m:c", "p") and not selection.allows("m:c", "later")


def test_an_empty_list_sends_nothing():
    selection = ExportSelection.from_entry({"new_devices": True, "devices": {"m:a": []}})
    assert not selection.allows("m:a", "p")


@pytest.mark.parametrize(
    "raw",
    [
        "all",
        [],
        {},
        {"new_devices": "yes"},
        {"new_devices": True, "device": {}},
        {"new_devices": True, "devices": []},
        {"new_devices": True, "devices": {"": "all"}},
        {"new_devices": True, "devices": {1: "all"}},
        # not the form of a device id: it would match no device, which then counts as new
        {"new_devices": True, "devices": {"nocolon": "none"}},
        {"new_devices": True, "devices": {"m:a:power": "none"}},
        {"new_devices": True, "devices": {"m: a": "none"}},
        {"new_devices": True, "devices": {":a": "none"}},
        {"new_devices": True, "devices": {"m:": "none"}},
        {"new_devices": True, "devices": {"m:a": "All"}},
        {"new_devices": True, "devices": {"m:a": [1]}},
        {"new_devices": True, "devices": {"m:a": [""]}},
        {"new_devices": True, "devices": {"m:a": ["p", "p"]}},
    ],
)
def test_what_is_wrong_never_means_everything(raw):
    assert selection_problem(raw)
    with pytest.raises(ValueError):
        ExportSelection.from_entry(raw)


def test_the_first_block_keeps_every_known_device_as_it_was():
    got = changed_selection(None, {"new_devices": False, "devices": {"m:b": []}}, ["m:a", "m:b"])
    assert got == {"new_devices": False, "devices": {"m:a": "all", "m:b": "none"}}


def test_a_first_block_without_a_switch_lets_new_devices_through():
    got = changed_selection(None, {"devices": {"m:a": "none"}}, ["m:a", "m:b"])
    assert got == {"new_devices": True, "devices": {"m:a": "none", "m:b": "all"}}


def test_moving_the_switch_moves_no_known_device():
    old = {"new_devices": False, "devices": {"m:a": ["p"]}}
    got = changed_selection(old, {"new_devices": True}, ["m:a", "m:b"])
    assert got == {"new_devices": True, "devices": {"m:a": ["p"], "m:b": "none"}}


def test_without_a_move_of_the_switch_nothing_is_written_for_other_devices():
    old = {"new_devices": True, "devices": {}}
    got = changed_selection(old, {"devices": {"m:a": ["q", "p"]}}, ["m:a", "m:b"])
    assert got == {"new_devices": True, "devices": {"m:a": ["p", "q"]}}


def test_a_change_leaves_the_current_block_as_it_was():
    old = {"new_devices": True, "devices": {"m:a": ["p"]}}
    changed_selection(old, {"new_devices": False, "devices": {"m:a": "all"}}, ["m:b"])
    assert old == {"new_devices": True, "devices": {"m:a": ["p"]}}


BASE = (
    "resources:\n"
    "  - {id: bus1, kind: serial, device: COM3, adapter: modbus_rtu}\n"
    "integrations:\n"
    "  - id: a\n    plugin: x\n    connection: {resource: bus1, address: 1}\n"
)


def findings(tmp_path, extra):
    path = tmp_path / "confluxius.yaml"
    path.write_text(BASE + extra, encoding="utf-8")
    result = load_config(path, cross_checks=CORE_CROSS_CHECKS)
    return {(issue.path, issue.code) for issue in result.issues}


def test_a_wrong_selection_in_the_file_is_a_finding(tmp_path):
    found = findings(tmp_path, "    export_selection: {new_devices: 'yes'}\n")
    assert found == {(("integrations", 0, "export_selection"), "export_selection_invalid")}


@pytest.mark.parametrize(
    "extra",
    ["", "    export_selection: {new_devices: false, devices: {'m:a': all, 'm:b': [p]}}\n"],
)
def test_a_valid_selection_and_none_at_all_are_fine(tmp_path, extra):
    assert findings(tmp_path, extra) == set()


def test_a_quoted_device_id_is_one():
    raw = {"new_devices": True, "devices": {device_uid("meter", "a b/c:d"): "none"}}
    assert selection_problem(raw) is None


@pytest.mark.parametrize("extra", ["    export_selection:\n", "    export_selection: null\n"])
def test_an_empty_selection_in_the_file_never_means_everything(tmp_path, extra):
    # for example when every line under the key is commented out
    found = findings(tmp_path, extra)
    assert found == {(("integrations", 0, "export_selection"), "export_selection_invalid")}


def test_the_finding_has_english_and_german_text():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    for kind in ("error", "hint"):
        key = f"core.config.{kind}.export_selection_invalid"
        assert translator.translate(key, "en") != key
        assert translator.translate(key, "de") != translator.translate(key, "en")


def test_new_selection_follows_the_switch():
    chosen = {"new_devices": False, "devices": {"m:a": ["p"]}}
    assert new_selection(chosen, ["m:a", "m:b"]) == {
        "new_devices": False,
        "devices": {"m:a": ["p"], "m:b": "none"},
    }
    assert new_selection({**chosen, "new_devices": True}, ["m:a", "m:b"]) == {
        "new_devices": True,
        "devices": {"m:a": ["p"], "m:b": "all"},
    }


def test_new_selection_stores_lists_sorted_and_an_empty_one_as_none():
    chosen = {"new_devices": True, "devices": {"m:a": ["q", "p"], "m:b": []}}
    assert new_selection(chosen, [])["devices"] == {"m:a": ["p", "q"], "m:b": "none"}
