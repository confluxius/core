"""Every error code the API can answer has a text in both languages of the UI.

The API answers in English only; the UI translates by the key `error.<code>`. A code without
that key shows its English message to a person who works in German."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "src" / "confluxius" / "i18n" / "locales"
UI = ROOT / "ui" / "src" / "locales"
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def load(folder: Path, language: str) -> dict[str, str]:
    return json.loads((folder / f"{language}.json").read_text(encoding="utf-8"))


def server_codes() -> list[str]:
    prefix = "api.error."
    return sorted(k[len(prefix) :] for k in load(SERVER, "en") if k.startswith(prefix))


def test_every_api_error_code_has_a_german_and_an_english_text_in_the_ui():
    for language in ("de", "en"):
        ui = load(UI, language)
        missing = [code for code in server_codes() if f"error.{code}" not in ui]
        assert missing == [], f"{language}: no UI text for {missing}"


def test_the_ui_text_of_an_error_uses_the_parameters_the_server_text_names():
    for language in ("de", "en"):
        server, ui = load(SERVER, language), load(UI, language)
        for code in server_codes():
            wanted = set(PLACEHOLDER.findall(server[f"api.error.{code}"]))
            given = set(PLACEHOLDER.findall(ui.get(f"error.{code}", "")))
            assert given <= wanted, f"{language} {code}: {given - wanted} is not a parameter"


def issue_codes() -> list[str]:
    prefix = "config.error."
    return sorted(k[len(prefix) :] for k in load(SERVER, "en") if k.startswith(prefix))


def test_every_configuration_issue_has_a_text_and_a_hint_in_both_languages_of_the_ui():
    for language in ("de", "en"):
        ui = load(UI, language)
        missing = [c for c in issue_codes() if f"issue.{c}" not in ui]
        assert missing == [], f"{language}: no UI text for the issues {missing}"
        no_hint = [c for c in issue_codes() if f"issue_hint.{c}" not in ui]
        assert no_hint == [], f"{language}: no UI hint for the issues {no_hint}"


def test_the_ui_text_of_an_issue_uses_only_the_parameters_the_server_text_names():
    for language in ("de", "en"):
        server, ui = load(SERVER, language), load(UI, language)
        for code in issue_codes():
            for ui_key, server_key in (
                (f"issue.{code}", f"config.error.{code}"),
                (f"issue_hint.{code}", f"config.hint.{code}"),
            ):
                wanted = set(PLACEHOLDER.findall(server[server_key]))
                given = set(PLACEHOLDER.findall(ui.get(ui_key, "")))
                assert given <= wanted, f"{language} {ui_key}: {given - wanted} is not a parameter"
