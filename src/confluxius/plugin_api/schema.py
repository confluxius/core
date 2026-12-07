"""Settings schema: one description validates hand-written YAML and, from phase 3
on, drives the setup forms of the web interface.

Issues carry a code and schema-derived parameters only, never the offending
value, so that a secret cannot leak through an error message.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

KINDS = ("string", "integer", "number", "boolean", "choice", "object", "list", "any")
LIST_SPAN = 4  # at most this far apart, the bounds of a whole number are shown as a list


class Secret:
    """Wraps a secret so that printing or logging it shows nothing."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(***)"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(self._value)


@dataclass(frozen=True, slots=True, kw_only=True)
class Field:
    kind: str
    required: bool = False
    default: object = None
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    secret: bool = False
    label_key: str = ""
    help_key: str = ""
    # the text of every entry of a list, by the entry as text: of a "choice", or of a whole
    # number whose bounds leave at most five values; the stored value stays what it is
    option_keys: Mapping[str, str] = field(default_factory=dict)
    fields: Mapping[str, Field] = field(default_factory=dict)  # kind "object"
    item: Field | None = None  # kind "list"
    pattern: str | None = None  # kind "string": the whole text must match
    # the field applies only if every named sibling has the given value
    visible_when: Mapping[str, object] | None = None
    # kind "choice": the options come from Plugin.options(source, values) at runtime
    options_from: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown field kind {self.kind!r}")
        if self.kind == "list" and self.item is None:
            raise ValueError("a list field needs an item field")
        if self.pattern is not None:
            if self.kind != "string":
                raise ValueError("a pattern is only allowed on a string field")
            try:
                re.compile(self.pattern)
            except re.error as error:
                raise ValueError("the pattern is not a valid regular expression") from error
        if self.options_from is not None:
            if self.kind != "choice":
                raise ValueError("options_from is only allowed on a choice field")
            if self.choices:
                raise ValueError("a field has either choices or options_from, not both")
        self._check_option_keys()
        self._check_default()

    def _check_option_keys(self) -> None:
        if not self.option_keys:
            return
        entries: set[str] = set()
        if self.kind == "choice" and self.options_from is None:
            entries = set(self.choices)
        elif self.kind == "integer":
            low, high = self.minimum, self.maximum
            if isinstance(low, int) and isinstance(high, int) and 0 <= high - low <= LIST_SPAN:
                entries = {str(value) for value in range(low, high + 1)}
        if set(self.option_keys) != entries:
            raise ValueError(
                "option_keys needs a choice with fixed choices or a whole number with at most "
                "five values, and a text for exactly each of them"
            )

    def _check_default(self) -> None:
        default = self.default
        if default is None:
            return
        if self.kind == "choice" and self.options_from is None and default not in self.choices:
            raise ValueError(f"default {default!r} is not one of the choices")
        if self.kind in ("integer", "number") and isinstance(default, (int, float)):
            if self.minimum is not None and default < self.minimum:
                raise ValueError(f"default {default!r} is below the minimum")
            if self.maximum is not None and default > self.maximum:
                raise ValueError(f"default {default!r} is above the maximum")


@dataclass(frozen=True, slots=True)
class Issue:
    path: tuple[str | int, ...]
    code: str
    params: Mapping[str, object] = field(default_factory=dict)


def validate(schema: Field, data: object) -> tuple[object, list[Issue]]:
    """Return the data with defaults applied, and all issues found."""
    issues: list[Issue] = []
    return _check(schema, data, (), issues), issues


def _wrong_type(path: tuple, expected: str, issues: list[Issue]) -> None:
    issues.append(Issue(path, "wrong_type", {"expected": expected}))


def _check_list(spec: Field, value: object, path: tuple, issues: list[Issue]) -> object:
    if not isinstance(value, list):
        _wrong_type(path, "a list", issues)
        return None
    if spec.maximum is not None and len(value) > spec.maximum:  # most entries
        issues.append(Issue(path, "too_large", {"maximum": spec.maximum}))
    result = []
    for i, item in enumerate(value):
        if item is None and spec.item.required:
            issues.append(Issue((*path, i), "required"))
            result.append(None)
        else:
            result.append(_check(spec.item, item, (*path, i), issues))
    return result


def _check_choice(spec: Field, value: object, path: tuple, issues: list[Issue]) -> object:
    if spec.options_from is not None:
        if not isinstance(value, str):
            _wrong_type(path, "text", issues)
        return value
    if not isinstance(value, str) or value not in spec.choices:
        issues.append(Issue(path, "not_in_choices", {"choices": ", ".join(spec.choices)}))
    return value


