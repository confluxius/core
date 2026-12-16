"""The contract kit asks for a German and an English text of every state of a switch."""

import json

from plugin_factory import make_plugin
from test_profile_write_spec import profile_text

from confluxius.plugins.contract import check_plugin, errors

LOCALES = {"name": "Dev", "description": "Device", "entity.p": "P", "entity.r": "R"}
WRITE = "{minimum: 0, maximum: 1, values: [0, 1], min_interval_seconds: 60}"


def make_device(tmp_path, en, de, write=WRITE):
    directory = make_plugin(tmp_path, "dev", "device", locales=LOCALES)
    (directory / "profiles").mkdir()
    (directory / "profiles" / "w.yaml").write_text(profile_text(write=write), encoding="utf-8")
    (directory / "locales" / "en.json").write_text(json.dumps({**LOCALES, **en}), encoding="utf-8")
    (directory / "locales" / "de.json").write_text(json.dumps({**LOCALES, **de}), encoding="utf-8")
    return directory


def finding_codes(directory):
    return [f.code for f in errors(check_plugin(directory))]


def test_switch_states_need_texts(tmp_path):
    directory = make_device(tmp_path, en={}, de={"value.p.0": "Aus", "value.p.1": "Ein"})
    found = [f for f in errors(check_plugin(directory)) if f.code == "write_state_text_missing"]
    assert len(found) == 2
    assert "locales/en.json" in found[0].detail and "value.p.0" in found[0].detail


def test_complete_switch_texts_pass(tmp_path):
    texts = {"value.p.0": "x", "value.p.1": "y"}
    assert finding_codes(make_device(tmp_path, en=texts, de=texts)) == []


def test_plugin_wide_texts_count(tmp_path):
    texts = {"value.0": "x", "value.1": "y"}
    assert finding_codes(make_device(tmp_path, en=texts, de=texts)) == []


def test_missing_german_text_is_found(tmp_path):
    texts = {"value.p.0": "x", "value.p.1": "y"}
    directory = make_device(tmp_path, en=texts, de={"value.p.0": "x"})
    assert finding_codes(directory) == ["write_state_text_missing"]


def test_numeric_ranges_need_no_texts(tmp_path):
    write = "{minimum: 0, maximum: 5000, step: 1, min_interval_seconds: 60}"
    assert finding_codes(make_device(tmp_path, en={}, de={}, write=write)) == []
