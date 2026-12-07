"""Pure rules of outputs: the write points that are operated as one thing, the settings
the user gave them, and the live state that says what may be switched."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from decimal import Decimal

from confluxius.plugin_api import (
    EntityDescription,
    EntityType,
    OutputAction,
    OutputKind,
    WritePoint,
)


def is_value(description: EntityDescription) -> bool:
    """False for a button: it has no state, so it is nothing to read, show or export."""
    return description.entity_type is not EntityType.BUTTON


def resolve_outputs(
    points: Mapping[str, WritePoint], types: Mapping[str, EntityType]
) -> tuple[dict[str, WritePoint], list[str]]:
    """Check what `points` (write points by point name, `types` their entity types) say about
    outputs. Returns the usable points, each with `output` and `kind` set, and the codes of the
    findings, each code once:

    - `button_limits`: a button that is not written with exactly 1 is dropped.
    - `output_kind_mixed`: the points of an output name different kinds; each of them becomes
      an output of its own. A point without a kind has the one the others name. A point whose
      name is the key of another output is dropped instead: they would share that key, and
      with it a release.
    - `stop_not_button`: only a button can be a stop; the action is removed.
    - `stop_twice`: an output has one stop, the first by point name; the others lose the action.
    """
    findings: dict[str, None] = {}  # an ordered set
    usable = _usable_buttons(points, types, findings)
    resolved = _grouped(usable, types, findings)
    _single_stops(resolved, types, findings)
    return {name: resolved[name] for name in usable if name in resolved}, list(findings)


def _usable_buttons(
    points: Mapping[str, WritePoint], types: Mapping[str, EntityType], findings: dict[str, None]
) -> dict[str, WritePoint]:
    """The points without the buttons that are not written with exactly 1."""
    usable: dict[str, WritePoint] = {}
    for name, point in points.items():
        one = Decimal(1)
        if types.get(name) is EntityType.BUTTON and not point.minimum == one == point.maximum:
            findings["button_limits"] = None
        else:
            usable[name] = point
    return usable


def _grouped(
    usable: dict[str, WritePoint], types: Mapping[str, EntityType], findings: dict[str, None]
) -> dict[str, WritePoint]:
    """The points with `output` and `kind` set; an output of mixed kinds falls apart."""
    groups: dict[str, list[str]] = {}
    for name, point in usable.items():
        groups.setdefault(point.output or name, []).append(name)

    resolved: dict[str, WritePoint] = {}
    for output, names in groups.items():
        kinds = {usable[name].kind for name in names} - {None}
        if len(kinds) > 1:
            findings["output_kind_mixed"] = None
            _split_mixed(output, names, usable, types, groups, resolved)
        else:
            kind = next(iter(kinds), None) or _default_kind(names, types)
            for name in names:
                resolved[name] = replace(usable[name], output=output, kind=kind)
    return resolved


def _split_mixed(
    output: str,
    names: list[str],
    usable: dict[str, WritePoint],
    types: Mapping[str, EntityType],
    groups: dict[str, list[str]],
    resolved: dict[str, WritePoint],
) -> None:
    """Each point of a mixed output becomes an output of its own, unless its name is the
    key of another output."""
    for name in names:
        if name != output and name in groups:
            continue
        kind = usable[name].kind or _default_kind([name], types)
        resolved[name] = replace(usable[name], output=name, kind=kind)


def _single_stops(
    resolved: dict[str, WritePoint], types: Mapping[str, EntityType], findings: dict[str, None]
) -> None:
    """Removes the stop action from points that are no button or not their output's first."""
    stopped: set[str] = set()  # outputs that have their stop
    for name in sorted(resolved):
        point = resolved[name]
        if point.action != OutputAction.STOP:
            continue
        if types.get(name) is not EntityType.BUTTON:
            findings["stop_not_button"] = None
        elif point.output in stopped:
            findings["stop_twice"] = None
        else:
            stopped.add(point.output)
            continue
        resolved[name] = replace(point, action=None)


def _default_kind(names: list[str], types: Mapping[str, EntityType]) -> OutputKind:
    switched = any(types.get(name) is EntityType.SWITCH for name in names)
    return OutputKind.SWITCH if switched else OutputKind.VALUE


# the grouping of outputs a release was given under; a release of a database instance
# without it dates from before outputs were grouped and allows nothing
OUTPUT_LAYOUT = 2

# what the user can say is attached to an output
ATTACHED = ("light", "socket", "door", "cover", "other")

