"""The configured values of one instance: what they say, what is wrong with them and the order
in which they are computed. Pure functions, usable without a running platform."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from confluxius.plugin_api import EntityDescription, EntityType, SourceValue
from confluxius.plugin_api.formula import Formula, FormulaError, parse_formula

NAME_KEY = "label"  # its text is "{name}": a typed name is never taken for a text key


@dataclass(frozen=True, slots=True, kw_only=True)
class Definition:
    key: str
    name: str
    measurement_class: str
    unit: str | None
    value_behavior: str
    formula: Formula | None = None
    sources: Mapping[str, str] = field(default_factory=dict)  # used input -> source entity uid
    replacements: Mapping[str, Decimal] = field(default_factory=dict)
    problem: str | None = None  # why it can never be computed
    note: str | None = None  # something to fix that does not stop it

    @property
    def strict(self) -> bool:
        """A counter: a result with a part missing would look like a jump."""
        return self.value_behavior != "measurement"


def entity(definition: Definition) -> EntityDescription:
    """The entity a definition becomes."""
    return EntityDescription(
        point=definition.key,
        name=NAME_KEY,
        name_params={"name": definition.name},
        entity_type=EntityType.SENSOR,
        measurement_class=definition.measurement_class,
        unit=definition.unit,
        value_behavior=definition.value_behavior,
    )


def parse(entries: Sequence[Mapping[str, Any]]) -> list[Definition]:
    """The definitions of settings that passed the schema."""
    return [_definition(entry) for entry in entries]


def check(entries: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Value key -> code for what the settings alone show to be wrong. The catalog (class and
    unit) and cycles need the platform and are not part of it."""
    return {d.key: code for d in parse(entries) if (code := d.problem or d.note) is not None}


def _definition(entry: Mapping[str, Any]) -> Definition:
    common = {
        "key": entry["key"],
        "name": entry["name"],
        "measurement_class": entry["measurement_class"],
        "unit": entry["unit"] or None,
        "value_behavior": entry["value_behavior"],
    }
    inputs = entry["inputs"] or []
    names = [item["name"] for item in inputs]
    if len(set(names)) != len(names):
        return Definition(**common, problem="duplicate_input")
    try:
        formula = parse_formula(entry["formula"], computed=True)
    except FormulaError:
        return Definition(**common, problem="formula_invalid")
    if formula.names - set(names):
        return Definition(**common, problem="unknown_name")
    if not formula.names:
        return Definition(**common, problem="no_inputs")
    used = [item for item in inputs if item["name"] in formula.names]
    definition = Definition(
        **common,
        formula=formula,
        sources={item["name"]: item["source"] for item in used},
        replacements={
            item["name"]: Decimal(str(item["replacement"]))
            for item in used
            if item.get("replacement") is not None
        },
    )
    if definition.strict and any(item.get("replacement") is not None for item in inputs):
        return Definition(
            **common,
            formula=formula,
            sources=definition.sources,
            note="counter_replacement",
        )
    return definition


def blocked(value_behavior: str, cyclic: bool, origins: Mapping[str, str]) -> str | None:
    """Why a value must not be computed although its formula is fine, by what the
    declarations of all devices show: "cycle", "resetting_inputs" or None.

    `origins` (uid -> value behaviour, "" unknown) are the sources nobody computes. A
    counter from several of them of which one resets is refused: they reset at different
    times (some repeat yesterday's reading first), so the result shows totals that never
    were, and statistics count them again. An intermediate value does not make it right."""
    if cyclic:
        return "cycle"
    if (
        value_behavior != "measurement"
        and len(origins) > 1
        and (value_behavior == "total_resetting" or "total_resetting" in origins.values())
    ):
        return "resetting_inputs"
    return None


@dataclass(frozen=True, slots=True)
class Outcome:
    """One computation. `missing`: the inputs without a usable value, `gone` those among them
    whose source does not exist (any more)."""

    value: Decimal | None
    incomplete: bool = False
    measured_at: datetime | None = None
    missing: tuple[str, ...] = ()
    gone: tuple[str, ...] = ()


def compute(definition: Definition, read: Callable[[str], SourceValue | None]) -> Outcome:
    """The result of a definition that has a formula and is not blocked."""
    assert definition.formula is not None
    found = {name: read(source) for name, source in definition.sources.items()}
    # a counter takes no partial result: for it such a source is missing
    present = {
        name: one
        for name, one in found.items()
        if one is not None and one.value is not None and not (definition.strict and one.substituted)
    }
    outcome = definition.formula.evaluate_computed(
        {name: one.value for name, one in present.items()},
        replacements=definition.replacements,
        strict=definition.strict,
    )
    times = [one.measured_at for one in present.values() if one.measured_at]
    return Outcome(
        outcome.value,
        incomplete=outcome.value is not None
        and (outcome.incomplete or any(one.substituted for one in present.values())),
        measured_at=max(times, default=None) if outcome.value is not None else None,
        missing=tuple(sorted(set(found) - set(present))),
        gone=tuple(sorted(name for name, one in found.items() if one is None)),
    )


def in_order(definitions: Sequence[Definition], targets: Mapping[str, str]) -> list[Definition]:
    """The definitions, each after those of the same device it reads (`targets`: value key ->
    entity uid). Members of a cycle come in any order: they are not computed."""
    by_uid = {targets[d.key]: d for d in definitions}
    done: dict[str, Definition] = {}
    visiting: set[str] = set()

    def visit(definition: Definition) -> None:
        if definition.key in done or definition.key in visiting:
            return
        visiting.add(definition.key)
        for source in definition.sources.values():
            if source in by_uid:
                visit(by_uid[source])
        done[definition.key] = definition

    for definition in definitions:
        visit(definition)
    return list(done.values())
