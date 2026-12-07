import json

import pytest

from confluxius.i18n import CORE_LOCALES, Translator, missing_keys


def write(directory, language, entries):
    directory.mkdir(exist_ok=True)
    (directory / f"{language}.json").write_text(json.dumps(entries), encoding="utf-8")


def make_translator(tmp_path):
    locales = tmp_path / "locales"
    write(locales, "en", {"greeting": "Hello {name}", "only_english": "English only"})
    write(locales, "de", {"greeting": "Hallo {name}"})
    translator = Translator()
    translator.load_namespace("demo", locales)
    return translator


def test_translates_with_parameters_in_the_requested_language(tmp_path):
    translator = make_translator(tmp_path)
    assert translator.translate("demo.greeting", "de", name="Ada") == "Hallo Ada"


def test_falls_back_to_english_then_to_the_key(tmp_path):
    translator = make_translator(tmp_path)
    assert translator.translate("demo.only_english", "de") == "English only"
    assert translator.translate("demo.unknown", "de") == "demo.unknown"
    assert translator.translate("demo.greeting", "fr", name="Ada") == "Hello Ada"


def test_missing_parameter_keeps_the_placeholder_instead_of_raising(tmp_path):
    translator = make_translator(tmp_path)
    assert translator.translate("demo.greeting", "en") == "Hello {name}"


def test_namespaces_keep_identical_keys_apart(tmp_path):
    translator = make_translator(tmp_path)
    other = tmp_path / "other"
    write(other, "en", {"greeting": "Good day"})
    translator.load_namespace("plugin_x", other)
    assert translator.translate("plugin_x.greeting", "en") == "Good day"
    assert translator.translate("demo.greeting", "en", name="Ada") == "Hello Ada"


def test_broken_language_file_is_skipped(tmp_path):
    locales = tmp_path / "locales"
    write(locales, "en", {"greeting": "Hello"})
    (locales / "de.json").write_text("{broken", encoding="utf-8")
    translator = Translator()
    translator.load_namespace("demo", locales)
    assert translator.translate("demo.greeting", "de") == "Hello"


def test_missing_keys_lists_what_each_language_lacks(tmp_path):
    locales = tmp_path / "locales"
    write(locales, "en", {"a": "A", "b": "B"})
    write(locales, "de", {"a": "A"})
    assert missing_keys(locales) == {"de": ["b"]}


def test_core_language_files_are_complete():
    assert missing_keys(CORE_LOCALES) == {"de": []}
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    assert translator.translate("core.language.name", "de") == "Deutsch"


def test_malformed_placeholder_is_logged_and_text_returned(tmp_path, caplog):
    (tmp_path / "en.json").write_text('{"k": "broken {"}', encoding="utf-8")
    translator = Translator()
    translator.load_namespace("ns", tmp_path)
    assert translator.translate("ns.k", "en", x=1) == "broken {"
    assert "ns.k" in caplog.text


def test_missing_reference_file_is_an_error(tmp_path):
    (tmp_path / "de.json").write_text("{}", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        missing_keys(tmp_path)
