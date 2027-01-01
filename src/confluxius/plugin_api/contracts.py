"""Contracts of the public plugin API: plugin kinds, base classes, context, discovery."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

from confluxius.plugin_api.communication import Connection, Link
from confluxius.plugin_api.forms import FieldError, Form, Option
from confluxius.plugin_api.messages import BrokerProtocol, BrokerSettings
from confluxius.plugin_api.reading import PointReader, PointResult, PointWriter, Raw
from confluxius.plugin_api.schema import Field
from confluxius.plugin_api.series import DEFAULT_RESOLUTION, Series, SeriesPoint, SeriesResult
from confluxius.plugin_api.vocabulary import EntityDescription, Quality

if TYPE_CHECKING:
    from confluxius.plugin_api.export import Selection
    from confluxius.plugin_api.history import HistoryFeed
    from confluxius.plugin_api.profile import DeviceProfile, ProfileVariant
    from confluxius.plugin_api.setup import Setup

Value = Decimal | bool | str | None


class PluginKind(StrEnum):
    PROTOCOL = "protocol"
    DEVICE = "device"
    SERVICE = "service"
    EXPORT = "export"


class PluginError(Exception):
    """A plugin violation with a stable code and parameters."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code, params)
        self.code = code
        self.params = params

    def __str__(self) -> str:
        return f"{self.code} {self.params}"


_REFUSAL_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")


class WriteRefused(PluginError):
    """The device surely did not take the command (raised by `DeviceIntegration.write`).

    The code ends up in the command log: only a fixed identifier is kept, any other text
    (which could carry addresses or secrets) becomes `write_refused`."""

    def __init__(self, code: str) -> None:
        safe = code if isinstance(code, str) and _REFUSAL_CODE.fullmatch(code) else "write_refused"
        super().__init__(safe)


@dataclass(frozen=True, slots=True)
class WriteResult:
    """What `DeviceIntegration.write` reports: the value read back from the device after
    writing, `None` if the device cannot be read back."""

    readback: Decimal | None = None
    #: True if the device already held the value and nothing was written
    unchanged: bool = False

    def __post_init__(self) -> None:
        if self.readback is not None and not (
            isinstance(self.readback, Decimal) and self.readback.is_finite()
        ):
            raise ValueError("a read-back value must be a finite Decimal")


def _positive(value: float) -> bool:
    return math.isfinite(value) and value > 0


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadGroup:
    name: str
    points: tuple[str, ...]
    interval_seconds: float | None = None
    contiguous: bool = False  # the device needs one uninterrupted read

    def __post_init__(self) -> None:
        if not self.points:
            raise ValueError("a read group needs at least one point")
        if len(set(self.points)) != len(self.points):
            raise ValueError("a read group must not repeat a point")
        if self.interval_seconds is not None and not _positive(self.interval_seconds):
            raise ValueError("the interval of a read group must be positive")


class OutputKind(StrEnum):
    """What an output is: the one thing the user operates (since 0.24.0)."""

    SWITCH = "switch"
    LIGHT = "light"
    ROLLER = "roller"
    VALUE = "value"  # a writable single value that is none of the others


class OutputAction(StrEnum):
    """What a write point does for its output (since 0.24.0)."""

    STATE = "state"
    LEVEL = "level"
    POSITION = "position"
    UP = "up"
    DOWN = "down"
    STOP = "stop"
    PULSE = "pulse"


@dataclass(frozen=True, slots=True, kw_only=True)
class WritePoint:
    """The limits of a writable point, and the output it belongs to. The platform takes all of
    it from the profile the device is read by, never from what a discovery claims alone."""

    point: str
    minimum: Decimal
    maximum: Decimal
    step: Decimal | None = None
    confirm_seconds: float = 30.0
    tolerance: Decimal = Decimal(0)
    min_interval_seconds: float = 60.0
    # since 0.24.0: points naming the same `output` are operated as one thing
    output: str = ""  # "" = the point is an output of its own
    kind: OutputKind | None = None  # None: switch if the output has a SWITCH point, else value
    # STOP counts only on a BUTTON point with limits 1 to 1, once per output
    action: OutputAction | None = None
    # since 0.32.0: the allowed raw values when they have gaps; empty: every step in between
    values: tuple[Decimal, ...] = ()

    def __post_init__(self) -> None:
        if not (self.minimum.is_finite() and self.maximum.is_finite()):
            raise ValueError("the limits of a write point must be finite")
        if self.minimum > self.maximum:
            raise ValueError("the minimum of a write point must not exceed the maximum")
        if self.step is not None and not (self.step.is_finite() and self.step > 0):
            raise ValueError("the step of a write point must be positive")
        if not _positive(self.confirm_seconds):
            raise ValueError("the confirm time of a write point must be positive")
        if not (self.tolerance.is_finite() and self.tolerance >= 0):
            raise ValueError("the tolerance of a write point must not be negative")
        if not (math.isfinite(self.min_interval_seconds) and self.min_interval_seconds >= 0):
            raise ValueError("the minimum interval of a write point must not be negative")
        if self.min_interval_seconds > 86_400:
            raise ValueError("the minimum interval of a write point must not exceed a day")