_SWITCHED = ("light", "socket", "door", "other")
_CHOICES: Mapping[OutputKind, tuple[str, ...]] = {
    OutputKind.SWITCH: _SWITCHED,
    OutputKind.LIGHT: _SWITCHED,
    OutputKind.ROLLER: ("cover", "door", "other"),
    OutputKind.VALUE: ("other",),
}


def attached_choices(kind: OutputKind) -> tuple[str, ...]:
    """What can be attached to an output of this kind; nothing for a kind unknown here."""
    return _CHOICES.get(kind, ())


@dataclass(frozen=True, slots=True)
class OutputSetting:
    """The settings of one output. The defaults are those of an output nobody has set up."""

    allowed: bool = False
    attached: str | None = None
    confirm: bool = False
    name: str = ""
    withdrawn: bool = False

    @classmethod
    def from_entry(cls, raw: object, *, layout_required: bool = True) -> OutputSetting:
        """Read an entry under `outputs`. Whatever is not clearly a release is none: only
        `allowed: true` allows, and an entry marked `withdrawn` allows nothing. An unknown
        `attached` is dropped, which keeps the output locked. With `layout_required`, a
        release whose `layout` is not exactly the integer `OUTPUT_LAYOUT` is read as
        withdrawn (a YAML file is written by the user, so it does not need the mark)."""
        if not isinstance(raw, Mapping):
            return cls()
        attached = raw.get("attached")
        if not (isinstance(attached, str) and attached in ATTACHED):
            attached = None
        confirm = raw.get("confirm")
        name = raw.get("name")
        withdrawn = raw.get("withdrawn") is True or (layout_required and _outdated(raw))
        return cls(
            allowed=raw.get("allowed") is True and not withdrawn,
            attached=attached,
            confirm=confirm if isinstance(confirm, bool) else attached == "door",
            name=name if isinstance(name, str) else "",
            withdrawn=withdrawn,
        )


def _outdated(raw: Mapping) -> bool:
    """A release without the current layout; `bool` is no integer here."""
    layout = raw.get("layout")
    has_layout = type(layout) is int and layout == OUTPUT_LAYOUT
    return raw.get("allowed") is True and not has_layout


OutputId = tuple[str, str, str]  # (instance id, device key, output key)


def _integrations_by_id(integrations: object) -> Iterator[tuple[str, Mapping]]:
    if not isinstance(integrations, list):
        return
    for entry in integrations:
        if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
            yield entry["id"], entry


def _output_entries(integration: Mapping) -> Iterator[tuple[str, str, object]]:
    """(device key, output key, raw entry) of one integration entry. The keys are text, as
    in core.readplan: a key of digits in YAML is a number."""
    devices = integration.get("devices")
    if not isinstance(devices, Mapping):
        return
    for device_key, device in devices.items():
        outputs = device.get("outputs") if isinstance(device, Mapping) else None
        if not isinstance(outputs, Mapping):
            continue
        for output, raw in outputs.items():
            yield str(device_key), str(output), raw


def _stricter_of(first: OutputSetting, second: OutputSetting) -> OutputSetting:
    """For two entries that name the same output (the keys 1 and "1"), whatever their
    order: never more than both of them allow."""
    same = first.attached == second.attached
    return OutputSetting(
        allowed=first.allowed and second.allowed and same,
        attached=first.attached if same else None,
        confirm=first.confirm or second.confirm,
        name=first.name or second.name,
        withdrawn=first.withdrawn or second.withdrawn,
    )


def releases_of(
    integrations: object, *, yaml_instances: frozenset[str] = frozenset()
) -> dict[OutputId, OutputSetting]:
    """The settings of all outputs named by a list of integration entries, allowed or not.
    Anything malformed names no output. The entries of `yaml_instances` need no `layout`."""
    found: dict[OutputId, OutputSetting] = {}
    for instance, entry in _integrations_by_id(integrations):
        required = instance not in yaml_instances
        for device_key, output, raw in _output_entries(entry):
            key = (instance, device_key, output)
            setting = OutputSetting.from_entry(raw, layout_required=required)
            found[key] = _stricter_of(found[key], setting) if key in found else setting
    return found


def outdated_releases(
    integrations: object, *, yaml_instances: frozenset[str] = frozenset()
) -> list[OutputId]:
    """The outputs of database instances whose release lacks the current layout, so that it
    allows nothing."""
    return [
        (instance, device_key, output)
        for instance, entry in _integrations_by_id(integrations)
        if instance not in yaml_instances
        for device_key, output, raw in _output_entries(entry)
        if isinstance(raw, Mapping) and raw.get("withdrawn") is not True and _outdated(raw)
    ]


