"""The language a platform starts with when nobody chose one: the one of the device."""

import pytest

from confluxius.config.validation import CORE_SCHEMA, device_language


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"LANG": "de_DE.UTF-8"}, "de"),
        ({"LANG": "en_US.UTF-8"}, "en"),
        ({"LANG": "fr_FR.UTF-8"}, "en"),
        ({"LC_ALL": "de_AT.UTF-8", "LANG": "en_US.UTF-8"}, "de"),
        ({"LC_MESSAGES": "de_CH", "LANG": "en_US.UTF-8"}, "de"),
        ({"LANG": "C"}, "en"),
        ({"LANG": "C.UTF-8"}, "en"),
        ({}, "en"),
    ],
)
def test_device_language_follows_the_locale_variables(env, expected):
    assert device_language(env) == expected


def test_the_schema_default_is_the_device_language():
    assert CORE_SCHEMA.fields["language"].default == device_language()


def test_a_language_in_the_yaml_file_is_ignored(tmp_path, caplog):
    from confluxius.config.validation import load_config

    path = tmp_path / "confluxius.yaml"
    path.write_text("language: de\nname: Haus\n", encoding="utf-8")
    other = "en" if device_language() == "de" else "de"
    path.write_text(f"language: {other}\nname: Haus\n", encoding="utf-8")
    result = load_config(path)
    assert result.ok, result.issues
    assert result.config["language"] == device_language()
    assert result.config["name"] == "Haus"
    assert "language" in caplog.text


@pytest.mark.parametrize(
    ("name", "expected"), [("de-DE", "de"), ("de-AT", "de"), ("en-US", "en"), ("", "en")]
)
def test_without_variables_the_real_environment_asks_windows(monkeypatch, name, expected):
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr("confluxius.config.validation._windows_locale", lambda: name)
    assert device_language() == expected


def test_a_given_environment_never_asks_windows(monkeypatch):
    monkeypatch.setattr("confluxius.config.validation._windows_locale", lambda: "de-DE")
    assert device_language({}) == "en"
