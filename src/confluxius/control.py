"""The way from a command to a device plugin: the source of write points with its three
protection layers, the executor that calls the plugin, and the bridge from published states to
the command manager.

Layers, checked in this order, each with its own reason:
1. the master switch, `control.active` (off when delivered)    -> `control_off`
2. a write point of the verified profile the device is read by, on a plugin that can write
                                                               -> `point_not_writable`
3. the release of the output the point belongs to (nothing is released when delivered; only
   the write point says which output that is, so this comes after 2) -> `output_not_released`
The role of the user (a fourth layer) is checked by the command core. A switch output with a
door attached is in addition never switched on for good         -> `on_not_allowed`

The master switch and the releases are read from `ControlState` at every check, so a change
applies without a restart: at acceptance, before a command is stored as sent, and once more
right before the plugin is told to write.

Logs carry codes and ids only: never a value text, an address or an exception text of a
plugin."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from decimal import Decimal

from confluxius.commands import CommandManager
from confluxius.core.bus import EventBus, SubscriptionClosed
from confluxius.core.commands import (
    CommandView,
    ExecutionResult,
    Failed,
    WriteTarget,
    Written,
)
from confluxius.core.events import StateChanged
from confluxius.core.outputs import ControlState, OutputId, attached_choices
from confluxius.core.registry import Registry, RegistryError, device_uid
from confluxius.core.state import Quality, StateManager
from confluxius.plugin_api import EntityType, OutputAction, OutputKind, WriteRefused
from confluxius.plugins.instance_facts import InstanceFacts
from confluxius.plugins.profile_writer import Writer

log = logging.getLogger(__name__)
_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")


def as_decimal(value: object) -> Decimal | None:
    """A published value as a number for `observe`: Decimals as they are, booleans as 0/1;
    text, nothing and non-finite numbers are not a reading to confirm a setpoint with."""
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, Decimal) and value.is_finite():
        return value
    return None


class StateReader:
    """The value an entity has now for the reconciliation: a valid number that was received
    since `since` (the start of the platform), never one restored from an earlier run."""

    def __init__(self, states: StateManager, registry: Registry, since: datetime) -> None:
        self._states = states
        self._registry = registry
        self._since = since

    def __call__(self, entity_id: str) -> Decimal | None:
        try:
            record = self._registry.entity_by_id(entity_id)
        except RegistryError:
            return None
        state = self._states.get(record.uid)
        if state is None or state.quality is not Quality.VALID or state.received_at < self._since:
            return None
        return as_decimal(state.value)


def _output_id(host: InstanceFacts, target: WriteTarget) -> OutputId:
    """The release that counts: the one of the instance that owns the device now; while
    none does, of the one the target was built for."""
    owner = host.device_owner(device_uid(target.integration, target.device_key))
    return (owner or target.instance, target.device_key, target.output)


def _send_block(
    host: InstanceFacts, control: ControlState, target: WriteTarget, setpoint: Decimal
) -> str | None:
    """Why this setpoint must not be sent now, or None. `target.write_point` must be the
    one the device has now (the executor compares them), as it names output and kind."""
    if not control.active:
        return "control_off"
    output = _output_id(host, target)
    kind = target.write_point.kind
    if not control.allows(output, kind):
        return "output_not_released"
    # a door or gate behind a switch or light output: never on for good (off, buttons and
    # the brightness of a light stay: that entity is no switch)
    if (
        kind in (OutputKind.SWITCH, OutputKind.LIGHT)
        and target.entity_type is EntityType.SWITCH
        and setpoint != 0
        and control.setting(output).attached == "door"
    ):
        return "on_not_allowed"
    return None


class HostWritePoints:
    """The `WritePointSource` of the platform: entity -> write target, if all layers are open."""

    def __init__(self, registry: Registry, host: InstanceFacts, control: ControlState) -> None:
        self._registry = registry
        self._host = host
        self._control = control
        self._warned: set[OutputId] = set()  # outputs whose `attached` does not fit

    def send_block(self, target: WriteTarget, setpoint: Decimal) -> str | None:
        reason = _send_block(self._host, self._control, target, setpoint)
        if reason == "output_not_released":
            self._warn_mismatch(_output_id(self._host, target), target.write_point.kind)
        return reason

    def needs_confirmation(self, target: WriteTarget) -> bool:
        setting = self._control.setting(_output_id(self._host, target))
        return setting is not None and setting.confirm

    def is_gone(self, entity_id: str) -> bool:
        try:
            return self._registry.entity_by_id(entity_id).orphaned
        except RegistryError:
            return True

    def write_target(self, entity_id: str) -> WriteTarget | None:
        return self._check(entity_id)[0]

    def block_reason(self, entity_id: str) -> str:
        return self._check(entity_id)[1]

    def _check(self, entity_id: str) -> tuple[WriteTarget | None, str]:
        try:
            entity = self._registry.entity_by_id(entity_id)
            device = self._registry.device(entity.device_uid)
        except RegistryError:
            return None, "unknown_entity"
        if not entity.active:
            return None, "unknown_entity"
        if not self._control.active:
            return None, "control_off"
        points = self._host.write_points(entity.device_uid)
        point = points.get(entity.description.point)
        if point is None or self._host.writer(entity.device_uid) is None:
            return None, "point_not_writable"
        target = WriteTarget(
            entity_id=entity.entity_id,
            integration=device.integration,
            device_key=device.device_key,
            entity_type=entity.description.entity_type,
            write_point=point,
            instance=self._host.device_owner(entity.device_uid) or "",
            output_points=tuple(
                sorted(
                    name
                    for name, other in points.items()
                    if other.output == point.output and other.action != OutputAction.STOP
                )
            ),
            stop_points=frozenset(
                name for name, other in points.items() if other.action == OutputAction.STOP
            ),
        )
        output = _output_id(self._host, target)
        if not self._control.allows(output, point.kind):
            self._warn_mismatch(output, point.kind)
            return None, "output_not_released"
        return target, ""

    def _warn_mismatch(self, output: OutputId, kind: OutputKind | None) -> None:
        """Say once why an output the user allowed stays locked: nothing, or nothing that
        fits its kind, is said to be attached."""
        setting = self._control.setting(output)
        if setting is None or not setting.allowed or setting.attached in attached_choices(kind):
            return
        if output not in self._warned:
            self._warned.add(output)
            log.warning(
                "plugin instance %s: output %s: attached_mismatch, it stays locked",
                output[0],
                output[2],
            )


class HostExecutor:
    """Calls `write` of the device plugin. All layers are checked once more right before:
    the write points of a device can change when it is recognised anew, and control can be
    switched off or a release taken back at any time. Between that check and the call there
    is no `await`."""

    def __init__(self, registry: Registry, host: InstanceFacts, control: ControlState) -> None:
        self._registry = registry
        self._host = host
        self._control = control

    async def execute(self, command: CommandView) -> ExecutionResult:
        target = command.target
        uid = device_uid(target.integration, target.device_key)
        plugin: Writer | None = self._host.writer(uid)
        if plugin is None:  # the instance ended (its write points are gone with it)
            return Failed("device_unavailable")
        # the write point as it is now, with its limits: a device recognised anew may have
        # stricter ones than the command was accepted under
        if self._host.write_points(uid).get(target.write_point.point) != target.write_point:
            return Failed("point_not_writable")
        blocked = _send_block(self._host, self._control, target, command.setpoint)
        if blocked is not None:
            return Failed(blocked)
        try:
            result = await plugin.write(target.write_point.point, command.setpoint)
        except WriteRefused as refusal:
            # `code` is a plain attribute: checked again here, at the border to the log
            code = refusal.code
            ok = isinstance(code, str) and _CODE.fullmatch(code) is not None
            return Failed(code if ok else "write_refused")
        return Written(result.readback, unchanged=result.unchanged)


class StateBridge:
    """Hands every published numeric value of an entity to `CommandManager.observe`, which
    confirms a command waiting for it (a device that takes the value over later). Never
    blocks the publisher: the bus keeps a bounded queue for this subscriber."""

    def __init__(
        self,
        bus: EventBus,
        registry: Registry,
        manager: CommandManager,
        *,
        name: str = "control-bridge",
    ) -> None:
        self._bus = bus
        self._registry = registry
        self._manager = manager
        self._name = name

    async def run(self) -> None:
        subscription = self._bus.subscribe(StateChanged, name=self._name, maxsize=200)
        try:
            while True:
                try:
                    event = await subscription.get()
                except SubscriptionClosed:
                    return
                await self._offer(event.state)
        finally:
            subscription.close()

    async def _offer(self, state) -> None:
        if state.quality is not Quality.VALID:
            return
        value = as_decimal(state.value)
        if value is None:
            return
        try:
            entity_id = self._registry.entity(state.entity_uid).entity_id
        except RegistryError:
            return
        try:
            await self._manager.observe(entity_id, value)
        except Exception as error:  # noqa: BLE001 - the bridge must outlive one bad reading
            log.warning("state bridge: observe failed: %s", type(error).__name__)