@dataclass(frozen=True, slots=True, kw_only=True)
class Capability:
    key: str
    point: str
    minimum: Decimal | None = None
    maximum: Decimal | None = None

    def __post_init__(self) -> None:
        for limit in (self.minimum, self.maximum):
            if limit is not None and not (isinstance(limit, Decimal) and limit.is_finite()):
                raise ValueError("the limits of a capability must be finite decimals")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("the minimum of a capability must not exceed the maximum")


@dataclass(frozen=True, slots=True, kw_only=True)
class Discovery:
    device_key: str  # stable: serial or hardware address, never the network address
    name: str
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    entities: tuple[EntityDescription, ...] = ()
    read_groups: tuple[ReadGroup, ...] = ()
    write_points: tuple[WritePoint, ...] = ()
    capabilities: tuple[Capability, ...] = ()
    push_interval_seconds: float | None = None  # expected spacing of reported values

    def __post_init__(self) -> None:
        entity_points = {entity.point for entity in self.entities}
        # read groups may name helper points that are not entities (read together)
        if any(write.point not in entity_points for write in self.write_points):
            raise ValueError("a write point must name an entity point")
        if any(capability.point not in entity_points for capability in self.capabilities):
            raise ValueError("a capability must name an entity point")
        if self.push_interval_seconds is not None and not _positive(self.push_interval_seconds):
            raise ValueError("the push interval must be positive")


@dataclass(frozen=True, slots=True, kw_only=True)
class StateView:
    """What an export plugin sees of a state."""

    entity_uid: str
    entity_id: str
    value: Value
    measured_at: datetime
    quality: Quality
    unit: str | None = None
    integration: str = ""  # the instance that registered the device; "" while unknown
    device_key: str = ""


@dataclass(frozen=True, slots=True)
class SiteLocation:
    """Where the installation is (since 0.17.0): latitude and longitude in degrees."""

    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """What an export plugin sees of a device."""

    uid: str
    name: str
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""


@dataclass(frozen=True, slots=True)
class EntityInfo:
    """What an export plugin sees of an entity's description (`describe_entities`)."""

    entity_uid: str
    entity_id: str
    name: str  # the user's name, else the description's name in the platform language
    entity_type: str
    measurement_class: str
    unit: str | None
    value_behavior: str
    device: DeviceInfo
    integration: str = ""  # the instance that registered the device; "" while unknown
    device_key: str = ""


class StateFeed(Protocol):
    def __aiter__(self) -> AsyncIterator[StateView]: ...

    @property
    def dropped(self) -> int: ...


@dataclass(frozen=True, slots=True)
class SourceValue:
    """What a watch reads of one source (since 0.18.0). `value` only while the source is a
    valid number, else None. `substituted`: that number is itself a partial result (it
    carries `Flag.SUBSTITUTED`)."""

    value: Decimal | None
    measured_at: datetime | None
    unit: str | None
    substituted: bool = False


class SourceWatch(Protocol):
    async def changed(self) -> None:
        """Return once a declared source, the set of entities or the graph of declarations
        changed since the last return; the first call returns at once. Everything published
        without a pause in between is seen by one return."""
        ...

    def read(self, source_uid: str) -> SourceValue | None:
        """A declared source (`not_allowed` otherwise); None if there is no active entity."""
        ...

    def cyclic(self, target_uid: str) -> bool:
        """Is this target computed from itself, over the declarations of all instances?"""
        ...

    def origins(self, target_uid: str) -> Mapping[str, str]:
        """The values this target comes from that no instance computes, followed through
        other targets: uid -> value behaviour (empty while there is no such entity).
        Members of a cycle are none of them."""
        ...


