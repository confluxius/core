"""Per-instance plugin context: the only way a plugin reaches registry, states and bus."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import (
    AsyncIterator,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    MutableMapping,
    Sequence,
)
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from confluxius.core.bus import EventBus, Subscription, SubscriptionClosed
from confluxius.core.catalog import CatalogError
from confluxius.core.clock import Clock
from confluxius.core.events import StateChanged
from confluxius.core.export_selection import ExportSelection
from confluxius.core.history import HistoryExportAccess
from confluxius.core.outputs import is_value
from confluxius.core.processing import evaluate_group
from confluxius.core.processing.levels import LevelWatch
from confluxius.core.registry import (
    EntityRecord,
    Registry,
    RegistryError,
    RegistryWatch,
    device_uid,
    entity_uid,
)
from confluxius.core.scheduler import PROCESSING_FAILED, LastRun
from confluxius.core.series import (
    MAX_POINTS,
    MAX_UNIT,
    NAME_PATTERN,
    SeriesAccess,
    SeriesUnavailable,
)
from confluxius.core.sources import SourceSelector
from confluxius.core.state import State, StateManager
from confluxius.plugin_api import (
    DEFAULT_RESOLUTION,
    Connection,
    DeviceInfo,
    DeviceProfile,
    Discovery,
    EntityInfo,
    Flag,
    PluginError,
    PluginKind,
    PointResult,
    ProfileVariant,
    Quality,
    Raw,
    Series,
    SeriesPoint,
    SeriesResult,
    SiteLocation,
    StateView,
    Value,
)
from confluxius.plugin_api.export import Selection
from confluxius.plugin_api.vocabulary import NONE, EntityDescription
from confluxius.plugins.history_feed import PlatformHistoryFeed
from confluxius.plugins.instance_memory import InstanceMemory
from confluxius.plugins.source_watch import SourceGraph, Watch

_FAILURE_LOG_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class RoleOverrides:
    """Roles set in the configuration per point: for the whole integration and per device key
    (the device wins). "none" removes the role the profile gives."""

    entity: Mapping[str, str] = field(default_factory=dict)
    device: Mapping[str, Mapping[str, str]] = field(default_factory=dict)

    def for_device(self, device_key: str) -> dict[str, str]:
        return {**self.entity, **self.device.get(device_key, {})}


@dataclass(frozen=True, slots=True)
class RoleFinding:
    """A configured role that does not take effect: `role_rejected` (the catalog refuses it,
    `reason` is its code) or `role_point_unknown` (the device has no such point)."""

    instance: str
    device_key: str
    point: str
    code: str
    reason: str


class _Feed:
    """Async iterator of StateView over a StateChanged subscription."""

    def __init__(
        self,
        subscription: Subscription[StateChanged],
        registry: Registry,
        only_devices: set[str] | None = None,
        owner: Callable[[str], str | None] = lambda _uid: None,
        allows: Callable[[EntityRecord], bool] = lambda _record: True,
        states: StateManager | None = None,
    ) -> None:
        self._allows = allows  # asked for every value as it is delivered
        self._states = states
        self._injected: dict[str, None] = {}  # entity uids to give anew, oldest first
        self._subscription = subscription
        self._registry = registry
        self._only_devices = only_devices  # live set of device uids; None lets everything pass
        self._owner = owner

    @property
    def dropped(self) -> int:
        return self._subscription.dropped

    def close(self) -> None:
        self._subscription.close()

    def __aiter__(self) -> AsyncIterator[StateView]:
        return self._iterate()

    def inject(self, entity_uids: Iterable[str]) -> None:
        """Give the current state of these entities too, after every event that already waits."""
        self._injected.update(dict.fromkeys(entity_uids))
        self._subscription.poke()

    async def _iterate(self) -> AsyncIterator[StateView]:
        while True:
            injected = False
            if self._subscription.pending:
                state = (await self._subscription.get()).state
            elif self._injected:
                state = self._take_injected()
                injected = True
                if state is None:
                    continue
            else:
                try:
                    await self._subscription.wait()
                except SubscriptionClosed:
                    return
                continue
            view = self._view(state, injected)
            if view is not None:
                yield view

    def _take_injected(self) -> State | None:
        """The current state of the first injected entity, which leaves the injected ones."""
        uid = next(iter(self._injected))
        del self._injected[uid]
        # read only now, so that it is never older than an event delivered before
        return None if self._states is None else self._states.get(uid)

    def _view(self, state: State, injected: bool) -> StateView | None:
        """What the plugin sees of the state; None for an entity it is not to see (an
        injected one also not while it is inactive)."""
        try:
            record = self._registry.entity(state.entity_uid)
        except RegistryError:
            return None
        if self._only_devices is not None and record.device_uid not in self._only_devices:
            return None
        if not self._allows(record) or (injected and not record.active):
            return None
        return state_view(self._registry, record, state, self._owner)


def state_view(
    registry: Registry, record: EntityRecord, state: State, owner: Callable[[str], str | None]
) -> StateView:
    """What an export plugin sees of one state, with unit, owning instance and device key."""
    try:
        device_key = registry.device(record.device_uid).device_key
    except RegistryError:
        device_key = ""
    return StateView(
        entity_uid=state.entity_uid,
        entity_id=record.entity_id,
        value=state.value,
        measured_at=state.measured_at,
        quality=state.quality,
        unit=record.description.unit,
        integration=owner(record.device_uid) or "",
        device_key=device_key,
    )


class _DeviceMemory(MutableMapping[str, Value]):
    """The last valid values of one device: a point-keyed view on the context's memory."""

    def __init__(self, store: dict[tuple[str, str], Value], device_key: str) -> None:
        self._store = store
        self._device = device_key

    def __getitem__(self, point: str) -> Value:
        return self._store[(self._device, point)]

    def __setitem__(self, point: str, value: Value) -> None:
        self._store[(self._device, point)] = value

    def __delitem__(self, point: str) -> None:
        del self._store[(self._device, point)]

    def __iter__(self) -> Iterator[str]:
        return (point for device, point in self._store if device == self._device)

    def __len__(self) -> int:
        return sum(1 for _ in self)


