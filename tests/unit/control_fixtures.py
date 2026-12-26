"""A simulated writable device and the whole control path around it (phase 8b1)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

from command_fixtures import open_db, settings
from test_host_scheduling import EXAMPLE, FakeConnection, FakeScheduler

from confluxius.commands import CommandManager, NoWritePoints
from confluxius.control import HostExecutor, HostWritePoints, StateBridge
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.outputs import ControlState, OutputSetting
from confluxius.core.registry import Registry, device_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import (
    DeviceIntegration,
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    OutputAction,
    WritePoint,
    WriteRefused,
    WriteResult,
    discovery_from_profile,
)
from confluxius.plugin_api.manifest import PLATFORMS, Manifest
from confluxius.plugin_api.profile import ProfilePoint
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.host import PluginHost
from confluxius.plugins.instances import HostSettings, InstanceConfig
from confluxius.plugins.profiles import load_profile
from confluxius.storage.commands_settings import CommandsSettings

PROFILE, _ = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)  # field_tested

# the same device with a button `pulse`, an output of its own; a YAML profile cannot say this
_PULSE = ProfilePoint(
    name="pulse",
    entity=EntityDescription(
        point="pulse",
        name="entity.pulse",
        entity_type=EntityType.BUTTON,
        measurement_class="other",
        unit=None,
    ),
    stages={},
    write=WritePoint(
        point="pulse",
        minimum=Decimal(1),
        maximum=Decimal(1),
        step=Decimal(1),
        min_interval_seconds=0,
        action=OutputAction.PULSE,
    ),
)
BUTTON_PROFILE = replace(PROFILE, points={**PROFILE.points, "pulse": _PULSE})


class SimDevice(DeviceIntegration):
    """The device a test writes to. Its behaviour comes from the instance settings:
    `mode` is accept | no_readback | stuck | delayed | refuse | refuse_late | refuse_text | raise | hang."""

    settings_schema = Field(
        kind="object",
        fields={
            "key": Field(kind="string", default="SN1"),
            "mode": Field(kind="string", default="accept"),
        },
    )
    calls: ClassVar[
        list[tuple[str, str, Decimal]]
    ] = []  # (device key, point, value), all instances

    async def setup(self, context):
        self.context = context
        self.key = context.settings.get("key", "SN1")
        self.mode = context.settings.get("mode", "accept")

    async def discover(self) -> Discovery:
        found = discovery_from_profile(
            self.context.profile, self.context.variant, device_key=self.key, interval_seconds=1
        )
        return found

    async def write(self, point: str, value: Decimal) -> WriteResult:
        self.calls.append((self.key, point, value))
        if self.mode == "accept":
            return WriteResult(value)
        if self.mode == "no_readback":
            return WriteResult(None)
        if self.mode == "refuse":
            raise WriteRefused("value_rejected")
        if self.mode == "refuse_late":  # the code is changed after the constructor checked it
            refusal = WriteRefused("value_rejected")
            refusal.code = "pw=geheim 10.0.0.7"
            raise refusal
        if self.mode == "refuse_text":
            raise WriteRefused("Wert: geheim 10.0.0.7")
        if self.mode == "raise":
            raise RuntimeError("secret 10.0.0.7 token")
        if self.mode == "hang":
            await asyncio.Event().wait()
        if self.mode == "stuck":  # reads back a value that stays wrong
            return WriteResult(Decimal(0))
        if self.mode == "delayed":
            asyncio.ensure_future(self._take_over(point, value))
            return WriteResult(Decimal(0))
        raise AssertionError(self.mode)

    async def _take_over(self, point: str, value: Decimal) -> None:
        await self.context.sleep(3)
        self.context.publish(self.key, point, value)


@dataclass
class Control:
    clock: FakeClock
    bus: EventBus
    registry: Registry
    host: PluginHost
    states: StateManager
    manager: CommandManager
    db: object
    settings: CommandsSettings
    control: ControlState
    entity_ids: dict[str, str] = field(default_factory=dict)  # device key -> charge_limit id
    button_ids: dict[str, str] = field(default_factory=dict)  # device key -> pulse id

    def uid(self, key: str = "SN1") -> str:
        return device_uid("dev", key)


def version(active: bool = True, releases: dict | None = None) -> dict:
    """The content of a configuration version: the master switch and, per
    `(instance id, device key, output key)`, what is attached to an allowed output."""
    entries: dict[str, dict] = {}
    for (instance, device_key, output), attached in (releases or {}).items():
        entry = entries.setdefault(instance, {"id": instance, "devices": {}})
        outputs = entry["devices"].setdefault(device_key, {"outputs": {}})["outputs"]
        outputs[output] = {"allowed": True, "attached": attached, "layout": 2}
    return {"control": {"active": active}, "integrations": list(entries.values())}


def released_limit(*keys: str, attached: str = "other") -> dict:
    """The releases of the output `charge_limit` of these device keys, for `version`."""
    return {(f"inst-{key}", key, "charge_limit"): attached for key in keys}


def device_settings(*specs: tuple[str, str]) -> list[dict]:
    return [{"key": key, "mode": mode} for key, mode in specs]


@asynccontextmanager
async def control_env(
    path: Path,
    *devices: tuple[str, str],
    active: bool = True,
    released: tuple[str, ...] | None = None,
    button: bool = False,
    **setting_overrides,
) -> AsyncIterator[Control]:
    """Host with one `SimDevice` instance per `(device key, mode)`, the command manager with
    the real source and executor, and the state bridge, all on one fake clock. `released`:
    the device keys whose output `charge_limit` is allowed with `attached: other` (None: all
    of them). With `button` the devices also have the button `pulse`, which is not
    released."""
    devices = devices or (("SN1", "accept"),)
    SimDevice.calls = []
    clock = FakeClock()
    bus = EventBus()
    registry = Registry(default_catalog())
    selector = SourceSelector(clock, bus, hold_seconds=60)
    states = StateManager(clock, bus, observer=selector.observe)
    host = PluginHost(
        clock=clock,
        bus=bus,
        registry=registry,
        states=states,
        sources=selector,
        settings=HostSettings(default_interval=12.0),
        scheduler=FakeScheduler(),
    )
    manifest = Manifest(
        id="dev",
        version="1.0.0",
        kind="device",
        entry="plugin:X",
        api=">=0.33,<0.34",
        platforms=PLATFORMS,
    )
    candidate = Candidate(
        directory=Path("."), manifest=manifest, problems=[], warnings=[], plugin_class=SimDevice
    )
    candidate.profiles.append(BUTTON_PROFILE if button else PROFILE)
    instances = [
        InstanceConfig(
            id=f"inst-{key}",
            plugin="dev",
            enabled=True,
            settings={"key": key, "mode": mode},
            path=("integrations", index),
            connection=FakeConnection(),
            profile="ex_1000",
            variant="modbus",
        )
        for index, (key, mode) in enumerate(devices)
    ]
    host.prepare([candidate], instances)
    keys = [key for key, _ in devices]
    uids = [device_uid("dev", key) for key in keys]
    config = settings(device_min_interval_seconds=0, **setting_overrides)
    state = ControlState(
        active=active,
        releases={
            id: OutputSetting(allowed=True, attached=attached)
            for id, attached in released_limit(*(keys if released is None else released)).items()
        },
    )
    db = await open_db(path)
    manager = CommandManager(
        database=db,
        clock=clock,
        settings=config,
        targets=NoWritePoints(),
        executor=None,
    )
    await manager.start()
    manager.connect(
        HostWritePoints(registry, host.facts, state),
        HostExecutor(registry, host.facts, state),
        control_status=state.summary,
        entity_type=lambda entity_id: registry.entity_by_id(entity_id).description.entity_type,
    )
    host_task = asyncio.create_task(host.run())
    bridge_task = asyncio.create_task(StateBridge(bus, registry, manager).run())
    try:
        await clock.advance(0)
        for _ in range(400):
            if all(host.facts.write_points(uid) for uid in uids):
                break
            await asyncio.sleep(0.005)
        else:
            raise AssertionError("the devices never registered")
        control = Control(clock, bus, registry, host, states, manager, db, config, state)
        for key, uid in zip(keys, uids, strict=True):
            for record in registry.entities(uid):
                if record.description.point == "charge_limit":
                    control.entity_ids[key] = record.entity_id
                elif record.description.point == "pulse":
                    control.button_ids[key] = record.entity_id
        yield control
    finally:
        bridge_task.cancel()
        await manager.stop()
        await host.stop(clock.monotonic() + 5)
        host_task.cancel()
        await asyncio.gather(host_task, bridge_task, return_exceptions=True)
        await db.close()
