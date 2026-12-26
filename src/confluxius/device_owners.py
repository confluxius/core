"""Which setup (integration instance) a device belongs to, also while the device is silent: a
device can be changed and removed whether it answers, has answered once or never did."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

from confluxius.core.registry import DeviceRecord, Registry, RegistryError


class _Setup(Protocol):
    @property
    def instance_id(self) -> str: ...

    @property
    def plugin_id(self) -> str: ...

    @property
    def title(self) -> str: ...


class _Host(Protocol):
    def status(self) -> Sequence[_Setup]: ...

    def devices_of(self, instance_id: str) -> tuple[str, ...]: ...


class DeviceOwners:
    def __init__(self, registry: Callable[[], Registry], host: Callable[[], _Host | None]) -> None:
        self._registry = registry  # another one once the database is open
        self._host = host

    def setup_of(self, uid: str) -> str | None:
        """The setup that registered the device in this run, else the one that did so last, if it
        is still there. None: no setup is known for it."""
        host = self._host()
        if host is None:
            return None
        setups = host.status()
        for setup in setups:
            if uid in host.devices_of(setup.instance_id):
                return setup.instance_id
        try:
            device = self._registry().device(uid)
        except RegistryError:
            return None
        if self._registry().device_removed(uid):
            return None
        same_plugin = [s for s in setups if s.plugin_id == device.integration]
        if device.instance:
            return next(
                (s.instance_id for s in same_plugin if s.instance_id == device.instance), None
            )
        return self._by_name(device, same_plugin)

    def devices_of(self, instance_id: str) -> tuple[str, ...]:
        """The devices of a setup, silent ones included."""
        return tuple(
            d.uid for d in self._registry().devices() if self.setup_of(d.uid) == instance_id
        )

    def _by_name(self, device: DeviceRecord, setups: Sequence[_Setup]) -> str | None:
        """For a device from before its setup was stored: the setup whose title it bears. Only
        a name that fits exactly once on both sides is a proof."""
        named = [s.instance_id for s in setups if s.title and s.title == device.name]
        twins = [
            d
            for d in self._registry().devices()
            if (d.integration, d.name) == (device.integration, device.name)
            and not d.instance
            and not self._registry().device_removed(d.uid)
        ]
        return named[0] if len(named) == 1 and len(twins) == 1 else None