def _check_string(spec: Field, value: object, path: tuple, issues: list[Issue]) -> object:
    if not isinstance(value, (str, Secret)):
        _wrong_type(path, "text", issues)
        return value
    text = value.reveal() if isinstance(value, Secret) else value
    if spec.maximum is not None and len(text) > spec.maximum:  # most characters
        issues.append(Issue(path, "too_large", {"maximum": spec.maximum}))
    if spec.pattern is not None and re.fullmatch(spec.pattern, text) is None:
        issues.append(Issue(path, "pattern_mismatch"))
    return Secret(value) if spec.secret and isinstance(value, str) else value


def _check(spec: Field, value: object, path: tuple, issues: list[Issue]) -> object:
    kind = spec.kind
    if kind == "object":
        return _check_object(spec, value, path, issues)
    if kind == "list":
        return _check_list(spec, value, path, issues)
    if kind == "boolean":
        if not isinstance(value, bool):
            _wrong_type(path, "true or false", issues)
        return value
    if kind in ("integer", "number"):
        return _check_number(spec, value, path, issues)
    if kind == "any":
        return value
    if kind == "choice":
        return _check_choice(spec, value, path, issues)
    return _check_string(spec, value, path, issues)


def _check_number(spec: Field, value: object, path: tuple, issues: list[Issue]) -> object:
    allowed = (int,) if spec.kind == "integer" else (int, float)
    if isinstance(value, bool) or not isinstance(value, allowed):
        expected = "a whole number" if spec.kind == "integer" else "a number"
        _wrong_type(path, expected, issues)
        return value
    if isinstance(value, float) and not math.isfinite(value):
        issues.append(Issue(path, "not_finite"))
        return value
    if spec.minimum is not None and value < spec.minimum:
        issues.append(Issue(path, "too_small", {"minimum": spec.minimum}))
    if spec.maximum is not None and value > spec.maximum:
        issues.append(Issue(path, "too_large", {"maximum": spec.maximum}))
    return value


def _default(spec: Field) -> object:
    """A fresh copy of the default, so callers cannot change the schema through it."""
    value = copy.deepcopy(spec.default)
    return Secret(value) if spec.secret and isinstance(value, str) else value


def _same(left: object, right: object) -> bool:
    """Equality that never lets a bool match a number (True != 1)."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    return left == right


def _matches(actual: object, wanted: object) -> bool:
    """A tuple of wanted values means "one of them"; any other value must be equal."""
    if isinstance(wanted, tuple):
        return any(_same(actual, option) for option in wanted)
    return _same(actual, wanted)


def _visible(spec: Field, name: str, effective: Mapping, visiting: tuple[str, ...]) -> bool:
    """A field is visible if every condition points at a visible field with the same value."""
    condition = spec.fields[name].visible_when
    if condition is None:
        return True
    if name in visiting:  # a cycle counts as hidden
        return False
    return all(
        key in spec.fields
        and _visible(spec, key, effective, (*visiting, name))
        and _matches(effective[key], wanted)
        for key, wanted in condition.items()
    )


def _effective(spec: Field, value: Mapping) -> dict:
    """The value of every field of an object, the default where none is given."""
    return {
        name: value[name] if value.get(name) is not None else copy.deepcopy(child.default)
        for name, child in spec.fields.items()
    }


def hidden_fields(schema: Field, values: Mapping) -> set[str]:
    """The fields of an object schema that do not apply to `values` (their `visible_when` is not
    met, the same rule `validate` uses)."""
    effective = _effective(schema, values)
    return {name for name in schema.fields if not _visible(schema, name, effective, ())}


def _check_member(
    spec: Field,
    name: str,
    value: Mapping,
    effective: Mapping,
    path: tuple,
    issues: list[Issue],
    result: dict,
) -> None:
    """One field of an object: hidden, absent (default or required) or checked."""
    child = spec.fields[name]
    child_path = (*path, name)
    if not _visible(spec, name, effective, ()):
        if value.get(name) is not None:
            issues.append(Issue(child_path, "not_applicable"))
    elif value.get(name) is None:
        if child.required:
            issues.append(Issue(child_path, "required"))
        elif child.kind == "object":
            result[name] = _check_object(child, {}, child_path, issues)
        else:
            result[name] = _default(child)
    else:
        result[name] = _check(child, value[name], child_path, issues)


def _check_object(spec: Field, value: object, path: tuple, issues: list[Issue]) -> object:
    if value is None:
        value = {}
    if not isinstance(value, Mapping):
        _wrong_type(path, "a group of settings", issues)
        return None
    for key in value:
        if key not in spec.fields:
            issues.append(Issue((*path, key), "unknown_key"))
    effective = _effective(spec, value)
    result: dict = {}
    for name in spec.fields:
        _check_member(spec, name, value, effective, path, issues, result)
    return result
