"""The German texts speak to the user with "Sie" and call a password "Passwort"."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCALES = sorted(
    path
    for base in ("src", "ui/src", "examples")
    for path in (ROOT / base).rglob("de.json")
    if "node_modules" not in path.parts and "ui_dist" not in path.parts
)
# The informal address: the pronouns, and the commands of the "du" form at the start of a
# sentence or after "oder"/"und" ("Prüfe die Adresse", "oder lade die Seite neu").
_COMMANDS = (
    "Prüfe|Wähle|Trage|Lege|Schalte|Öffne|Klicke|Lade|Starte|Speichere|Entferne|Verwende|Setze"
    "|Gib|Nimm|Stelle|Beachte|Achte|Lass|Melde|Geh|Nutze|Benutze|Kopiere|Vergib|Ändere|Warte"
    "|Erstelle|Lies|Schreibe|Ergänze|Rufe|Versuche|Kürze|Markiere|Beginne|Behalte|Rechne|Stecke"
)
INFORMAL = re.compile(
    r"\b(?:[Dd]u|[Dd]ich|[Dd]ir|[Dd]ein(?:e[mnrs]?)?)\b"
    rf"|(?:^|(?<=[.!?:…;] )|(?<=\bBitte ))(?:{_COMMANDS})\b(?! Sie)"
    rf"|(?<![\wäöüß-])(?:{_COMMANDS.lower()}|übernimm)(?![\wäöüß-])(?! Sie)"
    # nouns in German are capitals, so these two need what follows them
    r"|\bÜbernimm\b|\bGrenze (?:die|den|das)\b"
)


def texts(node, path=""):
    if isinstance(node, str):
        yield path, node
        return
    items = (
        node.items()
        if isinstance(node, dict)
        else enumerate(node)
        if isinstance(node, list)
        else ()
    )
    for key, child in items:
        yield from texts(child, f"{path}.{key}" if path else str(key))


def test_the_locales_are_found():
    names = {path.relative_to(ROOT).as_posix() for path in LOCALES}
    assert {"ui/src/locales/de.json", "src/confluxius/i18n/locales/de.json"} <= names


@pytest.mark.parametrize("locale", LOCALES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_informal_address(locale):
    found = [
        f"{key} = {value}"
        for key, value in texts(json.loads(locale.read_text(encoding="utf-8")))
        if INFORMAL.search(value)
    ]
    assert not found, "\n".join(found)


# docs/superpowers is the record of how things were planned: it stays as it was written
MANUALS = sorted(
    [
        path
        for folder in ("admin", "api", "plugin-entwickler")
        for path in (ROOT / "docs" / folder).rglob("*.md")
    ]
    + list(ROOT.glob("*.md"))
)


@pytest.mark.parametrize("path", MANUALS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_the_manuals_do_not_say_du(path):
    found = [
        f"{number}: {line.strip()[:120]}"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if INFORMAL.search(line)
    ]
    assert not found, chr(10).join(found)


@pytest.mark.parametrize("path", LOCALES + MANUALS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_a_password_is_called_passwort(path):
    found = [
        f"{number}: {line.strip()[:120]}"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if re.search("kennw[oö]rt", line, re.IGNORECASE)
    ]
    assert not found, chr(10).join(found)
