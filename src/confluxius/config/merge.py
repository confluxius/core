"""Joins the YAML file with a configuration version (the part that belongs to the
user interface) into the effective configuration.

`integrations` and `resources` are joined by id; every other top-level section belongs to
exactly one source, of `storage` every part (`storage.history`, `storage.backup`) by itself:
the pace of the history in the file must not lock the backups. A section counts as set in YAML when its key stands at the top level
of the file, even if empty; defaults filled in by the schema do not count.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from confluxius.config.loader import SecretRef

if TYPE_CHECKING:
    from confluxius.config.validation import ConfigIssue

Origins = dict[tuple, tuple[str, tuple]]

JOINED = ("integrations", "resources")  # sections whose lists of YAML and version are joined
BY_PART = "storage"  # the section whose parts have a source each


@dataclass(frozen=True)
class VersionDocument:
    revision: int
    content: Mapping[str, object]


@dataclass
class MergeResult:
    data: object
    origins: Origins = field(default_factory=dict)
    issues: list = field(default_factory=list)  # list[ConfigIssue]


def version_source(revision: int) -> str:
    return f"version {revision}"


def from_json_secrets(value: object) -> object:
    """Turn {"$secret": name} (exactly this one key) into a SecretRef, recursively."""
    if isinstance(value, dict):
        if len(value) == 1 and isinstance(value.get("$secret"), str):
            return SecretRef(value["$secret"])
        return {k: from_json_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [from_json_secrets(v) for v in value]
    return value


def owned_sections(yaml_data: object) -> frozenset[str]:
    """What belongs to the YAML file: its top-level keys, and of `storage` the parts that stand
    there (`storage.backup`). An empty `storage:` belongs to the file as a whole."""
    if not isinstance(yaml_data, Mapping):
        return frozenset()
    owned = {str(key) for key in yaml_data}
    parts = yaml_data.get(BY_PART)
    if isinstance(parts, Mapping):
        owned.discard(BY_PART)
        owned.update(f"{BY_PART}.{part}" for part in parts)
    return frozenset(owned)


def merge(
    yaml_data: object, version: VersionDocument, yaml_lines: Mapping[tuple, int]
) -> MergeResult:
    """Merge raw YAML data with a version whose content is already converted."""
    # imported here: validation imports this module
    from confluxius.config.validation import ConfigIssue

    source = version_source(version.revision)
    content = version.content
    if not isinstance(content, Mapping):
        return MergeResult(None, issues=[ConfigIssue(source, (), None, "version_not_mapping")])
    if yaml_data is None:
        yaml_data = {}
    if not isinstance(yaml_data, dict):
        return MergeResult(yaml_data)  # the YAML error is reported by validate

    data = _with_empty_lists(yaml_data)
    origins: Origins = {}
    issues = []
    for key, value in content.items():
        yaml_list = data.get(key)
        if key in JOINED and isinstance(value, list) and isinstance(yaml_list, list):
            issues.extend(_same_ids(key, yaml_list, value, source, yaml_lines))
            data[key] = _joined(key, yaml_list, value, source, origins)
            continue
        if key == BY_PART and isinstance(value, Mapping) and isinstance(yaml_list, Mapping):
            data[key] = _parts(key, yaml_list, value, source, origins, issues)
            continue
        if key in yaml_data:
            issues.append(_owned(source, (key,)))
            continue
        data[key] = value
        origins[(key,)] = (source, (key,))
    return MergeResult(data, origins, issues)


def _with_empty_lists(yaml_data: dict) -> dict:
    """A copy of the YAML data where `integrations:` without entries is an empty list."""
    return {
        key: [] if key in JOINED and value is None else value for key, value in yaml_data.items()
    }


def _owned(source: str, path: tuple) -> ConfigIssue:
    from confluxius.config.validation import ConfigIssue

    section = ".".join(map(str, path))
    return ConfigIssue(source, path, None, "section_owned_by_yaml", {"section": section})


def _parts(
    key: str, in_yaml: Mapping, in_version: Mapping, source: str, origins: Origins, issues: list
) -> dict:
    """The parts of the YAML section and those of the version, which must not name the same."""
    joined = dict(in_yaml)
    for part, value in in_version.items():
        if part in in_yaml:
            issues.append(_owned(source, (key, part)))
            continue
        joined[part] = value
        origins[(key, part)] = (source, (key, part))
    return joined


def _joined(key: str, yaml_list: list, value: list, source: str, origins: Origins) -> list:
    """The YAML entries followed by those of the version, whose origins are noted."""
    offset = len(yaml_list)
    for index in range(len(value)):
        origins[(key, offset + index)] = (source, (key, index))
    return [*yaml_list, *value]


def _same_ids(
    section: str, yaml_list: list, version_list: list, source: str, lines: Mapping[tuple, int]
) -> list:
    from confluxius.config.validation import ConfigIssue

    yaml_ids = {}
    for index, entry in enumerate(yaml_list):
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            yaml_ids.setdefault(entry["id"], index)
    issues = []
    for index, entry in enumerate(version_list):
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"] in yaml_ids:
            line = lines.get((section, yaml_ids[entry["id"]], "id"), "?")
            issues.append(
                ConfigIssue(
                    source,
                    (section, index, "id"),
                    None,
                    "id_in_yaml_and_version",
                    {"line": line},
                )
            )
    return issues
