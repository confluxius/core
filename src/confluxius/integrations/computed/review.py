"""Review and preview of a draft: what is wrong with it and what it would give right now.

Pure and read-only. It computes with the same functions as the running plugin
(`values.compute`, `values.blocked`), so a preview and the values after saving agree."""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from decimal import Decimal
from typing import Any, Protocol

from confluxius.integrations.computed import values as rules
from confluxius.plugin_api import EntityDescription, SourceValue
from confluxius.plugin_api.formula import FormulaError, parse_formula

_SAME_QUANTITY = (("W", "kW"), ("Wh", "kWh"), ("EUR/kWh", "ct/kWh"))
_CATALOG_FIELDS = {"unit_not_allowed": "unit", "behavior_needs_counter": "value_behavior"}
_FIXED = ("measurement_class", "unit", "value_behavior")  # once a value is saved


class Reach(Protocol):
    def cyclic(self, target: str) -> bool: ...

    def origins(self, target: str) -> set[str]:
        """As many of the origins as `values.blocked` needs to judge the target."""
        ...


class World(Protocol):
    """What the review needs to know of the platform; nothing in it changes anything."""

    def source(self, uid: str) -> SourceValue | None: ...

    def behavior(self, uid: str) -> str:
        """The value behaviour of an entity, "" if there is none."""
        ...

    def label(self, uid: str) -> str:
        """How a person knows this value: "device · value"."""
        ...

    def edges(self) -> Mapping[str, Collection[str]]:
        """Target -> sources, over all running instances."""
        ...

    def check_entity(self, description: EntityDescription) -> str | None: ...

    def known(self, uid: str) -> bool:
        """The platform knows this entity, if only as one that is gone."""
        ...

    def reach(self, edges: Mapping[str, Collection[str]]) -> Reach:
        """Cycles and origins in one edge map; the map must not change any more."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class Finding:
    severity: str  # "error" | "hint"
    code: str
    index: int | None = None  # of the value in `values`
    field: str | None = None
    input: int | None = None  # of the input in `inputs`
    params: Mapping[str, object] = dc_field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Preview:
    value: Decimal | None
    incomplete: bool = False
    reason: str | None = None  # "waiting", "source_missing", "no_result" or why it never works
    names: tuple[str, ...] = ()  # the inputs the reason is about


def review(
    entries: Sequence[Mapping[str, Any]],
    stored: Sequence[Mapping[str, Any]] | None,
    targets: Mapping[str, str],
    world: World,
    own_prefix: str,
) -> tuple[list[Finding], dict[str, Preview]]:
    """`entries` and `stored` (None: a new device) passed the schema; `targets` maps the keys
    of both to entity uids. `own_prefix` begins the uids of this device: its edges are
    replaced by those of the draft."""
    return _Review(entries, stored, targets, world, own_prefix).run()


class _Review:
    def __init__(self, entries, stored, targets, world: World, own_prefix: str) -> None:
        self._entries = entries
        self._stored = {e["key"]: e for e in stored or ()}
        self._targets = targets
        self._world = world
        self._prefix = own_prefix
        self._definitions = rules.parse(entries)
        self._findings: list[Finding] = []
        self._broken: dict[int, str] = {}  # index -> why it can never be computed
        self._previews: dict[str, Preview] = {}
        self._results: dict[str, SourceValue] = {}  # own target -> its preview as a source
        self._accepted: dict[str, int] = {}  # key -> index: what the plugin would register
        self._edges: dict[str, Collection[str]] = {}
        self._names: dict[str, str] = {}  # own target -> name in the draft
        self._ways: dict[str, list[str]] = {}  # target -> its cycle, from itself

    def run(self) -> tuple[list[Finding], dict[str, Preview]]:
        if not self._definitions:
            self._findings.append(Finding(severity="error", code="no_values"))
        seen: set[str] = set()
        for index, definition in enumerate(self._definitions):
            if definition.key in seen:
                self._error("duplicate_key", index, "key")
                continue
            seen.add(definition.key)
            self._static(index, definition)
        self._declare()
        accepted = [self._definitions[index] for index in self._accepted.values()]
        for definition in rules.in_order(accepted, self._targets):
            self._preview(self._accepted[definition.key], definition)
        for index, definition in enumerate(self._definitions):
            if index in self._broken:
                self._previews.setdefault(definition.key, Preview(None, reason=self._broken[index]))
        self._hints()
        findings = sorted(
            self._findings,
            key=lambda f: len(self._definitions) if f.index is None else f.index,
        )
        return findings, self._previews

    # --- what the settings alone show -------------------------------------------------

    def _static(self, index: int, definition: rules.Definition) -> None:
        key = definition.key
        refused = self._world.check_entity(rules.entity(definition))
        if refused is not None:
            self._fault(refused, index, _CATALOG_FIELDS.get(refused, "measurement_class"))
        else:
            self._accepted[key] = index
        if definition.problem is not None:
            self._formula_fault(index, definition.problem)
        elif definition.note == "counter_replacement":
            first = next(
                n
                for n, item in enumerate(self._entries[index]["inputs"])
                if item.get("replacement") is not None
            )
            # refused for saving; it computes without the replacement, as the runtime does
            self._error(definition.note, index, "inputs", input=first)
        before = self._stored.get(key)
        known = self._world.known(self._targets[key])
        if before is None:
            if known:
                self._error("key_used", index, "key")
            return
        if not known:  # never created, so there is nothing a change could mix up
            return
        now = self._entries[index]
        for name in _FIXED:
            if (now[name] or "") != (before[name] or ""):
                self._error("locked", index, name)

    def _formula_fault(self, index: int, code: str) -> None:
        entry = self._entries[index]
        names = [item["name"] for item in entry["inputs"] or ()]
        if code == "duplicate_input":
            second = next(n for n, name in enumerate(names) if name in names[:n])
            self._fault(code, index, "inputs", input=second, params={"name": names[second]})
            return
        params: dict[str, object] = {}
        try:
            formula = parse_formula(entry["formula"], computed=True)
        except FormulaError as error:
            params = {"position": error.position}
        else:
            if code == "unknown_name":
                params = {"name": min(formula.names - set(names))}
        self._fault(code, index, "formula", params=params)

    # --- what the declarations of all devices show ------------------------------------

    def _declare(self) -> None:
        others = {
            target: sources
            for target, sources in self._world.edges().items()
            if not target.startswith(self._prefix)
        }
        own = {}
        for key, index in self._accepted.items():
            definition = self._definitions[index]
            own[self._targets[key]] = frozenset(definition.sources.values())
            self._names[self._targets[key]] = definition.name
        self._edges = {**others, **own}
        self._reach = self._world.reach(self._edges)

    def _blocked(self, behavior: str, reach: Reach, target: str) -> str | None:
        cyclic = reach.cyclic(target)
        origins = {}
        if not cyclic and behavior != "measurement":
            origins = {uid: self._world.behavior(uid) for uid in reach.origins(target)}
        return rules.blocked(behavior, cyclic, origins)

    def _read(self, uid: str) -> SourceValue | None:
        if not uid.startswith(self._prefix):
            return self._world.source(uid)
        if uid not in self._names:
            return None  # a value of this device that the draft no longer has
        return self._results.get(uid, SourceValue(None, None, None))

    def _preview(self, index: int, definition: rules.Definition) -> None:
        target = self._targets[definition.key]
        try:
            preview, measured_at = self._compute(index, definition, target)
        except Exception:  # noqa: BLE001 - one value must not stop the preview of the others
            preview, measured_at = Preview(None, reason="failed"), None
        self._previews[definition.key] = preview
        self._results[target] = SourceValue(
            preview.value,
            measured_at,
            definition.unit,
            substituted=preview.incomplete,
        )

    def _compute(self, index, definition: rules.Definition, target: str):
        blocked = self._blocked(definition.value_behavior, self._reach, target)
        if definition.problem is None and blocked == "cycle":
            self._fault(blocked, index, "inputs", params={"values": self._cycle(target)})
        elif definition.problem is None and blocked is not None:
            self._fault(blocked, index, "value_behavior")
        if index in self._broken:
            return Preview(None, reason=self._broken[index]), None
        outcome = rules.compute(definition, self._read)
        if outcome.value is not None:
            return Preview(outcome.value, outcome.incomplete), outcome.measured_at
        if outcome.gone:
            return Preview(None, reason="source_missing", names=outcome.gone), None
        if outcome.missing:
            return Preview(None, reason="waiting", names=outcome.missing), None
        return Preview(None, reason="no_result"), None

    def _cycle(self, target: str) -> str:
        """The names along one way from `target` back to itself."""
        way = self._ways.get(target)
        if way is None:
            way = self._way_back(target)
            for start, member in enumerate(way):  # each of them is on this cycle
                self._ways.setdefault(member, way[start:] + way[:start])
        return " → ".join(self._names.get(uid) or self._world.label(uid) for uid in [*way, way[0]])

    def _way_back(self, target: str) -> list[str]:
        """The targets of one shortest cycle through `target`, beginning with it."""
        came_from: dict[str, str] = {}
        waiting = deque([target])
        while waiting:
            current = waiting.popleft()
            for source in sorted(s for s in self._edges.get(current, ()) if s in self._edges):
                if source == target:
                    way = [current]
                    while way[-1] != target:
                        way.append(came_from[way[-1]])
                    return way[::-1]
                if source not in came_from:
                    came_from[source] = current
                    waiting.append(source)
        return [target]

    # --- hints ------------------------------------------------------------------------

    def _hints(self) -> None:
        for index, definition in enumerate(self._definitions):
            self._input_hints(index, definition)
        self._other_devices()

    def _input_hints(self, index: int, definition: rules.Definition) -> None:
        inputs = self._entries[index]["inputs"] or []
        formula = definition.formula
        units: list[str] = []
        for number, item in enumerate(inputs):
            if formula is not None and item["name"] not in formula.names:
                self._hint("unused_input", index, number, {"name": item["name"]})
                continue
            found = self._read(item["source"])
            if found is None:
                self._hint("source_missing", index, number, {"name": item["name"]})
            elif found.unit and found.unit not in units:
                units.append(found.unit)
        for group in _SAME_QUANTITY:
            if all(unit in units for unit in group):
                self._hint("mixed_units", index, None, {"units": ", ".join(group)})

    def _readers(self, *graphs: Mapping[str, Collection[str]]) -> set[str]:
        """The targets of other devices that read this one, directly or further down.
        For all others the draft changes nothing, and following their ways through the
        graph is what makes a large review slow."""
        readers: dict[str, set[str]] = {}
        for edges in graphs:
            for target, sources in edges.items():
                for source in sources:
                    readers.setdefault(source, set()).add(target)
        waiting = [uid for uid in readers if uid.startswith(self._prefix)]
        found: set[str] = set()
        while waiting:
            for target in readers.get(waiting.pop(), ()):
                if target not in found:
                    found.add(target)
                    waiting.append(target)
        return {target for target in found if not target.startswith(self._prefix)}

    def _other_devices(self) -> None:
        current = self._world.edges()
        readers = sorted(self._readers(current, self._edges))
        before = self._world.reach(current) if readers else None
        for target in readers:
            behavior = self._world.behavior(target)
            if (
                self._blocked(behavior, before, target) is None
                and self._blocked(behavior, self._reach, target) is not None
            ):
                self._findings.append(
                    Finding(
                        severity="hint",
                        code="breaks_other",
                        params={"label": self._world.label(target)},
                    )
                )
        kept = {definition.key for definition in self._definitions}
        for key, entry in self._stored.items():
            if key in kept:
                continue
            removed = self._targets[key]
            for target in sorted(self._edges):
                if not target.startswith(self._prefix) and removed in self._edges[target]:
                    self._findings.append(
                        Finding(
                            severity="hint",
                            code="read_by_other",
                            params={
                                "label": self._world.label(target),
                                "removed": entry["name"],
                            },
                        )
                    )

    # --- findings ---------------------------------------------------------------------

    def _error(self, code, index, name, *, input=None, params=None) -> None:
        self._findings.append(
            Finding(
                severity="error",
                code=code,
                index=index,
                field=name,
                input=input,
                params=params or {},
            )
        )

    def _fault(self, code, index, name, *, input=None, params=None) -> None:
        """An error that also means the value cannot be computed."""
        self._broken.setdefault(index, code)
        self._error(code, index, name, input=input, params=params)

    def _hint(self, code: str, index: int, number: int | None, params: dict) -> None:
        self._findings.append(
            Finding(
                severity="hint",
                code=code,
                index=index,
                field="inputs",
                input=number,
                params=params,
            )
        )