class HostContext:
    """Implements PluginContext for one plugin instance."""

    @property
    def location(self) -> SiteLocation | None:
        """The site location. Reading it is noted: an instance that did is started again when
        the location changes."""
        if self._on_location_read is not None:
            self._on_location_read()
        return self._location() if callable(self._location) else self._location

    def __init__(
        self,
        *,
        instance_id: str,
        plugin_id: str,
        settings: Mapping[str, Any],
        profiles: Sequence[DeviceProfile],
        kind: PluginKind,
        clock: Clock,
        bus: EventBus,
        registry: Registry,
        states: StateManager,
        sources: SourceSelector,
        connection: Connection | None = None,
        profile: DeviceProfile | None = None,
        variant: ProfileVariant | None = None,
        record_push: Callable[[str, str, LastRun], None] | None = None,
        learns_devices: bool = False,
        schedule: Callable[[Discovery, DeviceProfile, ProfileVariant], None] | None = None,
        owner: Callable[[str], str | None] | None = None,
        registry_watch: RegistryWatch | None = None,
        entity_name: Callable[[EntityRecord], str] | None = None,
        roles: RoleOverrides | None = None,
        series: SeriesAccess | None = None,
        title: str = "",
        location: SiteLocation | Callable[[], SiteLocation | None] | None = None,
        on_location_read: Callable[[], None] | None = None,
        source_graph: SourceGraph | None = None,
        reads_values: bool = False,
        export_selection: ExportSelection | None = None,
        reads_history: bool = False,
        history_exports: HistoryExportAccess | None = None,
        memory: InstanceMemory | None = None,
    ) -> None:
        self._memory = memory
        self._reads_history = reads_history
        self._history_exports = history_exports
        # what the target of an export instance gets; None: everything
        self.export_selection = export_selection
        self._selection_changes = 0  # how often the selection changed what the plugin sees
        self._selection_changed = asyncio.Event()  # replaced after every such change
        self._source_graph = source_graph
        self._reads_values = reads_values
        self._watches: list[Watch] = []
        self._title = title
        self._location = location
        self._on_location_read = on_location_read
        self._series = series
        self.instance_id = instance_id
        self.plugin_id = plugin_id
        self.settings = settings
        self.profiles = profiles
        self.profile = profile
        self.variant = variant
        self.kind = kind
        self.log = logging.getLogger(f"confluxius.plugin.{instance_id}")
        self.rejected_publishes = 0
        self._failed_evaluations = 0  # since the last log line
        self._failed_logged_at: float | None = None
        self._clock = clock
        self._bus = bus
        self._registry = registry
        self._states = states
        self._sources = sources
        self._connection = connection
        self._record_push = record_push
        self._learns_devices = learns_devices
        self._schedule = schedule
        self._last_valid: dict[tuple[str, str], Value] = {}  # (device_key, point)
        self._levels: dict[str, LevelWatch] = {}  # per device key
        self._device_keys: set[str] = set()
        self._device_uids: set[str] = set()  # devices this instance registered
        self._profile_device: str | None = None  # device of the last `use_profile`
        # what the last `use_profile` handed over, for a report on the device
        self.learned_profile: tuple[DeviceProfile, ProfileVariant] | None = None
        self._feeds: list[_Feed] = []
        self._closed = False
        # the instance that registered a device; alone, only this instance is known
        self._owner = owner or (lambda uid: instance_id if uid in self._device_uids else None)
        self._registry_watch = registry_watch
        self._entity_name = entity_name or (lambda record: record.display_name)
        self._roles = roles or RoleOverrides()
        self.role_findings: list[RoleFinding] = []

    @property
    def device_uids(self) -> frozenset[str]:
        """The devices this instance registered."""
        return frozenset(self._device_uids)

    def utc_now(self) -> datetime:
        return self._clock.utc_now()

    def monotonic(self) -> float:
        return self._clock.monotonic()

    async def sleep(self, seconds: float) -> None:
        await self._clock.sleep(seconds)

    def register_device(self, discovery: Discovery) -> str:
        if self._closed:
            raise PluginError("closed")
        uid = device_uid(self.plugin_id, discovery.device_key)
        details = {
            "name": self._title or discovery.name,
            "manufacturer": discovery.manufacturer,
            "model": discovery.model,
            "firmware": discovery.firmware,
            "instance": self.instance_id,
        }
        try:
            try:
                self._registry.device(uid)
            except RegistryError:
                self._registry.add_device(self.plugin_id, discovery.device_key, **details)
            else:
                self._registry.update_device(uid, **details)
            entities = self._with_roles(discovery.device_key, discovery.entities)
            result = self._registry.sync_entities(uid, entities)
        except (CatalogError, RegistryError) as error:
            raise PluginError("discovery_invalid", reason=error.code) from error
        for description in entities:
            if not is_value(description):  # it may have been a value until now
                self._states.discard(
                    entity_uid(self.plugin_id, discovery.device_key, description.point)
                )
        for orphaned in result.orphaned:  # points the device no longer has: no value to trust
            self._states.mark_unavailable(orphaned)
        self._apply_intervals(discovery)
        self._device_keys.add(discovery.device_key)
        self._device_uids.add(uid)
        self._sources.reload(self._registry.entities(), self._states.all())
        return uid

    def _with_roles(
        self, device_key: str, entities: Sequence[EntityDescription]
    ) -> list[EntityDescription]:
        """The descriptions with the configured roles. A role the catalog refuses for an
        entity leaves it without role and becomes a finding; the device still registers.
        A button never has a role."""
        wanted = self._roles.for_device(device_key)
        result = []
        for description in entities:
            role = wanted.get(description.point)
            if not is_value(description):
                if role not in (None, NONE):
                    self._find(device_key, description.point, "role_rejected", "not_a_value")
                result.append(replace(description, role=NONE))
                continue
            if role is None or role == description.role:
                result.append(description)
                continue
            changed = replace(description, role=role)
            try:
                self._registry.catalog.check(changed)
            except CatalogError as error:
                self._find(device_key, description.point, "role_rejected", error.code)
                changed = replace(description, role=NONE)
            result.append(changed)
        points = {description.point for description in entities}
        for point in sorted(set(wanted) - points):
            self._find(device_key, point, "role_point_unknown", "")
        return result

    def unseen_role_devices(self) -> list[RoleFinding]:
        """Device keys with configured roles that this instance has not registered."""
        return [
            RoleFinding(self.instance_id, key, "", "role_device_unknown", "")
            for key in sorted(set(self._roles.device) - self._device_keys)
        ]

    def _find(self, device_key: str, point: str, code: str, reason: str) -> None:
        finding = RoleFinding(self.instance_id, device_key, point, code, reason)
        if finding not in self.role_findings:
            self.role_findings.append(finding)
            self.log.warning("role of %s not used: %s %s", point, code, reason)

    def use_profile(self, discovery: Discovery, profile: DeviceProfile, variant: str) -> str:
        if self._closed:
            raise PluginError("closed")
        if not self._learns_devices:
            raise PluginError("not_learning")
        chosen = profile.variants.get(variant)
        if chosen is None:
            raise PluginError("unknown_variant")
        uid = self.register_device(discovery)
        self.learned_profile = (profile, chosen)
        previous, self._profile_device = self._profile_device, uid
        if previous is not None and previous != uid:
            self._retire_device(previous)
        if self._schedule is not None:
            self._schedule(discovery, profile, chosen)
        return uid

    def _retire_device(self, uid: str) -> None:
        """The instance now stands for another device: the old one is orphaned (the registry's
        way of retiring points) and its states become unavailable."""
        for entity in self._registry.entities(uid):
            if not entity.orphaned:
                self._states.set_interval(entity.uid, None)
        result = self._registry.sync_entities(uid, ())
        for entity_uid_ in result.orphaned:
            self._states.mark_unavailable(entity_uid_)

    def _apply_intervals(self, discovery: Discovery) -> None:
        points = {entity.point for entity in discovery.entities if is_value(entity)}
        intervals: dict[str, float | None] = dict.fromkeys(points, discovery.push_interval_seconds)
        for group in discovery.read_groups:
            if group.interval_seconds is not None:
                for point in group.points:
                    if point in points:
                        intervals[point] = group.interval_seconds
        for point, seconds in intervals.items():
            self._states.set_interval(
                entity_uid(self.plugin_id, discovery.device_key, point), seconds
            )
        for record in self._registry.entities(device_uid(self.plugin_id, discovery.device_key)):
            if record.description.point not in points:  # orphaned or a button: no stale timer
                self._states.set_interval(record.uid, None)

    @property
    def device_keys(self) -> frozenset[str]:
        """The keys of the devices registered so far."""
        return frozenset(self._device_keys)

    def publish(
        self,
        device_key: str,
        point: str,
        value: Value,
        *,
        measured_at: datetime | None = None,
        quality: Quality = Quality.VALID,
        flags: frozenset[Flag] = frozenset(),
    ) -> bool:
        if value is not None and not isinstance(value, (Decimal, bool, str)):
            raise TypeError(f"unsupported state value type: {type(value).__name__}")
        uid = entity_uid(self.plugin_id, device_key, point)
        record = None
        if self._closed:
            self.rejected_publishes += 1
            return False
        if device_key in self._device_keys:
            try:
                record = self._registry.entity(uid)
            except RegistryError:
                record = None
        if record is None or not record.active or not is_value(record.description):
            self.rejected_publishes += 1
            self.log.debug("publish rejected for an unknown, foreign, inactive or button point")
            return False
        self._states.update(uid, value, measured_at=measured_at, quality=quality, flags=flags)
        return True

    def watch_sources(self, sources: Mapping[str, Sequence[str]]) -> Watch:
        if self._closed:
            raise PluginError("closed")
        if not self._reads_values or any(not self._own_entity(uid) for uid in sources):
            raise PluginError("not_allowed", reason="watch_sources")
        if self._source_graph is None:
            self._source_graph = SourceGraph(self._registry)
        watch = Watch(
            sources,
            name=f"sources.{self.instance_id}",
            graph=self._source_graph,
            bus=self._bus,
            registry=self._registry,
            states=self._states,
        )
        self._watches.append(watch)
        return watch

    def remembered(self) -> Mapping[str, Any]:
        return {} if self._memory is None else self._memory.get(self.instance_id)

    async def remember(self, data: Mapping[str, Any]) -> None:
        if self._closed:
            raise PluginError("closed")
        if self._memory is None:
            return
        try:
            await self._memory.put(self.instance_id, data)
        except ValueError:
            raise PluginError("invalid_parameter", name="data") from None

    def _own_entity(self, uid: str) -> bool:
        try:
            return self._registry.entity(uid).device_uid in self._device_uids
        except RegistryError:
            return False

    def entity_uid(self, device_key: str, point: str) -> str:
        return entity_uid(self.plugin_id, device_key, point)

    def check_entity(self, description: EntityDescription) -> str | None:
        try:
            self._registry.catalog.check(description)
        except CatalogError as error:
            return error.code
        return None

    def _series_guard(self) -> SeriesAccess:
        if self._closed:
            raise PluginError("closed")
        if self.kind is PluginKind.PROTOCOL:
            raise PluginError("series_not_allowed")
        if self._series is None:
            raise PluginError("series_unavailable")
        return self._series

    async def publish_series(
        self,
        name: str,
        points: Sequence[SeriesPoint],
        *,
        resolution: timedelta = DEFAULT_RESOLUTION,
        unit: str = "",
    ) -> SeriesResult:
        series = self._series_guard()
        if not isinstance(name, str) or NAME_PATTERN.fullmatch(name) is None:
            raise PluginError("invalid_series", field="name")
        if not isinstance(unit, str) or len(unit) > MAX_UNIT or not unit.isprintable():
            raise PluginError("invalid_series", field="unit")
        if (
            not isinstance(resolution, timedelta)
            or resolution <= timedelta(0)
            or resolution % timedelta(seconds=1) != timedelta(0)
            or timedelta(days=1) % resolution != timedelta(0)
        ):
            raise PluginError("invalid_series", field="resolution")
        try:
            points = tuple(points)
        except TypeError:
            raise PluginError("invalid_series", field="points") from None
        if not 1 <= len(points) <= MAX_POINTS:
            raise PluginError("invalid_series", field="points")
        key = f"{self.instance_id}/{name}"
        try:
            # the type checks resolution, UTC, alignment, order and values
            Series(
                key=key,
                version=1,
                created_at=self._clock.utc_now(),
                resolution=resolution,
                points=points,
            )
        except (ValueError, TypeError, AttributeError):
            raise PluginError("invalid_series", field="points") from None
        try:
            return await series.publish(key, points, resolution=resolution, unit=unit)
        except SeriesUnavailable:
            raise PluginError("series_unavailable") from None

    async def read_series(
        self, key: str, *, version: int | None = None, as_of: datetime | None = None
    ) -> Series | None:
        series = self._series_guard()
        if version is not None and as_of is not None:
            raise PluginError("invalid_parameter", name="as_of")
        if version is not None and (
            not isinstance(version, int) or isinstance(version, bool) or version < 1
        ):
            raise PluginError("invalid_parameter", name="version")
        if as_of is not None and (
            not isinstance(as_of, datetime) or as_of.utcoffset() != timedelta(0)
        ):
            raise PluginError("invalid_parameter", name="as_of")
        try:
            return await series.read(key, version=version, as_of=as_of)
        except SeriesUnavailable:
            raise PluginError("series_unavailable") from None

    def evaluate(
        self,
        device_key: str,
        profile: DeviceProfile,
        raws: Mapping[str, Raw],
        *,
        group: str = "telegram",
    ) -> Mapping[str, PointResult]:
        if self._closed:
            raise PluginError("closed")
        if device_key not in self._device_keys:
            raise PluginError("unknown_device")
        variant = profile.variants.get("stream")
        if variant is None:
            raise PluginError("no_stream_variant")
        memory = _DeviceMemory(self._last_valid, device_key)
        levels = self._levels.setdefault(device_key, LevelWatch())
        started_at = self._clock.utc_now()
        started = self._clock.monotonic()
        try:
            outcomes = evaluate_group(profile, variant, raws, last_valid=memory)
        # only the type is kept, never the text
        except Exception as failure:  # noqa: BLE001
            self._log_evaluation_failure(failure)
            try:
                self._record(device_key, group, started_at, started, {}, PROCESSING_FAILED, failure)
            except ValueError:
                pass  # the conflict is reported by the failure itself
            raise PluginError(PROCESSING_FAILED) from None
        points = {name: (raws.get(name), outcome) for name, outcome in outcomes.items()}
        try:
            self._record(device_key, group, started_at, started, points, None, None)
        except ValueError:
            raise PluginError("group_conflict") from None
        for name, outcome in outcomes.items():
            spec = profile.points[name].stages.get("plausible")
            if levels.learn(memory, name, outcome, spec, started):
                self.log.warning("new level of %s", name)
        return {
            name: PointResult(outcome.value, outcome.quality, outcome.reason)
            for name, outcome in outcomes.items()
        }

    def _log_evaluation_failure(self, failure: BaseException) -> None:
        """A device that sends every second would flood the log: once per minute, with the count
        (the type name only, never the text)."""
        self._failed_evaluations += 1
        now = self._clock.monotonic()
        if (
            self._failed_logged_at is not None
            and now - self._failed_logged_at < _FAILURE_LOG_SECONDS
        ):
            return
        self._failed_logged_at = now
        self.log.warning(
            "evaluate failed: %s count=%d", type(failure).__name__, self._failed_evaluations
        )
        self._failed_evaluations = 0

    def _record(
        self,
        device_key: str,
        group: str,
        started_at: datetime,
        started: float,
        points: Mapping[str, Any],
        error: str | None,
        failure: BaseException | None,
    ) -> None:
        if self._record_push is None:
            return
        run = LastRun(
            group=group,
            started_at=started_at,
            duration_seconds=self._clock.monotonic() - started,
            error=error,
            points=points,
            error_type=None if failure is None else type(failure).__name__,
        )
        self._record_push(self.instance_id, device_uid(self.plugin_id, device_key), run)

    def _exported(self, record: EntityRecord) -> bool:
        """Whether an export plugin may learn about this entity: never about a button, also
        not through what still waited when a value became one."""
        if self.kind != PluginKind.EXPORT:
            return True
        selection = self.export_selection
        return is_value(record.description) and (
            selection is None or selection.allows(record.device_uid, record.description.point)
        )

    def _seen(self) -> set[str]:
        return {
            record.uid
            for record in self._registry.entities()
            if record.active and self._exported(record)
        }

    def set_export_selection(self, selection: ExportSelection | None) -> None:
        """Replace the selection of the target while the instance runs: what is chosen now
        reaches the running subscriptions at once, and `wait_registry_change` returns."""
        if self.kind != PluginKind.EXPORT:
            return
        before = self._seen()
        self.export_selection = selection
        after = self._seen()
        if before == after:
            return
        for feed in self._feeds:
            feed.inject(sorted(after - before))
        self._selection_changes += 1
        changed, self._selection_changed = self._selection_changed, asyncio.Event()
        changed.set()

    def is_exported(self, entity_uid: str) -> bool:
        if self.kind != PluginKind.EXPORT:
            raise PluginError("not_allowed", reason="is_exported")
        try:
            record = self._registry.entity(entity_uid)
        except RegistryError:
            return True  # unknown, so nobody deselected it
        return self._exported(record)

    def history_feed(self, selection: Selection | None = None) -> PlatformHistoryFeed | None:
        if self.kind != PluginKind.EXPORT or not self._reads_history:
            raise PluginError("not_allowed", reason="history_feed")
        if self._closed:
            raise PluginError("closed")
        if self._history_exports is None:
            return None
        return PlatformHistoryFeed(
            self._history_exports,
            self.instance_id,
            selection,
            self._describe_one,
            self.sleep,
            self.monotonic,
        )

    def _describe_one(self, entity_uid: str) -> EntityInfo | None:
        try:
            record = self._registry.entity(entity_uid)
        except RegistryError:
            return None
        return self._entity_info(record, {})

    def _entity_info(
        self, record: EntityRecord, devices: dict[str, DeviceInfo]
    ) -> EntityInfo | None:
        """What an export plugin learns about one entity; None if its device is unknown.
        `devices` keeps the device descriptions of one call."""
        try:
            device_record = self._registry.device(record.device_uid)
        except RegistryError:
            return None
        device = devices.get(device_record.uid)
        if device is None:
            device = devices[device_record.uid] = DeviceInfo(
                uid=device_record.uid,
                name=device_record.name,
                manufacturer=device_record.manufacturer,
                model=device_record.model,
                firmware=device_record.firmware,
            )
        description = record.description
        return EntityInfo(
            entity_uid=record.uid,
            entity_id=record.entity_id,
            name=self._entity_name(record),
            entity_type=str(description.entity_type),
            measurement_class=description.measurement_class,
            unit=description.unit,
            value_behavior=description.value_behavior,
            device=device,
            integration=self._owner(record.device_uid) or "",
            device_key=device_record.device_key,
        )

    def subscribe_states(self, maxsize: int = 100) -> _Feed:
        if self.kind is not PluginKind.EXPORT and not self._learns_devices:
            raise PluginError("not_allowed", reason="subscribe_states")
        subscription = self._bus.subscribe(
            StateChanged, name=f"plugin.{self.instance_id}", maxsize=maxsize
        )
        only = None if self.kind is PluginKind.EXPORT else self._device_uids
        feed = _Feed(
            subscription,
            self._registry,
            only,
            lambda uid: self._owner(uid),
            self._exported,
            self._states,
        )
        self._feeds.append(feed)
        return feed

    def snapshot_states(self) -> list[StateView]:
        if self.kind != PluginKind.EXPORT:
            raise PluginError("not_allowed", reason="snapshot_states")
        views = []
        for state in self._states.all():
            try:
                record = self._registry.entity(state.entity_uid)
            except RegistryError:
                continue
            if record.active and self._exported(record):
                views.append(state_view(self._registry, record, state, self._owner))
        return sorted(views, key=lambda view: view.entity_id)

    def describe_entities(self) -> list[EntityInfo]:
        if self.kind != PluginKind.EXPORT:
            raise PluginError("not_allowed", reason="describe_entities")
        infos = []
        devices: dict[str, DeviceInfo] = {}
        for record in self._registry.entities():
            if not record.active or not self._exported(record):
                continue
            info = self._entity_info(record, devices)
            if info is not None:
                infos.append(info)
        return sorted(infos, key=lambda info: info.entity_id)

    async def wait_registry_change(self, after: int = 0) -> int:
        if self.kind != PluginKind.EXPORT:
            raise PluginError("not_allowed", reason="wait_registry_change")
        if self._registry_watch is None:
            self._registry_watch = RegistryWatch(self._registry)
        # the number counts changes of the registry and of the selection; the shared watch
        # knows only the first, so it waits for `after` less the second
        while True:
            number = self._registry.revision + self._selection_changes
            if number > after:
                return number
            waiting = (
                asyncio.ensure_future(self._registry_watch.wait(after - self._selection_changes)),
                asyncio.ensure_future(self._selection_changed.wait()),
            )
            try:
                await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in waiting:
                    task.cancel()
                await asyncio.gather(*waiting, return_exceptions=True)

    def connection(self) -> Connection:
        if self._closed:
            raise PluginError("closed")
        if self._connection is None:
            raise PluginError("no_connection")
        return self._connection

    def stop_recording(self) -> None:
        """Release has begun: runs evaluated from now on are no longer kept for diagnostics."""
        self._record_push = None
        self._schedule = None

    def close(self) -> None:
        self._closed = True
        self.stop_recording()
        for watch in self._watches:
            watch.close()
        self._watches.clear()
        for feed in self._feeds:
            feed.close()
        self._feeds.clear()
