"""Form contract: how the settings schema of a plugin is split into setup steps."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from confluxius.plugin_api.schema import Field, Issue, validate


@dataclass(frozen=True, slots=True)
class FormStep:
    key: str
    title_key: str
    fields: tuple[str, ...]  # top-level field names of Plugin.settings_schema shown in this step


@dataclass(frozen=True, slots=True)
class Form:
    steps: tuple[FormStep, ...]  # every top-level field appears in exactly one step ...
    # ... or here: fields the setup deliberately does not offer (since 0.20.0)
    hidden: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Option:
    value: str
    label_key: str


@dataclass(frozen=True, slots=True)
class FieldError:
    """Result of Plugin.check: an error for one field."""

    path: tuple[str | int, ...]
    code: str
    params: Mapping[str, object] = field(default_factory=dict)


def check_form(form: Form, schema: Field) -> list[str]:
    """Return the problems of the form as English text (for the contract kit)."""
    problems, counts = _step_fields(form, schema)
    for name, count in counts.items():
        if count > 1:
            problems.append(f"field '{name}' appears in more than one step")
    problems += _hidden_problems(form, schema, counts)
    for name in schema.fields:
        if name not in counts and name not in form.hidden:
            problems.append(f"field '{name}' appears in no step")
    return problems


def _step_fields(form: Form, schema: Field) -> tuple[list[str], dict[str, int]]:
    """The unknown fields the steps name, and how many steps name each field."""
    problems: list[str] = []
    counts: dict[str, int] = {}
    for step in form.steps:
        for name in step.fields:
            if name not in schema.fields:
                problems.append(f"step '{step.key}' names unknown field '{name}'")
            counts[name] = counts.get(name, 0) + 1
    return problems, counts


def _hidden_problems(form: Form, schema: Field, counts: Mapping[str, int]) -> list[str]:
    """A hidden field must be known and in no step."""
    problems: list[str] = []
    for name in form.hidden:
        if name not in schema.fields:
            problems.append(f"hidden names unknown field '{name}'")
        elif name in counts:
            problems.append(f"field '{name}' is hidden and appears in a step")
    return problems


def step_schema(form: Form, schema: Field, step: str) -> Field:
    """The object field for one step; raises KeyError for an unknown step."""
    for candidate in form.steps:
        if candidate.key == step:
            return Field(
                kind="object",
                fields={n: schema.fields[n] for n in candidate.fields if n in schema.fields},
            )
    raise KeyError(step)


def check_step(form: Form, schema: Field, step: str, values: Mapping[str, object]) -> list[Issue]:
    """Validate ``values`` against the whole schema, keep only problems of this step's fields.

    ``values`` holds the inputs of all earlier steps plus this one, so visibility that depends
    on an earlier step is judged correctly. Raises KeyError for an unknown step.
    """
    names = set(step_schema(form, schema, step).fields)
    _, issues = validate(schema, values)
    return [issue for issue in issues if issue.path and issue.path[0] in names]
