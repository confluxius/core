"""The outputs of all devices as the interface lists them: what the running plugins say they
can write, joined with what the user set for it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection

from confluxius.core.outputs import ControlState, OutputId, OutputSetting, attached_choices
from confluxius.core.processing import plain
from confluxius.core.registry import Registry, device_uid
from confluxius.plugin_api import OutputKind, WritePoint
from confluxius.plugins.instance_facts import InstanceFacts


def limits_of(point: WritePoint, unit: str | None) -> dict:
    """What a client needs to offer a writable value: numbers as text, like the rest of the API."""
    return {
        "minimum": str(plain(point.minimum)),
        "maximum": str(plain(point.maximum)),
        "step": None if point.step is None else str(plain(point.step)),
        "values": [str(plain(value)) for value in point.values],
        "unit": unit,
    }


class OutputsService:
    def __init__(
        self,
        *,
        control: ControlState,
        registry: Registry,
        host: Callable[[], InstanceFacts | None],
        plugin_of: Callable[[str], str | None],
        editable: Callable[[], Awaitable[Collection[str]]],
    ) -> None:
        self._control = control
        self._registry = registry
        self._host = host
        self._plugin_of = plugin_of  # instance id -> plugin id; None: not known
        self._editable = editable  # the instances of the active version

    async def list(self, device_uid: str | None = None) -> dict:
        """All outputs (of one device with `device_uid`): those known now, and stored
        settings to which no output is known."""
        editable = await self._editable()
        # no await from here on: the whole list shows one moment
        items = self._known(editable)
        found = {(item["instance"], item["device_key"], item["key"]) for item in items}
        items += [
            self._unknown(output, setting, editable)
            for output, setting in self._control.settings().items()
            if output not in found
        ]
        if device_uid is not None:
            items = [item for item in items if item["device_uid"] == device_uid]
        items.sort(key=lambda item: (item["instance"], item["device_key"], item["key"]))
        return {"control_active": self._control.active, "items": items}

    def _known(self, editable: Collection[str]) -> list[dict]:
        """The outputs of the devices, each under the instance that owns the device now."""
        host = self._host()
        if host is None:
            return []
        items = []
        for device in self._registry.devices():
            owner = host.device_owner(device.uid)
            if owner is None:
                continue
            points = host.write_points(device.uid)
            writable = host.writer(device.uid) is not None
            groups: dict[str, list[WritePoint]] = {}
            for point in points.values():
                groups.setdefault(point.output, []).append(point)
            records = [r for r in self._registry.entities(device.uid) if r.active]
            for key, group in groups.items():
                output = (owner, device.device_key, key)
                kind = group[0].kind
                names = {point.point for point in group}
                values = [
                    {
                        "entity_id": record.entity_id,
                        "point": record.description.point,
                        "entity_type": record.description.entity_type.value,
                        "action": points[record.description.point].action,
                        "writable": writable,
                        "limits": limits_of(
                            points[record.description.point], record.description.unit
                        ),
                    }
                    for record in records
                    if record.description.point in names
                ]
                released = self._control.allows(output, kind)
                item = self._item(
                    output,
                    device.uid,
                    kind,
                    self._control.setting(output) or OutputSetting(),
                    editable,
                    self._blocked(released, writable),
                )
                items.append({**item, "values": values})
        return items

    def _unknown(self, output: OutputId, setting: OutputSetting, editable: Collection[str]) -> dict:
        instance, device_key, _ = output
        plugin = self._plugin_of(instance)
        uid = None if plugin is None else device_uid(plugin, device_key)
        # the kind is unknown, so only the setting itself says whether it is released
        released = setting.allowed and setting.attached is not None
        return self._item(output, uid, None, setting, editable, self._blocked(released, False))

    def _blocked(self, released: bool, writable: bool) -> str | None:
        """The first reason that keeps an output from being operated."""
        if not self._control.active:
            return "control_off"
        if not released:
            return "output_not_released"
        return None if writable else "device_unavailable"

    @staticmethod
    def _item(
        output: OutputId,
        uid: str | None,
        kind: OutputKind | None,
        setting: OutputSetting,
        editable: Collection[str],
        blocked: str | None,
    ) -> dict:
        instance, device_key, key = output
        return {
            "device_uid": uid,
            "device_key": device_key,
            "instance": instance,
            "key": key,
            "kind": kind,
            "editable": instance in editable,
            "attached_choices": list(attached_choices(kind)),
            "settings": {
                "allowed": setting.allowed,
                "attached": setting.attached,
                "confirm": setting.confirm,
                "name": setting.name,
            },
            "withdrawn": setting.withdrawn,
            "blocked": blocked,
            "values": [],
        }
