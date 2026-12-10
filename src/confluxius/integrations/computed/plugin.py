"""Computed values: one device whose points are calculated from the values of other devices.

A result is only published as valid if the rules for missing inputs allow it; otherwise the
value is unavailable. A faulty value never stops the others."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from confluxius.integrations.computed import values as rules
from confluxius.plugin_api import (
    Discovery,
    EntityDescription,
    Field,
    Flag,
    PluginContext,
    PluginError,
    Quality,
    ServiceIntegration,
    SourceWatch,
)
from confluxius.plugin_api.formula import MAX_LENGTH

DEVICE_NAME = "Berechnete Werte"
BEHAVIORS = ("measurement", "total_increasing", "total_resetting")


def _text(name: str, **more: object) -> Field:
    return Field(
        kind="string",
        label_key=f"settings.values.{name}.label",
        help_key=f"settings.values.{name}.help",
        **more,
    )


_INPUT = Field(
    kind="object",
    required=True,
    fields={
        "name": _text("inputs.name", required=True, pattern=r"[a-z_][a-z0-9_]{0,31}"),
        "source": _text("inputs.source", required=True, maximum=200),
        "replacement": Field(
            kind="number",
            label_key="settings.values.inputs.replacement.label",
            help_key="settings.values.inputs.replacement.help",
        ),
    },
)

_VALUE = Field(
    kind="object",
    required=True,
    fields={
        "key": _text("key", required=True, pattern=r"[a-z][a-z0-9_]{0,63}"),
        "name": _text("name", required=True, pattern=r".{1,100}"),
        "measurement_class": _text("measurement_class", default="other"),
        "unit": _text("unit", default=""),
        "value_behavior": Field(
            kind="choice",
            choices=BEHAVIORS,
            default="measurement",
            label_key="settings.values.value_behavior.label",
            help_key="settings.values.value_behavior.help",
        ),
        "formula": _text("formula", required=True, maximum=MAX_LENGTH),
        "inputs": Field(
            kind="list",
            item=_INPUT,
            maximum=32,
            default=[],
            label_key="settings.values.inputs.label",
            help_key="settings.values.inputs.help",
        ),
    },
)


class ComputedValues(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "values": Field(
                kind="list",
                item=_VALUE,
                required=True,
                maximum=100,
                label_key="settings.values.label",
                help_key="settings.values.help",
            )
        },
    )

    def __init__(self) -> None:
        self._context: PluginContext | None = None
        self._watch: SourceWatch | None = None
        self._device = ""
        self._order: list[rules.Definition] = []
        self._targets: dict[str, str] = {}  # value key -> entity uid
        self._problems: dict[str, str] = {}
        # by value key, the problems logged since it last had none: a problem that comes
        # back after the value was fine is news again
        self._logged: dict[str, set[str]] = {}
        self._published: dict[str, tuple] = {}

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        # the user made them to be seen: the first ones in the configured order, any kind
        return tuple(entity.point for entity in entities[:5])

    def describe(self) -> Mapping[str, object]:
        return {"problems": dict(self._problems)}

    async def setup(self, context: PluginContext) -> None:
        definitions = rules.parse(context.settings.get("values") or [])
        keys = [definition.key for definition in definitions]
        if not keys or len(set(keys)) != len(keys):
            raise PluginError("invalid_settings", reason="values")
        self._context = context
        self._device = context.instance_id
        accepted: list[rules.Definition] = []
        entities: list[EntityDescription] = []
        for definition in definitions:
            entity = rules.entity(definition)
            refused = context.check_entity(entity)
            if refused is not None:
                self._problem(definition.key, refused)
                continue
            accepted.append(definition)
            entities.append(entity)
        context.register_device(
            Discovery(device_key=self._device, name=DEVICE_NAME, entities=tuple(entities))
        )
        self._targets = {d.key: context.entity_uid(self._device, d.key) for d in accepted}
        self._watch = context.watch_sources(
            {self._targets[d.key]: tuple(d.sources.values()) for d in accepted}
        )
        self._order = rules.in_order(accepted, self._targets)

    async def run(self) -> None:
        assert self._watch is not None
        while True:
            try:
                await self._watch.changed()
            except PluginError:  # the instance ends
                return
            for definition in self._order:
                self._attempt(definition)

    def _attempt(self, definition: rules.Definition) -> None:
        """One value must never stop the others, whatever a source delivers."""
        key = definition.key
        try:
            self._compute(definition)
        except Exception:  # noqa: BLE001
            # the text could carry values, so it is not kept
            self._problem(key, "failed")
            self._publish(key, None, Quality.UNAVAILABLE, None, frozenset())

    def _compute(self, definition: rules.Definition) -> None:
        assert self._context is not None and self._watch is not None
        key = definition.key
        reason = definition.problem or self._blocked(definition)
        outcome = None
        if definition.formula is not None and reason is None:
            outcome = rules.compute(definition, self._watch.read)
            if outcome.gone:
                reason = "source_missing"
        reason = reason or definition.note
        if reason is None:
            self._problems.pop(key, None)  # what held before can be over
            self._logged.pop(key, None)
        else:
            self._problem(key, reason)
        if outcome is None or outcome.value is None:
            self._publish(key, None, Quality.UNAVAILABLE, None, frozenset())
            return
        flags = frozenset({Flag.SUBSTITUTED}) if outcome.incomplete else frozenset()
        self._publish(key, outcome.value, Quality.VALID, outcome.measured_at, flags)

    def _blocked(self, definition: rules.Definition) -> str | None:
        """What only the declarations of all instances show; it can come and go."""
        assert self._watch is not None
        target = self._targets[definition.key]
        cyclic = self._watch.cyclic(target)
        origins = {} if cyclic or not definition.strict else self._watch.origins(target)
        return rules.blocked(definition.value_behavior, cyclic, origins)

    def _publish(
        self,
        key: str,
        value: object,
        quality: Quality,
        measured_at: datetime | None,
        flags: frozenset[Flag],
    ) -> None:
        """Only what changed: a publication wakes the watch again (a value may read another of
        this device), and an unchanged one would do so forever."""
        assert self._context is not None
        now = (value, quality, measured_at, flags)
        if self._published.get(key) == now:
            return
        if self._context.publish(
            self._device, key, value, measured_at=measured_at, quality=quality, flags=flags
        ):
            self._published[key] = now

    def _problem(self, key: str, code: str) -> None:
        assert self._context is not None
        self._problems[key] = code
        logged = self._logged.setdefault(key, set())
        if code not in logged:
            logged.add(code)
            self._context.log.warning("computed value %s: %s", key, code)
