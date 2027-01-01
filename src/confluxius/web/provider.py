"""What the web layer may ask of the running platform, and the plain data it gets back."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

from confluxius.core.balance import Assignment, BalancePeriod, NowBalance, Source
from confluxius.core.bus import EventBus
from confluxius.core.closings import StoredClosing
from confluxius.core.display import EffectiveDisplay
from confluxius.core.energy import EnergyView
from confluxius.core.history import HistoryRead
from confluxius.core.loadcheck import LoadFinding
from confluxius.core.registry import DeviceRecord, EntityRecord
from confluxius.core.scheduler import JobStats, LastRun
from confluxius.core.state import State
from confluxius.core.statistics import PeriodStat


@dataclass(frozen=True, slots=True, kw_only=True)
class RoleProblem:
    """A configured role that did not take effect (see plugins.context.RoleFinding)."""

    instance: str
    device_key: str
    point: str
    code: str  # role_rejected, role_point_unknown
    reason: str


@dataclass(frozen=True, slots=True, kw_only=True)
class BalanceAssignment:
    """Which entities feed the balance, with the owning integration per device and the source
    of the role per entity ("profile" or "config")."""

    assignment: Assignment
    role_problems: tuple[RoleProblem, ...]
    owners: Mapping[str, str | None]  # device uid -> integration id
    role_sources: Mapping[str, str]  # entity uid -> profile/config
    # sources whose device no integration registered in this run
    absent_sources: tuple[Source, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Problem:
    code: str
    params: Mapping[str, object]
    message_key: str  # e.g. "core.plugin.error.setup_timeout"
    path: tuple[str | int, ...] = ()
    file: str | None = None
    line: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginInfo:
    id: str
    version: str
    kind: str
    name_key: str | None  # "plugin.<id>.<manifest.name_key>"; None without a manifest
    accepted: bool
    problems: tuple[Problem, ...]
    warnings: tuple[Problem, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class IntegrationInfo:
    id: str
    plugin: str
    state: str  # InstanceState value
    attempts: int
    next_retry_in: float | None
    problem: Problem | None
    issues: tuple[Problem, ...]  # settings issues, path relative to the instance settings
    counters: Mapping[str, int] = field(default_factory=dict)  # of the running plugin
    # computed values: (value key, why it has no or never will have a result)
    value_problems: tuple[tuple[str, str], ...] = ()
    # the check of an unverified profile at this device (plugins.profile_check.check_state)
    profile_check_state: str = "not_required"
    # the confirmation stored with the instance (profile, variant, hash, model, firmware, ...)
    profile_check: Mapping[str, object] | None = None
    # the profile the instance reads with (InstanceFacts.profile_in_use), confirmed or not
    profile_in_use: Mapping[str, str] | None = None
    # the profile file of the device below the configuration directory (empty: it has none),
    # and whether the plugin's profile has changed since the file was made
    profile_file: str = ""
    profile_newer: bool = False
    # what a feedback report on this instance is about: "profile", "message" or nothing
    feedback: str | None = None
    # how the device is attached: "serial", "network", "bluetooth" or "unknown" (see status.attachment_of)
    attachment: str = "unknown"
    # protocol, line settings or port, and bus address (core.endpoints.link_facts)
    link: Mapping[str, Any] | None = None
    title: str = ""  # the name the person gave the device
    # a device or service: the device list names it also before its device has ever answered
    expects_device: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Health:
    status: str  # "ok" | "degraded" | "diagnose" | "starting"
    mode: str | None
    version: str  # confluxius.__version__
    plugin_api_version: str  # confluxius.plugin_api.API_VERSION
    started_at: datetime
    uptime_seconds: float
    groups: Mapping[str, str]  # group name -> GroupState value
    loop: Mapping[str, float | int | str | None]  # LoopLagMonitor.snapshot()
    database: Mapping[str, int] | None  # {"bytes": .., "failed_writes": ..} or None
    config_problems: tuple[Problem, ...]
    time_state: str | None = None  # TimeWatch.state; None without a watch
    last_jump: tuple[datetime, float] | None = None  # when and by how many seconds
    load: Mapping[str, ResourceLoad] = field(default_factory=dict)  # by resource
    config_version: ConfigVersionStatus | None = None  # None without a version store
    history: Mapping[str, int] | None = None  # counters of the raw history; None without it
    statistics: Mapping[str, int] | None = None  # counters of the statistics; None without
    backup: Mapping[str, object] | None = None  # the scheduled backup; None when it is off
    commands: Mapping[str, object] | None = None  # the command core; None when it is off
    auth: Mapping[str, object] | None = None  # the access control; None without it
    series: Mapping[str, object] | None = None  # the series store; None when it is off


@dataclass(frozen=True, slots=True)
class ConfigVersionStatus:
    """The configuration versions as kept in memory; reading it touches no database."""

    active_revision: int | None
    activated_at: str | None
    loaded_revision: int | None  # the revision the running platform started with
    drafts: int
    restart_required: bool


@dataclass(frozen=True, slots=True)
class ResourceLoad:
    utilization: float
    findings: tuple[LoadFinding, ...]


@dataclass(frozen=True, slots=True)
class GroupDiagnostics:
    """The last run of one read group and the group's counters."""

    run: LastRun
    stats: JobStats