def _switched_on(control: object) -> bool:
    return isinstance(control, Mapping) and control.get("active") is True


def keep_stricter(previous: Mapping, failed: Mapping) -> dict:
    """The content to go back to when the change from `previous` to `failed` is taken back:
    `previous`, tightened by what `failed` made stricter, so that undoing a change never
    revives a release. For integrations in both, an output stays allowed only if `failed`
    allows it with the same `attached`, and it asks for a confirmation if either one does.
    The master switch goes off if `failed` says so explicitly. Nothing gets freer than in
    `previous`, nothing is added, and both inputs stay as they are."""
    result = deepcopy(dict(previous))
    newer = releases_of(failed.get("integrations"))
    in_failed = {instance for instance, _ in _integrations_by_id(failed.get("integrations"))}
    for instance, entry in _integrations_by_id(result.get("integrations")):
        if instance in in_failed:
            _tighten(instance, entry, newer)
    control = failed.get("control")
    # only an explicit off, and only over an explicit on: a section must not be invented,
    # it may belong to the YAML file
    said_off = isinstance(control, Mapping) and control.get("active") is False
    if said_off and _switched_on(result.get("control")):
        result["control"]["active"] = False
    return result


def _tighten(instance: str, entry: Mapping, newer: Mapping[OutputId, OutputSetting]) -> None:
    """Makes the releases of one integration entry no freer than `newer` has them."""
    for device_key, output, raw in _output_entries(entry):
        if not isinstance(raw, dict):
            continue  # allows nothing as it is
        older = OutputSetting.from_entry(raw)
        other = newer.get((instance, device_key, output), OutputSetting())
        if older.allowed and not (other.allowed and other.attached == older.attached):
            raw["allowed"] = False
        if other.confirm and not older.confirm:
            raw["confirm"] = True