class PluginContext(Protocol):
    instance_id: str
    plugin_id: str
    settings: Mapping[str, Any]
    log: logging.Logger
    profiles: Sequence[DeviceProfile]  # empty for non-device plugins
    profile: DeviceProfile | None  # the profile chosen for this instance, if any
    variant: ProfileVariant | None  # and its variant (the only one if the profile has one)

    @property
    def location(self) -> SiteLocation | None:
        """The site location of the installation (since 0.17.0); None while latitude or
        longitude is not configured."""
        ...

    def utc_now(self) -> datetime: ...

    def monotonic(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...

    def register_device(self, discovery: Discovery) -> str:
        """Register the device and return its uid."""
        ...

    def use_profile(self, discovery: Discovery, profile: DeviceProfile, variant: str) -> str:
        """For a plugin with `learns_devices`: register the device like `register_device`, then
        let the platform read it by the read groups of `discovery` through `variant` of
        `profile` (the reader comes from the connection of the instance). A second call
        (the device was recognised anew) replaces the read jobs. Returns the device uid.
        Raises `PluginError` (`not_learning`, `unknown_variant`, `closed`)."""
        ...

    def publish(
        self,
        device_key: str,
        point: str,
        value: Value,
        *,
        measured_at: datetime | None = None,
        quality: Quality = Quality.VALID,
    ) -> bool: ...

    async def publish_series(
        self,
        name: str,
        points: Sequence[SeriesPoint],
        *,
        resolution: timedelta = DEFAULT_RESOLUTION,
        unit: str = "",
    ) -> SeriesResult:
        """Store `points` as the next version of the series `<instance id>/<name>`. When the
        points equal the newest version nothing is written (`created` is False). Not for
        protocol plugins. Raises `PluginError`: `invalid_series` (parameter `field`: `name`,
        `points`, `resolution` or `unit`), `series_unavailable`, `series_not_allowed`,
        `closed`."""
        ...

    async def read_series(
        self, key: str, *, version: int | None = None, as_of: datetime | None = None
    ) -> Series | None:
        """A series by its key (`<instance id>/<name>`, any instance): the newest version, one
        `version`, or the one valid at `as_of` (UTC); None when there is none. Raises
        `PluginError`: `invalid_parameter` (parameter `name`), `series_unavailable`,
        `series_not_allowed`, `closed`."""
        ...

    def evaluate(
        self,
        device_key: str,
        profile: DeviceProfile,
        raws: Mapping[str, Raw],
        *,
        group: str = "telegram",
    ) -> Mapping[str, PointResult]:
        """Run values a plugin received on its own through the processing chain of the
        `stream` variant of `profile`, for a plugin that pushes values from its own `run()`.

        Publishes nothing: the plugin publishes what it wants, after its own throttling.
        The context remembers the last valid value of each point for the plausibility checks
        and keeps the run for diagnostics under `group`. Raises `PluginError`
        (`unknown_device`, `no_stream_variant`, `processing_failed`, `group_conflict` when
        `group` is the name of a read group of the same device, `closed`)."""
        ...

    def subscribe_states(self, maxsize: int = 100) -> StateFeed: ...

    def snapshot_states(self) -> list[StateView]:
        """The current state of every active entity that has one, sorted by entity id; export
        plugins only (`not_allowed` otherwise)."""
        ...

    def describe_entities(self) -> list[EntityInfo]:
        """The description of every active entity, sorted by entity id; export plugins only
        (`not_allowed` otherwise)."""
        ...

    async def wait_registry_change(self, after: int = 0) -> int:
        """Return a number once it is greater than `after`; pass it as the next `after`. It
        rises with every new, changed, renamed, orphaned or restored entity, changed override
        and changed device, and (since 0.19.0) when the selection of the target changes what
        the plugin sees. Export plugins only (`not_allowed` otherwise)."""
        ...

    def is_exported(self, entity_uid: str) -> bool:
        """Whether the selection of the target lets this entity out right now; False only for
        a deselected one and (since 0.24.0) for a button, which is never exported, True for an
        unknown one (since 0.19.0). Ask before sending something that has waited. Export
        plugins only (`not_allowed` otherwise)."""
        ...

    def history_feed(self, selection: Selection | None = None) -> HistoryFeed | None:
        """For an export plugin with `reads_history` in its manifest: the recorded values its
        target may get, from where it stands. `selection` is its `include` and `exclude`.
        None if the platform records no history."""
        ...

    def watch_sources(self, sources: Mapping[str, Sequence[str]]) -> SourceWatch:
        """Declare which values each own target (entity uid) is computed from, and watch them
        (since 0.18.0). Needs `reads_values: true` in the manifest and targets of own devices
        (`not_allowed` otherwise). When the instance ends, its targets become unavailable."""
        ...

    def entity_uid(self, device_key: str, point: str) -> str:
        """The entity uid a point of an own device has (0.18.0), for `watch_sources`."""
        ...

    def check_entity(self, description: EntityDescription) -> str | None:
        """The code with which the catalog refuses this description, else None (0.18.0)."""
        ...

    def remembered(self) -> Mapping[str, Any]:
        """What this instance kept with `remember`, also before a restart; `{}` if nothing
        (since 0.33.4)."""
        ...

    async def remember(self, data: Mapping[str, Any]) -> None:
        """Keep a small JSON object over a restart, in place of the one before (since 0.33.4).
        For what cannot be read anew, not for values: every change is a write to the SD card.
        It goes when the integration is removed; a probe of the wizard keeps nothing. Raises
        `PluginError`: `invalid_parameter` (over 4096 bytes or no JSON), `closed`."""
        ...

    def connection(self) -> Connection:
        """The connection to the configured resource and address."""
        ...


class Plugin(ABC):
    kind: ClassVar[PluginKind]
    settings_schema: ClassVar[Field] = Field(kind="object")
    form: ClassVar[Form | None] = None
    # How the device wizard sets the plugin up (since 0.15.0). Named `wizard` because `setup` is
    # the coroutine below. None: the plugin is not offered in the wizard.
    wizard: ClassVar[Setup | None] = None

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        """Which values the device list shows by default (since 0.16.0): display entries, that
        is point names of `entities` or `sum:power` (the sum of the power of the entities with
        unit W), at most 5, in the order of the row. Default: none; the platform then shows the
        first power, else the first energy value."""
        return ()

    @abstractmethod
    async def setup(self, context: PluginContext) -> None: ...

    async def run(self) -> None:
        """Default: wait until cancelled."""
        await asyncio.Event().wait()

    async def stop(self) -> None:
        """Default: nothing to release."""

    async def options(self, source: str, values: Mapping[str, Any]) -> Sequence[Option]:
        return ()

    async def check(self, step: str, values: Mapping[str, Any]) -> Sequence[FieldError]:
        return ()

    def describe(self) -> Mapping[str, Any]:
        """What the device revealed about itself, as JSON-capable data. Default: nothing."""
        return {}

    def counters(self) -> Mapping[str, int]:
        """Counters of the running instance for the status API. Default: none."""
        return {}


class ProtocolAdapter(Plugin):
    kind = PluginKind.PROTOCOL

    async def setup(self, context: PluginContext) -> None:
        """Default: nothing to prepare."""

    @abstractmethod
    def client(self, adapter: str, link: Link) -> object:
        """Return the client a device integration uses inside one transaction."""

    def broker(self, adapter: str, settings: BrokerSettings) -> BrokerProtocol:
        """Return the broker state machine for a `mqtt` resource; optional, the default raises
        `NotImplementedError`."""
        raise NotImplementedError

    def reader(self, adapter: str) -> PointReader | None:
        """Return the point reader of an adapter, or `None` if it has none (the default)."""
        return None

    def writer(self, adapter: str) -> PointWriter | None:
        """Return the point writer of an adapter, or `None` if it has none (the default)."""
        return None


class DeviceIntegration(Plugin):
    kind = PluginKind.DEVICE
    # True: the devices are learned from received data and registered in `run()`; the host then
    # neither calls `discover()` nor registers or schedules anything at setup.
    learns_devices: ClassVar[bool] = False

    @abstractmethod
    async def discover(self) -> Discovery: ...

    def postprocess(self, point: str, values: Mapping[str, Value]) -> Value:
        """Derive a point value from raw values; used from P5.1."""
        raise NotImplementedError

    async def write(self, point: str, value: Decimal) -> WriteResult:
        """Write `value` (already checked against the limits and the step of the write point)
        to `point`, read it back and report it (since 0.12.0, optional).

        Run it in one transaction of the connection with `Priority.CONTROL`. Raise
        `WriteRefused` only if the device surely did not take the value; any other exception
        or a timeout means the outcome is unknown. The call may be cancelled at any `await`
        (time limit, shutdown); never round the value. Default: not supported."""
        raise PluginError("write_not_supported")


def writes(plugin: object) -> bool:
    """Whether a plugin (instance or class) overrides `DeviceIntegration.write`."""
    cls = plugin if isinstance(plugin, type) else type(plugin)
    return getattr(cls, "write", None) is not DeviceIntegration.write and hasattr(cls, "write")


class ServiceIntegration(Plugin):
    kind = PluginKind.SERVICE


class ExportIntegration(Plugin):
    kind = PluginKind.EXPORT

    @classmethod
    async def check_target(cls, settings: Mapping[str, Any], connection: Connection) -> str | None:
        """The connection test of a target with the attachment kind "server" (since 0.23.0);
        such a plugin has to replace it, else the wizard does not offer it.

        `settings` are validated and have their defaults, secrets are `Secret`. `connection`
        leads to the typed address and is closed afterwards. None means the target takes what
        the plugin would send, else one of `TARGET_PROBLEMS`. It must not write any value,
        and no text of the server may leave it: not in the result, a log or an exception."""
        raise NotImplementedError
