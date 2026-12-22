"""Reads a YAML file and remembers the line of every key, so that validation
errors can point at the exact place. `!secret name` marks a reference into the
secrets file; it is resolved by the validation step, not here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from yaml.reader import ReaderError

Path_ = tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class SecretRef:
    name: str


@dataclass(slots=True)
class LoadedYaml:
    data: object = None
    lines: dict[Path_, int] = field(default_factory=dict)


class YamlProblem(Exception):
    def __init__(self, code: str, line: int | None, params: dict[str, object]) -> None:
        super().__init__(code)
        self.code = code
        self.line = line
        self.params = params


class _Loader(yaml.SafeLoader):
    pass


def _without_sexagesimal() -> None:
    """YAML 1.1 reads `23:00` as the base-60 number 1380 (`03:30` stays text). A clock time
    must never become a number, so integers and floats lose their base-60 forms."""
    resolvers = {
        first: [
            (tag, regexp)
            for tag, regexp in entries
            if tag not in ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float")
        ]
        for first, entries in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }
    _Loader.yaml_implicit_resolvers = resolvers
    # one resolver per form, tried in this order; the int forms come before the float forms
    for pattern in _INT_FORMS:
        _Loader.add_implicit_resolver(
            "tag:yaml.org,2002:int", re.compile(pattern, re.ASCII), list("-+0123456789")
        )
    for pattern in _FLOAT_FORMS:
        _Loader.add_implicit_resolver(
            "tag:yaml.org,2002:float", re.compile(pattern, re.ASCII), list("-+0123456789.")
        )


_INT_FORMS = (
    r"^[-+]?0b[0-1_]+$",
    r"^[-+]?0[0-7_]+$",
    r"^[-+]?(?:0|[1-9][\d_]*)$",
    r"^[-+]?0x[\da-fA-F_]+$",
)
_FLOAT_FORMS = (
    r"^[-+]?\d[\d_]*\.[\d_]*(?:[eE][-+]\d+)?$",
    r"^\.\d[\d_]*(?:[eE][-+]\d+)?$",
    r"^[-+]?\.(?:inf|Inf|INF)$",
    r"^\.(?:nan|NaN|NAN)$",
)


_without_sexagesimal()


_Loader.add_constructor("!secret", lambda loader, node: SecretRef(loader.construct_scalar(node)))


def load_yaml(path: Path, *, quote_problem: bool = True) -> LoadedYaml:
    """Load one YAML document. A missing file is an empty document.

    With quote_problem=False a syntax error is reported without the parser's text,
    which may quote the file (needed for the secrets file).
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return LoadedYaml()
    except (OSError, UnicodeDecodeError) as error:
        raise YamlProblem("unreadable_file", None, {}) from error
    try:
        return _parse(text)
    except yaml.YAMLError as error:
        problem, line = _described(error, text)
        if not quote_problem:
            raise YamlProblem("secrets_yaml_syntax", line, {}) from error
        raise YamlProblem("yaml_syntax", line, {"problem": problem}) from error


def _parse(text: str) -> LoadedYaml:
    loader = _Loader(text)  # raises by itself for a character YAML does not allow
    loaded = LoadedYaml()
    try:
        node = loader.get_single_node()
        if node is not None:
            loaded.data = _build(loader, node, (), loaded.lines, set())
    finally:
        loader.dispose()
    return loaded


def _described(error: yaml.YAMLError, text: str) -> tuple[str, int | None]:
    """What the parser says is wrong, and the line."""
    if isinstance(error, ReaderError):  # it knows the position in the text only
        return error.reason, text.count("\n", 0, error.position) + 1
    mark = getattr(error, "problem_mark", None)
    line = mark.line + 1 if mark is not None else None
    return getattr(error, "problem", None) or "invalid document", line


def _build(
    loader: _Loader,
    node: yaml.Node,
    path: Path_,
    lines: dict[Path_, int],
    active: set[int],
) -> object:
    """Build plain data from a node. `active` holds the nodes on the current path,
    so that an alias pointing at one of its own parents is detected."""
    if isinstance(node, (yaml.MappingNode, yaml.SequenceNode)):
        if id(node) in active:
            raise YamlProblem("recursive_alias", node.start_mark.line + 1, {})
        active.add(id(node))
        try:
            if isinstance(node, yaml.MappingNode):
                return _build_mapping(loader, node, path, lines, active)
            return _build_sequence(loader, node, path, lines, active)
        finally:
            active.discard(id(node))
    return loader.construct_object(node, deep=True)


def _build_mapping(
    loader: _Loader, node: yaml.MappingNode, path: Path_, lines: dict[Path_, int], active: set[int]
) -> dict:
    result = {}
    for key_node, value_node in node.value:
        line = key_node.start_mark.line + 1
        if isinstance(key_node, (yaml.MappingNode, yaml.SequenceNode)):
            raise YamlProblem("invalid_key", line, {})
        key = loader.construct_object(key_node, deep=True)
        if key in result:
            raise YamlProblem("duplicate_key", line, {"key": str(key)})
        lines[(*path, key)] = line
        result[key] = _build(loader, value_node, (*path, key), lines, active)
    return result


def _build_sequence(
    loader: _Loader, node: yaml.SequenceNode, path: Path_, lines: dict[Path_, int], active: set[int]
) -> list:
    items = []
    for index, item_node in enumerate(node.value):
        lines[(*path, index)] = item_node.start_mark.line + 1
        items.append(_build(loader, item_node, (*path, index), lines, active))
    return items