class ControlState:
    """The master switch and the releases as they apply right now.

    What the YAML file holds (a `control` section, and its integrations) applies as it was
    read at start; everything else follows the applied configuration version. Nothing here
    reads a file. `allows` does not look at the switch: `active` is a check of its own."""

    def __init__(
        self,
        *,
        active: bool = False,
        releases: Mapping[OutputId, OutputSetting] | None = None,
        yaml_instances: frozenset[str] = frozenset(),
        yaml_owns_switch: bool = False,
    ) -> None:
        self._active = active
        self._releases = dict(releases or {})
        self._yaml_instances = yaml_instances
        # the part from the YAML file, as it was at start
        self._yaml_releases = {
            key: setting for key, setting in self._releases.items() if key[0] in yaml_instances
        }
        self._yaml_switch = active if yaml_owns_switch else None
        self._withdrawn: set[OutputId] = set()
        # the number of the last withdrawal, and of the last one of each output; the latter
        # is kept when the withdrawal ends
        self._withdrawals = 0
        self._withdrawn_as: dict[OutputId, int] = {}
        self._blocked = False  # switched off ahead of the version that says so
        self._off_ticket = 0
        self._outdated: list[OutputId] = []  # releases of the start that lack the layout

    @classmethod
    def at_start(cls, config: Mapping, yaml: Mapping) -> ControlState:
        """`config` is the effective configuration, `yaml` the unchecked content of the
        YAML file, which only says what comes from there. An empty `config`: all off."""
        raw = yaml if isinstance(yaml, Mapping) else {}
        yaml_instances = frozenset(
            instance for instance, _ in _integrations_by_id(raw.get("integrations"))
        )
        state = cls(
            active=_switched_on(config.get("control")),
            releases=releases_of(config.get("integrations"), yaml_instances=yaml_instances),
            yaml_instances=yaml_instances,
            yaml_owns_switch="control" in raw,
        )
        state._outdated = outdated_releases(
            config.get("integrations"), yaml_instances=yaml_instances
        )
        return state

    @property
    def active(self) -> bool:
        return self._active and not self._blocked

    def block_off(self) -> None:
        """Switch off at once, whatever the versions say: no version lifts this block,
        only `lift_block`. The releases stay as they are."""
        self._blocked = True
        self._off_ticket += 1

    @property
    def off_ticket(self) -> int:
        """How often `block_off` was called. Whoever wants to lift the block takes this
        before it waits for anything."""
        return self._off_ticket

    def lift_block(self, ticket: int) -> None:
        """Lift the block, unless there was another `block_off` since `ticket` was taken."""
        if ticket == self._off_ticket:
            self._blocked = False

    @property
    def blocked_off(self) -> bool:
        return self._blocked

    @property
    def yaml_owns_switch(self) -> bool:
        return self._yaml_switch is not None

    @property
    def outdated(self) -> list[OutputId]:
        """The outputs whose release, as read at start, dates from before the regrouping."""
        return list(self._outdated)

    def from_yaml(self, instance: str) -> bool:
        return instance in self._yaml_instances

    def setting(self, id: OutputId) -> OutputSetting | None:
        found = self._releases.get(id)
        if found is not None and found.allowed and id in self._withdrawn:
            withdrawn: OutputSetting = replace(found, allowed=False, withdrawn=True)
            return withdrawn
        return found

    def settings(self) -> dict[OutputId, OutputSetting]:
        """The settings of all instances, as they apply right now."""
        return {key: self.setting(key) for key in self._releases}

    def settings_of(self, instance: str) -> dict[tuple[str, str], OutputSetting]:
        """The settings of one instance by (device key, output key)."""
        return {key[1:]: self.setting(key) for key in self._releases if key[0] == instance}

    def allows(self, id: OutputId, kind: OutputKind) -> bool:
        setting = self.setting(id)
        return (
            setting is not None and setting.allowed and setting.attached in attached_choices(kind)
        )

    def apply_version(self, content: Mapping) -> None:
        """Take over an activated configuration version. All or nothing: if `content`
        cannot be read, this raises and the state stays as it was."""
        releases = {
            key: setting
            for key, setting in releases_of(content.get("integrations")).items()
            if key[0] not in self._yaml_instances
        }
        releases.update(self._yaml_releases)
        if self._yaml_switch is None:
            active = _switched_on(content.get("control"))
        else:
            active = self._yaml_switch
        self._active, self._releases = active, releases
        # a withdrawal ends once a version itself no longer allows the output. A version
        # without the instance says nothing about it: going back would bring the release
        named = {instance for instance, _ in _integrations_by_id(content.get("integrations"))}
        self._withdrawn = {
            key
            for key in self._withdrawn
            if key[0] not in named or (key in releases and releases[key].allowed)
        }

    def withdraw(self, id: OutputId) -> bool:
        """Lock an output at once, ahead of the version that says so. False for an
        instance from YAML: the platform cannot change that one."""
        if self.from_yaml(id[0]):
            return False
        self._withdrawals += 1
        self._withdrawn_as[id] = self._withdrawals
        self._withdrawn.add(id)
        return True

    def lock_again(self, id: OutputId) -> None:
        """Restore the lock of a withdrawal a version may have ended. It is no new
        withdrawal: a request that arrived since the first one still ends it."""
        if not self.from_yaml(id[0]):
            self._withdrawn.add(id)

    @property
    def withdrawal_stamp(self) -> int:
        """How many withdrawals there were. A request that may end some takes this before
        it waits for anything."""
        return self._withdrawals

    def forget_withdrawn(self, id: OutputId, stamp: int | None = None) -> None:
        """End a withdrawal. With `stamp`, only if the output was not withdrawn since
        that was taken: what a request cannot have meant stays."""
        if stamp is None or self._withdrawn_as.get(id, 0) <= stamp:
            self._withdrawn.discard(id)

    def unsaved_withdrawals(self) -> set[tuple[str, str]]:
        """The devices (instance id, device key) with an output that the version applied
        allows although it is withdrawn."""
        return {
            (instance, device_key)
            for instance, device_key, output in self._withdrawn
            if (found := self._releases.get((instance, device_key, output))) and found.allowed
        }

    def withdraw_absent(
        self, present_of: Callable[[str, str], frozenset[str] | None]
    ) -> set[tuple[str, str]]:
        """Withdraw every allowed output that is known to be gone: `present_of` names the
        outputs a device has by (instance id, device key), None if that is not known.
        Returns the devices something was withdrawn from. Instances from YAML stay."""
        found = set()
        for id, setting in self.settings().items():
            if not setting.allowed:
                continue
            instance, device_key, output = id
            present = present_of(instance, device_key)
            if present is not None and output not in present and self.withdraw(id):
                found.add((instance, device_key))
        return found

    def close(self) -> None:
        """Switch off and allow nothing until the next applied version."""
        self._active, self._releases = False, {}

    def summary(self) -> dict[str, object]:
        settings = (self.setting(key) for key in self._releases)
        allowed = [setting for setting in settings if setting.allowed]
        locked = sum(setting.attached is None for setting in allowed)
        return {
            "active": self.active,
            "allowed_outputs": len(allowed) - locked,
            "locked_outputs": locked,
        }
