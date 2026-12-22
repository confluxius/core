"""Read and check a plugin manifest.yaml without importing any plugin code."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from confluxius.config.loader import YamlProblem, load_yaml
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.manifest import MANIFEST_SCHEMA, RETIRED_PLATFORMS, Manifest
from confluxius.plugin_api.schema import validate
from confluxius.plugin_api.vocabulary import EntityType
from confluxius.plugins.problems import PluginProblem

_ENTRY = re.compile(r"[a-z_][a-z0-9_]*:[A-Za-z_]\w*", re.ASCII)
log = logging.getLogger(__name__)

_TUPLE_FIELDS = ("platforms", "requires", "adapters", "provides_adapters", "controls")


@dataclass(frozen=True, slots=True)
class ManifestResult:
    manifest: Manifest | None
    problems: tuple[PluginProblem, ...]
    retired: tuple[str, ...] = ()  # platform tags the manifest names that are left out


def read_manifest(directory: Path) -> ManifestResult:
    name = directory.name
    unreadable = ManifestResult(None, (PluginProblem(name, "manifest_unreadable"),))
    try:
        loaded = load_yaml(directory / "manifest.yaml")
    except YamlProblem:
        return unreadable
    if not isinstance(loaded.data, dict):
        return unreadable

    data, issues = validate(MANIFEST_SCHEMA, loaded.data)
    found = [(".".join(map(str, i.path)), i.code) for i in issues]
    if isinstance(data, dict):
        if data.get("platforms") == []:
            found.append(("platforms", "empty"))
        found += _semantic_issues(data)
    if found:
        problems = tuple(
            PluginProblem(name, "manifest_invalid", {"field": path, "issue": code})
            for path, code in found
        )
        return ManifestResult(None, problems)

    values = {
        key: tuple(value or ()) if key in _TUPLE_FIELDS else value for key, value in data.items()
    }
    retired = [p for p in values["platforms"] if p in RETIRED_PLATFORMS]
    if retired:
        log.warning(
            "plugin %s: the platforms %s are no longer supported and are left out",
            name,
            ", ".join(retired),
        )
        values["platforms"] = tuple(p for p in values["platforms"] if p not in RETIRED_PLATFORMS)
    values["entity_types"] = tuple(EntityType(t) for t in data["entity_types"] or ())
    values["kind"] = PluginKind(data["kind"])
    values["category"] = data["category"] or ""
    return ManifestResult(Manifest(**values), (), tuple(retired))


def _unparsable(text: str, parse: Callable[[str], object], error: type[Exception]) -> bool:
    try:
        parse(text)
    except error:
        return True
    return False


def _semantic_issues(data: dict) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if data.get("reads_history") and data.get("kind") != PluginKind.EXPORT.value:
        found.append(("reads_history", "only_for_export"))
    entry = data.get("entry")
    if isinstance(entry, str) and _ENTRY.fullmatch(entry) is None:
        found.append(("entry", "pattern_mismatch"))
    version = data.get("version")
    if isinstance(version, str) and _unparsable(version, Version, InvalidVersion):
        found.append(("version", "invalid_version"))
    for key in ("api", "python"):
        value = data.get(key)
        if isinstance(value, str) and _unparsable(value, SpecifierSet, InvalidSpecifier):
            found.append((key, "invalid_specifier"))
    return found + _requirement_issues(data.get("requires"))


def _requirement_issues(requires: object) -> list[tuple[str, str]]:
    if not isinstance(requires, list):
        return []
    return [
        (f"requires.{i}", "invalid_requirement")
        for i, item in enumerate(requires)
        if isinstance(item, str) and _unparsable(item, Requirement, InvalidRequirement)
    ]