class StatusProvider(Protocol):
    @property
    def bus(self) -> EventBus: ...

    def health(self) -> Health: ...

    def devices(self) -> list[DeviceRecord]: ...

    def device_order(self) -> list[str]:
        """The plugin names in the order the user gave the device list; empty without one."""
        ...

    def device(self, uid: str) -> DeviceRecord | None: ...

    def device_instance(self, uid: str) -> str | None:
        """The setup of a device, also while the device is silent."""
        ...

    def remove_device(self, uid: str) -> None:
        """Take a device that belongs to no setup off the list; its data stays."""
        ...

    def device_display(self, uid: str) -> EffectiveDisplay | None:
        """The values the device list shows for a device; None if no instance owns it."""
        ...

    def entities(self, device_uid: str | None = None) -> list[EntityRecord]: ...

    def entity(self, entity_id: str) -> EntityRecord | None: ...

    def entity_by_uid(self, uid: str) -> EntityRecord | None: ...

    def set_entity_name(self, entity_id: str, name: str | None) -> EntityRecord | None:
        """Give a value the user's name, or None for the name of its profile; the changed
        record, or None if there is no such value."""
        ...

    def states(self) -> list[State]: ...

    def state(self, entity_uid: str) -> State | None: ...

    def plugins(self) -> list[PluginInfo]: ...

    def integrations(self) -> list[IntegrationInfo]: ...

    def logs(self, after: int = 0) -> list[dict[str, str | int]]: ...

    def statistics_available(self) -> bool:
        """False if there are no statistics (diagnose mode, switched off)."""
        ...

    async def statistics(
        self, entity_uid: str, start: datetime, end: datetime, period: str
    ) -> list[PeriodStat] | None:
        """The periods (hour, day, month, year) of an entity in [start, end)."""
        ...

    def history_available(self) -> bool:
        """False if there is no raw history (diagnose mode, switched off)."""
        ...

    async def balance(
        self, start: datetime, end: datetime, period: str
    ) -> list[BalancePeriod] | None:
        """The energy balance per period in [start, end); None without statistics.
        Raises TooManyRows for a window of too many hours."""
        ...

    async def energy_view(self, span: str, day: date) -> EnergyView | None:
        """The day, month or year that holds `day`, as the energy page shows it; None
        without statistics."""
        ...

    def local_today(self) -> date:
        """The day at the place of the plant."""
        ...

    def balance_now(self) -> NowBalance:
        """The momentary balance from the current states."""
        ...

    def balance_assignment(self) -> BalanceAssignment:
        """The entities of the balance, findings and missing roles."""
        ...

    def closings_available(self) -> bool:
        """False without closings.db (switched off, not opened, diagnose mode)."""
        ...

    def closings_today(self) -> str:
        """The current local day as YYYY-MM-DD."""
        ...

    async def closings_range(
        self, first_day: str, last_day: str, *, all_versions: bool
    ) -> list[StoredClosing]:
        """The closings of the days first_day..last_day, by day and version."""
        ...

    async def closing_versions(self, day: str) -> list[StoredClosing]:
        """All versions of one day, oldest first; empty for an unknown day."""
        ...

    async def history(
        self, entity_uid: str, start: datetime, end: datetime, max_points: int
    ) -> HistoryRead | None:
        """The raw values of an entity in [start, end); None if there is no history."""
        ...

    def role_source(self, record: EntityRecord) -> str:
        """ "config" if the configuration set the role of the entity, else "profile"."""
        ...

    def raw_keep_days(self, entity_uid: str) -> int | None:
        """How many days the raw values of an entity are kept; None if there is no history."""
        ...

    def diagnostics(self, device_uid: str) -> list[GroupDiagnostics] | None:
        """The last run per read group of a device; None if the device is unknown."""
        ...

    def raw_values(self, device_uid: str) -> dict[str, object] | None:
        """The raw values for a feedback report (`kind`: profile, message or none), already
        without what must not leave the home; None if the device is unknown."""
        ...
