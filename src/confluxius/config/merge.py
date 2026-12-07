"""Joins the YAML file with a configuration version (the part that belongs to the
user interface) into the effective configuration.

`integrations` and `resources` are joined by id; every other top-level section belongs to
exactly one source. A section counts as set in YAML when its key stands at the top level
of the file, even if empty; defaults filled in by the schema do not count.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from confluxius.config.loader import SecretRef

Origins = dict[tuple, tuple[str, tuple]]

JOINED = ("integrations", "resources")  # sections whose lists of YAML and version are joined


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

    data = dict(yaml_data)
    for name in JOINED:
        if name in data and data[name] is None:
            data[name] = []  # `integrations:` without entries is an empty list
    origins: Origins = {}
    issues = []
    for key, value in content.items():
        yaml_list = data.get(key)
        if key in JOINED and isinstance(value, list) and isinstance(yaml_list, list):
            issues.extend(_same_ids(key, yaml_list, value, source, yaml_lines))
            data[key] = _joined(key, yaml_list, value, source, origins)
            continue
        if key in yaml_data:
            issues.append(
                ConfigIssue(source, (key,), None, "section_owned_by_yaml", {"section": str(key)})
            )
            continue
        data[key] = value
        origins[(key,)] = (source, (key,))
    return MergeResult(data, origins, issues)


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
