"""Key based translation with namespaces and fallback.

Each language is one JSON file (<language>.json) mapping keys to texts. Keys are
prefixed with the namespace they were loaded under, so the core and every plugin
have their own key space. Lookup order: requested language, English, the key itself.
A missing or broken translation never raises.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path

log = logging.getLogger(__name__)

CORE_LOCALES = Path(__file__).parent / "locales"


class _KeepMissing(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _read(file: Path) -> dict[str, str]:
    try:
        entries = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        log.warning("cannot read language file %s: %s", file, error)
        return {}
    if not isinstance(entries, dict):
        log.warning("language file %s is not a JSON object", file)
        return {}
    return {key: text for key, text in entries.items() if isinstance(text, str)}


class Translator:
    def __init__(self, fallback: str = "en") -> None:
        self._fallback = fallback
        self._catalogs: dict[str, dict[str, str]] = {}

    def load_namespace(self, namespace: str, directory: Path) -> None:
        for file in sorted(directory.glob("*.json")):
            catalog = self._catalogs.setdefault(file.stem, {})
            for key, text in _read(file).items():
                catalog[f"{namespace}.{key}"] = text

    def languages(self) -> list[str]:
        return sorted(self._catalogs)

    def translate(self, key: str, language: str, **params: object) -> str:
        for candidate in (language, self._fallback):
            text = self._catalogs.get(candidate, {}).get(key)
            if text is None:
                continue
            try:
                return text.format_map(_KeepMissing(params))
            except (ValueError, IndexError, KeyError, AttributeError):
                log.warning("malformed placeholder in %s (%s)", key, candidate)
                return text
        return key


def missing_keys(directory: Path, reference: str = "en") -> dict[str, list[str]]:
    """For every other language file: keys of the reference language it lacks."""
    reference_file = directory / f"{reference}.json"
    if not reference_file.is_file():
        raise FileNotFoundError(reference_file)
    wanted = set(_read(reference_file))
    result = {}
    for file in sorted(directory.glob("*.json")):
        if file.stem != reference:
            result[file.stem] = sorted(wanted - set(_read(file)))
    return result


def description_text(
    translator: Translator,
    plugin: str,
    name: str,
    language: str,
    params: Mapping[str, object],
) -> str:
    """The text of an entity description's name key: looked up in the namespace of the
    device's plugin (`plugin.<plugin>.<name>`), then as given, else the key itself."""
    if plugin:
        key = f"plugin.{plugin}.{name}"
        text = translator.translate(key, language, **params)
        if text != key:
            return text
    return translator.translate(name, language, **params)
