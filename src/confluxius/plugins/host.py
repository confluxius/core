"""Plugin instance lifecycle: setup under a deadline, retries with a growing delay,
visible failure and a bounded stop.

Every wait on plugin code is bounded: setup and discover by `setup_timeout`, `stop()` by
`stop_timeout`, the platform stop by its deadline. Plugin exceptions are reported by type
only; their text may carry setting values or secrets."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, TypeVar

from confluxius.core.bus import EventBus
from confluxius.core.clock import CANCEL_GRACE, Clock, abandon, wait_tasks, within
from confluxius.core.diagnostics import frames_text
from confluxius.core.display import EffectiveDisplay, effective_display
from confluxius.core.events import PluginStateChanged
from confluxius.core.export_selection import ExportSelection
from confluxius.core.history import HistoryExportAccess
from confluxius.core.outputs import is_value, resolve_outputs
from confluxius.core.readplan import DeviceSchedules, PlannedGroup, plan_groups
from confluxius.core.registry import (
    EntityRecord,
    Registry,
    RegistryError,
    RegistryWatch,
    device_uid,
)
from confluxius.core.schedule import ScheduleSet
from confluxius.core.scheduler import LastRun, NightMode, ReadJob, Scheduler, run_once
from confluxius.core.series import SeriesAccess
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.core.supervisor import GroupState, SupervisedGroup
from confluxius.plugin_api import (
    Connection,
    DeviceIntegration,
    DeviceProfile,
    Discovery,
    Plugin,
    PluginError,
    Priority,
    ProfileVariant,
    ReadGroup,
    SiteLocation,
    WritePoint,
    firmware_numbers,
    writes,
)
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.schema import Issue, validate
from confluxius.plugins.context import HostContext, RoleFinding, RoleOverrides
from confluxius.plugins.discovery import BUILTIN_ROOT, Candidate
from confluxius.plugins.identity import (
    UNKNOWN,
    Identity,
    IdentityReport,
    firmware_excluded,
    identification_points,
    identity_from_run,
    merge,
    report_for,
    restrict_discovery,
)
from confluxius.plugins.problems import CONFIGURATION_CODES, PluginProblem
from confluxius.plugins.profile_check import (
    STATE_MODIFIED,
    STATE_NOT_REQUIRED,
    ProfileCheckRecord,
    check_state,
    profile_content_hash,
    record_entry,
)
from confluxius.plugins.profile_writer import ProfileWriter, Writer
from confluxius.plugins.source_watch import SourceGraph

log = logging.getLogger(__name__)

T = TypeVar("T")

IDENTIFY_GROUP = "identify"
IDENTIFY_FIRST_RETRY = 30.0  # seconds until the first new try if the start could not read it
IDENTIFY_RETRY = 600.0  # between tries while the identification is unread
IDENTIFY_REREAD = 86_400.0  # between reads once it is known
IDENTIFY_SKIP_RETRY = 60.0  # between looks while a due read is held back by the night
IDENTIFY_READ_BUDGET = 5.0  # at most this long (and a third of the setup budget)


class InstanceState(StrEnum):
    REJECTED = "rejected"
    CONFIG_INVALID = "config_invalid"
    STARTING = "starting"
    RUNNING = "running"
    RETRYING = "retrying"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass(frozen=True, slots=True, kw_only=True)
class InstanceConfig:
    id: str
    plugin: str
    enabled: bool
    settings: Mapping[str, Any]
    path: tuple[str | int, ...]  # ("integrations", index) for issue locations
    connection: Connection | None = None  # what context.connection() hands to the plugin
    profile: str = ""  # key of a device profile of the plugin
    variant: str = ""  # variant of that profile; empty: the only one
    # what a person confirmed about an unverified profile at this device (never a write right)
    profile_check: ProfileCheckRecord | None = None
    # findings about the entry itself (profile, variant), paths from the configuration root
    entry_issues: tuple[Issue, ...] = ()
    # the profile of the file of this device; it stands in for the plugin's profile of its key
    device_profile: DeviceProfile | None = None
    profile_modified: bool = False  # the file was changed: no confirmation, never a write
    profile_newer: bool = False  # the plugin's profile has changed since the file was made
    profile_file: str = ""  # below the configuration directory; empty: the device has none
    profile_problem: PluginProblem | None = None  # the file cannot be used
    # configured schedules: of the integration, of its points, of single devices
    schedules: ScheduleSet = frozenset()
    entity_schedules: Mapping[str, ScheduleSet] = field(default_factory=dict)
    device_schedules: Mapping[str, DeviceSchedules] = field(default_factory=dict)
    night: NightMode | None = None  # the device sleeps at night (offline_at_night)
    # configured roles per point: of the integration, of single devices (they win)
    entity_roles: Mapping[str, str] = field(default_factory=dict)
    device_roles: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # the values a person chose to show per device key (empty tuple: show none)
    device_display: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    title: str = ""  # the name the person gave the device; replaces the name of the plugin
    # what the target of an export instance gets; None: everything
    export_selection: ExportSelection | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class HostSettings:
    setup_timeout: float = 30.0
    stop_timeout: float = 10.0
    retry_initial: float = 5.0
    retry_max: float = 300.0
    retry_attempts: int = 5
    stable_after: float = 600.0
    default_interval: float = 30.0  # read interval of a group that names none (D14)
    location: SiteLocation | None = None  # the site location plugins see
    # the expert switch: an unverified profile needs no confirmation (writing stays locked)
    skip_confirmation: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class InstanceStatus:
    instance_id: str
    plugin_id: str
    state: InstanceState
    attempts: int
    problem: PluginProblem | None
    issues: tuple[Issue, ...]  # settings issues, paths relative to the instance
    next_retry_in: float | None
    entry_issues: tuple[Issue, ...] = ()  # paths from the configuration root
    counters: Mapping[str, int] = field(default_factory=dict)  # of the running plugin


def _first_time(inst: _Instance, question: str) -> int:
    """The level for an unanswered question: the status asks again every few seconds."""
    if question in inst.unanswered:
        return logging.DEBUG
    inst.unanswered.add(question)
    return logging.WARNING


@dataclass(slots=True)
class _Instance:
    config: InstanceConfig
    candidate: Candidate | None = None
    settings: Mapping[str, Any] = field(default_factory=dict)
    state: InstanceState = InstanceState.STOPPED
    attempts: int = 0
    problem: PluginProblem | None = None
    issues: tuple[Issue, ...] = ()
    retry_at: float | None = None
    running_since: float | None = None
    plugin: Plugin | None = None
    context: HostContext | None = None
    group: SupervisedGroup | None = None
    task: asyncio.Task[None] | None = None
    # identification (profiles with `identify`): the discovery before the firmware filter, what
    # was learned, the job that reads it (never handed to the scheduler) and the re-reading task
    discovery_raw: Discovery | None = None
    identity_report: IdentityReport | None = None
    identity_job: ReadJob | None = None
    identity_task: asyncio.Task[None] | None = None
    firmware_confirmed: bool = False  # the firmware text came from the device, not the registry
    uses_location: bool = False  # it read the site location: a change starts it again
    leaving: bool = False  # it is being removed: nothing starts it again
    # one at a time ends a run: a restart for a new location, or the removal
    ending: asyncio.Lock = field(default_factory=asyncio.Lock)
    schedule_warnings: set[str] = field(default_factory=set)  # warned once per device key
    # the questions the plugin object failed to answer; each is a warning only the first time
    unanswered: set[str] = field(default_factory=set)
    # the write points of the profile each device is read by (empty for an unverified profile),
    # with their outputs resolved
    write_points: dict[str, Mapping[str, WritePoint]] = field(default_factory=dict)
    output_findings: set[str] = field(default_factory=set)  # warned once per code
    # the writer of each device whose profile has write points and whose adapter can write
    profile_writers: dict[str, ProfileWriter] = field(default_factory=dict)


class PluginExited(Exception):
    """A plugin called sys.exit(); raised in its place so only that instance fails."""


async def _contained(awaitable: Awaitable[T]) -> T:
    """Await plugin code; SystemExit becomes PluginExited.

    asyncio re-raises SystemExit out of a task step into the event loop, which would end the
    platform without its graceful stop. KeyboardInterrupt is left alone on purpose."""
    try:
        return await awaitable
    except SystemExit as error:
        raise PluginExited from error


def instance_profiles(
    own: DeviceProfile | None, profiles: Sequence[DeviceProfile]
) -> Sequence[DeviceProfile]:
    """The profiles one instance sees: those of its plugin, with the profile of its device in
    place of the one it was copied from."""
    if own is None:
        return profiles
    return [own if profile.key == own.key else profile for profile in profiles]


def _chosen_profile(
    config: InstanceConfig, profiles: Sequence[DeviceProfile]
) -> tuple[DeviceProfile | None, ProfileVariant | None]:
    """The profile and variant an instance names; a profile with one variant needs no name."""
    profile = next((p for p in profiles if p.key == config.profile), None)
    if profile is None:
        return None, None
    if config.variant:
        return profile, profile.variants.get(config.variant)
    if len(profile.variants) == 1:
        return profile, next(iter(profile.variants.values()))
    return profile, None


def _no_publish(*_: object) -> bool:
    return False


def _reads_firmware(job: ReadJob) -> bool:
    identify = job.profile.identify
    return identify is not None and identify.firmware_point in job.group.points


def _identify_delay(
    identity: Identity, inst: _Instance, job: ReadJob, *, first: bool, skipped: bool, failed: bool
) -> float:
    """How long to wait before the next look at the identification."""
    if skipped:
        return IDENTIFY_SKIP_RETRY  # look again soon: the night may be over
    if not identity.read:
        return IDENTIFY_FIRST_RETRY if first else IDENTIFY_RETRY
    if failed or (not inst.firmware_confirmed and _reads_firmware(job)):
        return IDENTIFY_RETRY  # a new plan failed, or the firmware is not confirmed yet
    return IDENTIFY_REREAD


def _offline_expected(job: ReadJob) -> bool:
    """Is the device expected to be silent now? The rule is not ours: a failing one counts as no."""
    check = job.offline_expected
    if check is None:
        return False
    try:
        return bool(check())
    except Exception:  # noqa: BLE001
        return False


def _frames(error: BaseException) -> str:
    # file, line and function only: source lines and messages can carry values
    return frames_text(error.__traceback__)


def _setup_problem(instance_id: str, plugin_id: str, error: BaseException) -> PluginProblem:
    """What a failed setup means: a configuration code of the plugin, or `setup_failed`."""
    log.warning("plugin instance %s: setup failed: %s", instance_id, type(error).__name__)
    log.debug("plugin instance %s setup frames:\n%s", instance_id, _frames(error))
    if isinstance(error, PluginError) and error.code in CONFIGURATION_CODES:
        params = {name: str(value) for name, value in error.params.items()}
        return PluginProblem(plugin_id, error.code, params)  # e.g. a missing setting
    return PluginProblem(plugin_id, "setup_failed", {"error": type(error).__name__})


def _outputs_in_use(
    discovery: Discovery, profile: DeviceProfile | None
) -> tuple[dict[str, WritePoint], list[str]]:
    """The write points of the profile in use, limited to those `discovery` lists, with their
    outputs resolved (`resolve_outputs`, whose findings come second). What the discovery
    itself says about outputs never counts."""
    listed = {write.point for write in discovery.write_points}
    allowed = {} if profile is None else profile.write_points()
    types = {entity.point: entity.entity_type for entity in discovery.entities}
    return resolve_outputs({name: p for name, p in allowed.items() if name in listed}, types)


_INSTANCE_TASK = "plugin instance task"


async def _passed(lock: asyncio.Lock) -> None:
    """Return once whoever holds the lock now has let go of it."""
    async with lock:
        pass  # holding it once is all: whoever had it before is done


class PluginHost:
    def __init__(
        self,
        *,
        clock: Clock,
        bus: EventBus,
        registry: Registry,
        states: StateManager,
        sources: SourceSelector,
        settings: HostSettings,
        scheduler: Scheduler | None = None,
        entity_name: Callable[[EntityRecord], str] | None = None,
        series: SeriesAccess | None = None,
        history_exports: HistoryExportAccess | None = None,
        on_outputs: Callable[[str, str, frozenset[str]], None] | None = None,
    ) -> None:
        self._on_outputs = on_outputs
        self._series = series
        self._history_exports = history_exports
        self._scheduler = scheduler
        self._entity_name = entity_name
        self._registry_watch = RegistryWatch(registry)
        self._source_graph = SourceGraph(registry)
        self._clock = clock
        self._bus = bus
        self._registry = registry
        self._states = states
        self._sources = sources
        self._settings = settings
        self._candidates: list[Candidate] = []
        self._instances: dict[str, _Instance] = {}
        self._display_warned: set[tuple[str, str]] = set()
        self._started: list[_Instance] = []  # in start order
        self._stopping = False
        self._running = False  # run() is under way: an added instance starts at once

    @property
    def source_graph(self) -> SourceGraph:
        """What the running instances declared to compute from what; to be read only."""
        return self._source_graph

    def describe(self, instance_id: str) -> Mapping[str, object]:
        """What a running instance says about itself; {} if it says nothing or fails."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.plugin is None or inst.state is not InstanceState.RUNNING:
            return {}
        try:
            described = dict(inst.plugin.describe())
        except Exception as error:  # noqa: BLE001 - a plugin must not break the status
            log.log(
                _first_time(inst, "describe"),
                "%s cannot describe itself: %s",
                instance_id,
                type(error).__name__,
            )
            return {}
        inst.unanswered.discard("describe")
        return described

    def candidates(self) -> list[Candidate]:
        return list(self._candidates)

    def prepare(self, candidates: Sequence[Candidate], instances: Sequence[InstanceConfig]) -> None:
        self._candidates = list(candidates)
        self._stopping = False
        self._instances = {}
        self._started = []
        for config in instances:
            self._register(config)

    def _known(self) -> dict[str, Candidate]:
        known: dict[str, Candidate] = {}
        for c in self._candidates:  # the first candidate of an id is the one that was accepted
            if c.manifest is not None:
                known.setdefault(c.manifest.id, c)
        return known

    def _register(self, config: InstanceConfig) -> _Instance:
        """Check one instance and enter it; it is startable (`STOPPED`) or ends in the state
        that names why it is not."""
        inst = _Instance(config=config)
        self._instances[config.id] = inst
        candidate = self._known().get(config.plugin)
        if candidate is None:
            self._set(inst, InstanceState.REJECTED, PluginProblem(config.plugin, "unknown_plugin"))
        elif not candidate.accepted:
            problem = (
                candidate.problems[0]
                if candidate.problems
                else PluginProblem(config.plugin, "unknown_plugin")
            )
            self._set(inst, InstanceState.REJECTED, problem)
        elif not config.enabled:
            self._set(inst, InstanceState.STOPPED)
        elif config.profile_problem is not None:  # never another profile instead
            self._set(inst, InstanceState.CONFIG_INVALID, config.profile_problem)
        else:
            assert candidate.plugin_class is not None
            data, issues = validate(candidate.plugin_class.settings_schema, config.settings)
            if issues or config.entry_issues:
                inst.issues = tuple(issues)
                self._set(inst, InstanceState.CONFIG_INVALID)
            else:
                inst.candidate = candidate
                inst.settings = data if isinstance(data, Mapping) else {}
                inst.state = InstanceState.STOPPED  # startable; run() starts it
        return inst

    async def add_instance(self, config: InstanceConfig) -> InstanceStatus:
        """Enter one more instance; while `run()` is under way it starts at once, otherwise
        `run()` starts it. A running instance is not touched. A known id raises `ValueError`."""
        if config.id in self._instances:
            raise ValueError(f"instance {config.id} exists")
        inst = self._register(config)
        if self._running and not self._stopping and inst.candidate is not None and config.enabled:
            inst.task = asyncio.create_task(
                self._supervise(inst), name=f"plugin-instance:{config.id}"
            )
        return next(s for s in self.status() if s.instance_id == config.id)

    async def remove_instance(self, instance_id: str, deadline: float) -> None:
        """Stop one instance and forget it (to undo an `add_instance`); unknown ids are ignored."""
        inst = self._instances.get(instance_id)
        if inst is None:
            return
        inst.leaving = True  # at once: a restart under way must not start it again
        async with inst.ending:
            task, inst.task = inst.task, None
            if task is not None:
                task.cancel()
                remaining = max(0.0, deadline - self._clock.monotonic())
                for hung in await wait_tasks(self._clock, [task], remaining):
                    abandon(hung, _INSTANCE_TASK)
            await self._release(inst, self._settings.stop_timeout, deadline)
            self._instances.pop(instance_id, None)
            if inst in self._started:
                self._started.remove(inst)

    async def set_location(self, location: SiteLocation | None) -> tuple[str, ...]:
        """Take a new site location. The instances that have read the old one are started
        again (their resources stay open); returns their ids."""
        if location == self._settings.location:
            return ()
        self._settings = replace(self._settings, location=location)
        found = [i for i in self._instances.values() if i.uses_location and i.config.enabled]
        restarted = []
        for inst in found:
            if await self._start_again(inst):
                restarted.append(inst.config.id)
        return tuple(restarted)

    async def _start_again(self, inst: _Instance) -> bool:
        """End the run of an instance and begin a new one, with a fresh count of attempts.
        False if there is nothing to start, also if it is removed meanwhile."""
        async with inst.ending:
            return await self._end_and_start(inst)

    async def _end_and_start(self, inst: _Instance) -> bool:
        if inst.leaving or not self._running or self._stopping or inst.candidate is None:
            return False
        task, inst.task = inst.task, None
        if task is not None:
            task.cancel()
            for hung in await wait_tasks(self._clock, [task], self._settings.stop_timeout):
                abandon(hung, _INSTANCE_TASK)
        await self._release(inst, self._settings.stop_timeout, None)
        gone = inst.leaving or self._instances.get(inst.config.id) is not inst
        if gone or self._stopping or inst.task is not None:
            return False
        inst.attempts, inst.problem, inst.retry_at, inst.running_since = 0, None, None, None
        inst.task = asyncio.create_task(
            self._supervise(inst), name=f"plugin-instance:{inst.config.id}"
        )
        return True

    def devices_of(self, instance_id: str) -> tuple[str, ...]:
        """The devices an instance has registered so far (a learning instance registers them
        with its data); `()` for an unknown instance."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.context is None:
            return ()
        return tuple(sorted(inst.context.device_uids))

    def device_keys_of(self, instance_id: str) -> tuple[str, ...]:
        """The device keys an instance has registered so far; `()` for an unknown instance."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.context is None:
            return ()
        return tuple(sorted(inst.context.device_keys))

    def set_display(self, instance_id: str, device_display: Mapping[str, tuple[str, ...]]) -> None:
        """Replace the values to show per device key of an instance, without stopping it; an
        unknown instance is ignored."""
        inst = self._instances.get(instance_id)
        if inst is not None:
            inst.config = replace(inst.config, device_display=dict(device_display))

    def set_export_selection(self, instance_id: str, selection: ExportSelection | None) -> None:
        """Replace what the target of an export instance gets, without stopping it; an unknown
        instance is ignored."""
        inst = self._instances.get(instance_id)
        if inst is None:
            return
        inst.config = replace(inst.config, export_selection=selection)  # for a later restart
        if inst.context is not None:
            inst.context.set_export_selection(selection)

    def plugin(self, instance_id: str) -> Plugin | None:
        """The plugin object of a running instance; None if it has none (read-only access)."""
        inst = self._instances.get(instance_id)
        return None if inst is None else inst.plugin

    def state_of(self, instance_id: str) -> InstanceState | None:
        """The state of an instance; None for an unknown one."""
        inst = self._instances.get(instance_id)
        return None if inst is None else inst.state

    def category(self, instance_id: str) -> str:
        """The category of the plugin of an instance, empty if it has none."""
        inst = self._instances.get(instance_id)
        return "" if inst is None or inst.candidate is None else inst.candidate.manifest.category

    def kind(self, instance_id: str) -> PluginKind | None:
        """The kind of the plugin of an instance; None for an unknown or unprepared one."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.candidate is None:
            return None
        return inst.candidate.manifest.kind

    def identity(self, instance_id: str) -> IdentityReport | None:
        """What the host learned about the device of an instance (identification read, checks
        against its profile, suggestions); None if the instance has no identification."""
        inst = self._instances.get(instance_id)
        return None if inst is None else inst.identity_report

    def profile_check_record(self, instance_id: str) -> dict[str, object] | None:
        """The confirmation stored with an instance, in the form of its configuration entry;
        None for an unknown instance or one without a confirmation."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.config.profile_check is None:
            return None
        return record_entry(inst.config.profile_check)

    def profile_in_use(self, instance_id: str) -> dict[str, str] | None:
        """The profile an instance reads with, for a report on it: key, variant, content hash,
        and model and firmware as the device told them (empty before it answered). None for an
        unknown instance or one without a chosen profile."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.candidate is None:
            return None
        profiles = instance_profiles(inst.config.device_profile, inst.candidate.profiles)
        profile, variant = _chosen_profile(inst.config, profiles)
        if profile is None or variant is None:
            return None
        identity = None if inst.identity_report is None else inst.identity_report.identity
        return {
            "profile": profile.key,
            "variant": variant.name,
            "content_hash": profile_content_hash(profile, variant),
            "model": (identity.model if identity else None) or "",
            "firmware": (identity.firmware if identity else None) or "",
        }

    def resource(self, instance_id: str) -> str | None:
        """The id of the resource an instance reaches its device through; None without one."""
        inst = self._instances.get(instance_id)
        connection = None if inst is None else inst.config.connection
        return getattr(connection, "resource", None)

    def profile_file(self, instance_id: str) -> tuple[str, bool]:
        """The profile file of an instance (empty: it has none) and whether the plugin's
        profile has changed since the file was made."""
        inst = self._instances.get(instance_id)
        if inst is None:
            return "", False
        return inst.config.profile_file, inst.config.profile_newer

    def feedback_kind(self, instance_id: str) -> str | None:
        """What a report on this instance is about: `profile` for a profile that is checked at
        the device, `message` for what a plugin received itself, otherwise nothing."""
        if self.profile_check_state(instance_id) != STATE_NOT_REQUIRED:
            return "profile"
        return None if self._reporter(instance_id) is None else "message"

    def _reporter(self, instance_id: str) -> Callable[[], Mapping[str, Any] | None] | None:
        """The report method of a running instance of a built-in plugin. A foreign plugin is
        not asked: nobody has seen what it would put into a report that leaves the home."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.plugin is None or inst.state is not InstanceState.RUNNING:
            return None
        if inst.candidate is None or inst.candidate.directory.resolve().parent != BUILTIN_ROOT:
            return None
        return getattr(inst.plugin, "feedback_message", None)

    def feedback_message(self, instance_id: str) -> Mapping[str, Any] | None:
        """What a built-in plugin received last, ready for a report; None if there is nothing
        or it fails."""
        report = self._reporter(instance_id)
        if report is None:
            return None
        inst = self._instances[instance_id]
        try:
            found = report()
        except Exception as error:  # noqa: BLE001 - a plugin must not break the status
            log.log(
                _first_time(inst, "feedback_message"),
                "%s cannot report what it received: %s",
                instance_id,
                type(error).__name__,
            )
            return None
        inst.unanswered.discard("feedback_message")
        if found is None or inst.candidate is None or inst.candidate.manifest is None:
            return found
        return {**found, "plugin_version": inst.candidate.manifest.version}

    def profile_check_state(self, instance_id: str) -> str:
        """The state of the check of the profile of an instance at its device: `not_required`,
        `confirmed`, `firmware_changed` (confirmed, but the device reports another firmware),
        `modified` (the file of the device was changed) or `unconfirmed`. An unknown instance, or one without a chosen profile and variant, needs
        no check."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.candidate is None:
            return STATE_NOT_REQUIRED
        own = inst.config.device_profile
        profile, variant = _chosen_profile(
            inst.config, instance_profiles(own, inst.candidate.profiles)
        )
        if profile is None or variant is None:
            return STATE_NOT_REQUIRED
        if inst.config.profile_modified:
            return STATE_MODIFIED
        report = inst.identity_report
        return check_state(
            profile,
            variant,
            inst.config.profile_check,
            skip=self._settings.skip_confirmation,
            firmware=None if report is None else report.identity.firmware,
        )

    def status(self) -> list[InstanceStatus]:
        now = self._clock.monotonic()
        result = []
        for inst in sorted(self._instances.values(), key=lambda i: i.config.id):
            retry_in = None
            if inst.state is InstanceState.RETRYING and inst.retry_at is not None:
                retry_in = max(0.0, inst.retry_at - now)
            result.append(
                InstanceStatus(
                    instance_id=inst.config.id,
                    plugin_id=inst.config.plugin,
                    state=inst.state,
                    attempts=inst.attempts,
                    problem=inst.problem,
                    issues=inst.issues,
                    next_retry_in=retry_in,
                    entry_issues=inst.config.entry_issues,
                    counters=self._counters(inst),
                )
            )
        return result

    @staticmethod
    def _counters(inst: _Instance) -> Mapping[str, int]:
        if inst.plugin is None or inst.state is not InstanceState.RUNNING:
            return {}
        try:
            counters = inst.plugin.counters()
            found = {str(name): int(value) for name, value in counters.items()}
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.log(
                _first_time(inst, "counters"),
                "instance %s: counters failed: %s",
                inst.config.id,
                type(error).__name__,
            )
            return {}
        inst.unanswered.discard("counters")
        return found

    def role_findings(self) -> list[RoleFinding]:
        """The configured roles that did not take effect, over all instances of this run."""
        return [
            finding
            for inst in self._instances.values()
            if inst.context is not None
            for finding in [*inst.context.role_findings, *inst.context.unseen_role_devices()]
        ]

    def role_source(self, record: EntityRecord) -> str:
        """ "config" if the configuration of the owning instance sets the role of this entity
        (also "none"), else "profile"."""
        owner = self.device_owner(record.device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        if inst is None:
            return "profile"
        try:
            key = self._registry.device(record.device_uid).device_key
        except RegistryError:
            return "profile"
        roles = RoleOverrides(inst.config.entity_roles, inst.config.device_roles)
        return "config" if record.description.point in roles.for_device(key) else "profile"

    def display_of(self, device_uid: str) -> EffectiveDisplay | None:
        """The values the device list shows for a device: the stored choice of its instance,
        else the defaults of its plugin, else the basic rule. None while no instance owns the
        device."""
        owner = self.device_owner(device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        if inst is None:
            return None
        try:
            key = self._registry.device(device_uid).device_key
        except RegistryError:
            return None
        # neither an orphaned entity (the point vanished) nor a button is offered or shown
        entities = [
            r.description
            for r in self._registry.entities(device_uid)
            if not r.orphaned and is_value(r.description)
        ]
        defaults: tuple[str, ...] = ()
        if inst.plugin is not None:
            try:
                defaults = inst.plugin.display_defaults(entities)
            except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
                warned = (inst.config.id, type(error).__name__)
                if warned not in self._display_warned:
                    self._display_warned.add(warned)
                    log.warning("instance %s: display_defaults failed: %s", *warned)
        return effective_display(entities, defaults, inst.config.device_display.get(key))

    def write_points(self, device_uid: str) -> Mapping[str, WritePoint]:
        """The write points of a device by point name, from the profile the device is read by
        and only if that profile is verified. A write point the discovery does not list
        (the firmware has not got it) is left out as well. Each has `output` and `kind` set
        (`resolve_outputs`). Empty for an unknown device."""
        owner = self.device_owner(device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        return {} if inst is None else inst.write_points.get(device_uid, {})

    def writer(self, device_uid: str) -> Writer | None:
        """What writes to a device: the running plugin that registered it if it overrides
        `DeviceIntegration.write` (it keeps precedence), else the profile writer of the device
        (a verified, unchanged profile with write points, an adapter that can write). None while
        its instance does not run."""
        owner = self.device_owner(device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        if inst is None or inst.state is not InstanceState.RUNNING:
            return None
        plugin = inst.plugin
        if isinstance(plugin, DeviceIntegration) and writes(plugin):
            return plugin
        return inst.profile_writers.get(device_uid)

    def _note_write_points(
        self,
        inst: _Instance,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile | None,
        variant: ProfileVariant | None,
    ) -> None:
        """Remember what the profile in use allows to be written and what it says about
        outputs, never what a discovery claims: the write points of an unverified profile are
        none."""
        uid = device_uid(context.plugin_id, discovery.device_key)
        points, findings = _outputs_in_use(discovery, profile)
        inst.write_points[uid] = points
        self._note_profile_writer(inst, uid, profile, variant)
        for code in findings:
            if code not in inst.output_findings:
                inst.output_findings.add(code)
                log.warning("plugin instance %s: outputs: %s", inst.config.id, code)

    @staticmethod
    def _note_profile_writer(
        inst: _Instance, uid: str, profile: DeviceProfile | None, variant: ProfileVariant | None
    ) -> None:
        """Keep a writer for the device if the profile it is read by has write points (a
        verified, unchanged one: `write_points()` is empty otherwise) and the adapter of its
        connection has a point writer; drop it otherwise."""
        inst.profile_writers.pop(uid, None)
        connection = inst.config.connection
        if (
            profile is None
            or variant is None
            or connection is None
            or inst.config.profile_modified
            or not profile.write_points()
        ):
            return
        reader = PluginHost._reader(inst)
        writer = getattr(connection, "writer", lambda: None)()
        if reader is None or writer is None:
            return
        inst.profile_writers[uid] = ProfileWriter(
            profile=profile, variant=variant, connection=connection, reader=reader, writer=writer
        )

    def _report_outputs(
        self, inst: _Instance, discovery: Discovery, profile: DeviceProfile | None
    ) -> None:
        """Tell which outputs a device has, after each successful discovery. `discovery` is
        what the plugin delivered, not narrowed by the identification: a point that is only
        left out while the firmware is unknown must not count as gone. Never raises."""
        if self._on_outputs is None:
            return
        try:
            points, _ = _outputs_in_use(discovery, profile)
            outputs = frozenset(point.output for point in points.values())
            self._on_outputs(inst.config.id, discovery.device_key, outputs)
        except Exception as error:  # noqa: BLE001 - this runs inside calls of the plugin
            log.error(
                "plugin instance %s: outputs not reported: %s",
                inst.config.id,
                type(error).__name__,
            )

    def device_owner(self, device_uid: str) -> str | None:
        """The instance that registered a device in this run, None while none has."""
        for inst in self._instances.values():
            if inst.context is not None and device_uid in inst.context.device_uids:
                return inst.config.id
        return None

    async def run(self) -> None:
        self._running = True
        for inst in self._instances.values():
            if inst.candidate is not None and inst.config.enabled and inst.task is None:
                inst.task = asyncio.create_task(
                    self._supervise(inst), name=f"plugin-instance:{inst.config.id}"
                )
        tasks = [inst.task for inst in self._instances.values() if inst.task is not None]
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.Event().wait()  # instances may all have failed; the host keeps running
        except asyncio.CancelledError:
            self._running = False
            # instances added while running have tasks of their own
            for task in [i.task for i in self._instances.values() if i.task is not None]:
                task.cancel()
            raise

    async def stop(self, deadline: float) -> None:
        """Stop all instances; `deadline` is a clock.monotonic() value.

        Returns by the deadline even if plugin code ignores cancellation."""
        self._stopping = True
        tasks = [inst.task for inst in self._instances.values() if inst.task is not None]
        for task in tasks:
            task.cancel()
        remaining = max(0.0, deadline - self._clock.monotonic())
        for task in await wait_tasks(self._clock, tasks, remaining):
            abandon(task, _INSTANCE_TASK)
        for inst in reversed(self._started):
            if inst.plugin is None and inst.group is None and inst.context is None:
                continue
            await self._release(inst, self._settings.stop_timeout, deadline)
        await self._await_restarts(deadline)
        for inst in self._instances.values():
            if inst.state in (
                InstanceState.STARTING,
                InstanceState.RUNNING,
                InstanceState.RETRYING,
            ):
                self._set(inst, InstanceState.STOPPED)

    async def _await_restarts(self, deadline: float) -> None:
        """Wait, up to the deadline, for restarts for a new location that are still ending a
        run: their plugin code is being stopped."""
        waiting = [
            asyncio.create_task(_passed(i.ending), name="plugin-restart-wait")
            for i in self._instances.values()
            if i.ending.locked()
        ]
        remaining = max(0.0, deadline - self._clock.monotonic())
        for task in await wait_tasks(self._clock, waiting, remaining):
            task.cancel()  # our own waiter; what it waited for goes on by itself

    # --- instance supervision -------------------------------------------------------------

    async def _supervise(self, inst: _Instance) -> None:
        settings = self._settings
        while True:
            try:
                problem = await self._attempt(inst)
            except Exception as error:  # noqa: BLE001 - host or plugin code; never kill the loop
                log.error("plugin instance %s: unexpected %s", inst.config.id, type(error).__name__)
                log.debug("plugin instance %s frames:\n%s", inst.config.id, _frames(error))
                problem = PluginProblem(
                    inst.config.plugin, "crashed", {"error": type(error).__name__}
                )
            self._end_run(inst)
            await self._release(inst, settings.stop_timeout, None)
            if self._stopping:
                return  # a task that ignored cancellation must not carry on after stop()
            inst.attempts += 1
            if self._gave_up(inst, problem):
                return
            delay = min(settings.retry_initial * 2 ** (inst.attempts - 1), settings.retry_max)
            inst.retry_at = self._clock.monotonic() + delay
            self._set(inst, InstanceState.RETRYING, problem)
            await self._clock.sleep(delay)
            inst.retry_at = None
            if self._stopping:
                return

    def _end_run(self, inst: _Instance) -> None:
        """A run that lasted long enough starts the count of attempts anew."""
        if inst.running_since is None:
            return
        ran = self._clock.monotonic() - inst.running_since
        inst.running_since = None
        if ran >= self._settings.stable_after:
            inst.attempts = 0

    def _gave_up(self, inst: _Instance, problem: PluginProblem) -> bool:
        """Marks the instance failed if retrying cannot help or the attempts are used up."""
        if problem.code in CONFIGURATION_CODES:  # retrying cannot help
            self._set(inst, InstanceState.FAILED, problem)
            return True
        if inst.attempts >= self._settings.retry_attempts:
            self._set(
                inst,
                InstanceState.FAILED,
                PluginProblem(
                    inst.config.plugin,
                    "retries_exhausted",
                    {"attempts": inst.attempts, "cause": problem.code},
                ),
            )
            return True
        return False

    async def _attempt(self, inst: _Instance) -> PluginProblem:
        """One start and run of the instance. Returns the problem that ended it."""
        assert inst.candidate is not None and inst.candidate.plugin_class is not None
        assert inst.candidate.manifest is not None
        plugin_id = inst.config.plugin
        candidate = inst.candidate
        profiles = instance_profiles(inst.config.device_profile, candidate.profiles)
        profile, variant = _chosen_profile(inst.config, profiles)
        context = HostContext(
            instance_id=inst.config.id,
            plugin_id=plugin_id,
            settings=inst.settings,
            profiles=profiles,
            kind=candidate.manifest.kind,
            clock=self._clock,
            bus=self._bus,
            registry=self._registry,
            states=self._states,
            sources=self._sources,
            connection=inst.config.connection,
            profile=profile,
            variant=variant,
            record_push=None if self._scheduler is None else self._scheduler.record_push,
            learns_devices=issubclass(candidate.plugin_class, DeviceIntegration)
            and candidate.plugin_class.learns_devices,
            schedule=lambda discovery, learned, learned_variant: self._reschedule(
                inst, context, discovery, learned, learned_variant
            ),
            owner=self.device_owner,
            registry_watch=self._registry_watch,
            entity_name=self._entity_name,
            roles=RoleOverrides(inst.config.entity_roles, inst.config.device_roles),
            title=inst.config.title,
            series=self._series,
            location=lambda: self._settings.location,  # asked at each read: it may change
            on_location_read=lambda: setattr(inst, "uses_location", True),
            source_graph=self._source_graph,
            reads_values=candidate.manifest.reads_values,
            export_selection=inst.config.export_selection,
            reads_history=candidate.manifest.reads_history,
            history_exports=self._history_exports,
        )
        inst.plugin, inst.context, inst.group = None, context, None
        inst.discovery_raw, inst.identity_report, inst.identity_job = None, None, None
        if inst not in self._started:
            self._started.append(inst)
        self._set(inst, InstanceState.STARTING)

        failures: list[BaseException] = []
        timeout = self._settings.setup_timeout
        try:
            await within(
                self._clock, self._guarded_setup(inst, candidate, context, failures), timeout
            )
        except TimeoutError:
            log.warning("plugin instance %s: setup timed out", inst.config.id)
            return PluginProblem(plugin_id, "setup_timeout", {"seconds": f"{timeout:g}"})
        if failures:
            return _setup_problem(inst.config.id, plugin_id, failures[0])

        if self._stopping or inst.plugin is None:
            # the host stopped (and may have released the instance) during the setup
            return PluginProblem(plugin_id, "stopped", {})
        group = SupervisedGroup(f"plugin:{inst.config.id}", self._bus)
        inst.group = group
        plugin = inst.plugin
        group.start(lambda: _contained(plugin.run()))
        inst.running_since = self._clock.monotonic()
        self._set(inst, InstanceState.RUNNING)
        self._warn_unknown_devices(inst, plugin, context)
        if inst.identity_job is not None and inst.identity_report is not None:
            inst.identity_task = asyncio.create_task(
                self._reread_identity(inst, plugin, context, inst.identity_job),
                name=f"identity:{inst.config.id}",
            )
        final = await group.wait()
        error_name = group.error if final is GroupState.FAILED and group.error else "ExitedEarly"
        log.warning("plugin instance %s ended unexpectedly: %s", inst.config.id, error_name)
        return PluginProblem(plugin_id, "crashed", {"error": error_name})

    async def _guarded_setup(
        self,
        inst: _Instance,
        candidate: Candidate,
        context: HostContext,
        failures: list[BaseException],
    ) -> None:
        """The setup of the plugin and, for one that does not learn its devices, the start
        of its device; an error of the plugin code is added to `failures`."""
        assert candidate.plugin_class is not None
        try:
            plugin = candidate.plugin_class()
            inst.plugin = plugin  # from here on stop() is called on release
            inst.unanswered.clear()
            await plugin.setup(context)
            # a plugin that learns its devices registers them in `run()`, from its data
            if isinstance(plugin, DeviceIntegration) and not plugin.learns_devices:
                discovery = await plugin.discover()
                await self._start_device(inst, plugin, context, discovery)
        except (Exception, SystemExit) as error:  # noqa: BLE001 - plugin code
            failures.append(error)  # CancelledError and KeyboardInterrupt pass through

    def _reschedule(
        self,
        inst: _Instance,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile,
        variant: ProfileVariant,
    ) -> None:
        """Replace the read jobs of an instance by those of a profile a learning plugin chose.
        If they cannot be built or planned the old jobs stay."""
        plugin = inst.plugin
        if plugin is None:  # the release began
            return
        self._note_write_points(inst, context, discovery, profile, variant)
        # with no await in between: what is gone is locked before a command can reach it
        self._report_outputs(inst, discovery, profile)
        if self._scheduler is None:
            return
        self._renew_plan(inst, plugin, context, discovery, profile, variant)

    def _renew_plan(
        self,
        inst: _Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile | None,
        variant: ProfileVariant | None,
        *,
        initial: bool = False,
    ) -> bool:
        """Hand the effective read groups of a device to the scheduler.

        The first planning of an instance (`initial`) adds the jobs one by one: a group the
        reader cannot plan is skipped and the others run. A re-plan replaces all jobs at once
        or, if that fails, changes nothing. Never raises; a failure never fails the instance."""
        self._note_write_points(inst, context, discovery, profile, variant)
        if self._scheduler is None:
            return False
        try:
            jobs = self._build_jobs(inst, plugin, context, discovery, profile, variant)
            if initial:
                for job in jobs:
                    self._scheduler.add(job)
                return True
            return self._scheduler.replace(inst.config.id, jobs)
        except Exception as error:  # noqa: BLE001 - scheduling must not fail the instance
            log.error(
                "plugin instance %s: cannot schedule: %s", inst.config.id, type(error).__name__
            )
            return False

    @staticmethod
    def _reader(inst: _Instance) -> Any:
        connection = inst.config.connection
        return None if connection is None else getattr(connection, "reader", lambda: None)()

    def _build_jobs(
        self,
        inst: _Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile | None,
        variant: ProfileVariant | None,
    ) -> list[ReadJob]:
        """The read jobs of the effective read groups of a device with a profile variant.

        A device without read groups, profile, variant or point reader gets none: that is the
        way of plugins with their own `run()`."""
        reader = self._reader(inst)
        if not discovery.read_groups or profile is None or variant is None or reader is None:
            self._warn_not_applicable(inst, discovery.device_key)
            return []
        groups = plan_groups(
            profile,
            variant,
            discovery.read_groups,
            default_interval=self._settings.default_interval,
            instance=inst.config.id,
            device=inst.config.device_schedules.get(discovery.device_key),
            entities=inst.config.entity_schedules,
            integration=inst.config.schedules,
        )
        return [
            self._job(inst, plugin, context, discovery, profile, variant, group, reader)
            for group in groups
        ]

    @staticmethod
    def _warn_not_applicable(inst: _Instance, device_key: str) -> None:
        """Schedules configured for a device the platform does not read (it reports by
        itself): they have no effect; said once per device."""
        config = inst.config
        configured = (
            config.schedules or config.entity_schedules or device_key in config.device_schedules
        )
        if not configured or device_key in inst.schedule_warnings:
            return
        inst.schedule_warnings.add(device_key)
        log.warning(
            "plugin instance %s: schedule_not_applicable (device %s is not read by schedule)",
            config.id,
            device_key,
        )

    @staticmethod
    def _warn_unknown_devices(inst: _Instance, plugin: Plugin, context: HostContext) -> None:
        """Device schedules for keys no device of the instance has: they have no effect.
        Plugins that learn their devices while running are left out."""
        if isinstance(plugin, DeviceIntegration) and plugin.learns_devices:
            return
        for key in sorted(set(inst.config.device_schedules) - context.device_keys):
            log.warning("plugin instance %s: schedule_unknown_device %s", inst.config.id, key)

    @staticmethod
    def _job(
        inst: _Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile,
        variant: ProfileVariant,
        group: PlannedGroup,
        reader: Any,
    ) -> ReadJob:
        postprocess = None
        if (
            isinstance(plugin, DeviceIntegration)
            and type(plugin).postprocess is not DeviceIntegration.postprocess
        ):
            postprocess = plugin.postprocess
        connection = inst.config.connection
        assert connection is not None
        return ReadJob(
            instance=inst.config.id,
            device_key=discovery.device_key,
            device_uid=device_uid(inst.config.plugin, discovery.device_key),
            group=group,
            profile=profile,
            variant=variant,
            connection=connection,
            reader=reader,
            publish=lambda key, point, value, at, quality, flags=frozenset(): context.publish(
                key, point, value, measured_at=at, quality=quality, flags=flags
            ),
            postprocess=postprocess,
            offline_expected=getattr(connection, "offline_expected", None),
            night=inst.config.night,
            resource=getattr(connection, "resource", None),
            min_pause=float(getattr(connection, "min_pause", 0.0)),
            read_groups=tuple(discovery.read_groups),
        )

    # --- identification -------------------------------------------------------------------

    async def _start_device(
        self, inst: _Instance, plugin: Plugin, context: HostContext, discovery: Discovery
    ) -> None:
        """Register the device and plan its reading. A profile with `identify` is first asked
        who the device is: points the firmware does not have are left out of both."""
        profile, variant = context.profile, context.variant
        if profile is None or profile.identify is None:
            context.register_device(discovery)
            self._renew_plan(inst, plugin, context, discovery, profile, variant, initial=True)
            self._report_outputs(inst, discovery, profile)
            return
        assert inst.candidate is not None
        job = self._identity_job(inst, plugin, context, discovery, profile, variant)
        identity = UNKNOWN if job is None else await self._read_identity(inst, job, profile)
        inst.firmware_confirmed = identity.firmware is not None
        if identity.firmware is None:  # unread or only in part: the stored firmware still holds
            identity = merge(self._stored_identity(context, discovery, profile), identity)
        restricted = restrict_discovery(
            discovery, firmware_excluded(profile, identity.numbers), identity
        )
        inst.discovery_raw = discovery
        inst.identity_job = job
        inst.identity_report = report_for(
            profile,
            instance_profiles(inst.config.device_profile, inst.candidate.profiles),
            identity,
        )
        context.register_device(restricted)
        self._renew_plan(inst, plugin, context, restricted, profile, variant, initial=True)
        self._report_outputs(inst, discovery, profile)

    def _identity_job(
        self,
        inst: _Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile,
        variant: ProfileVariant | None,
    ) -> ReadJob | None:
        """The job that reads the identification points, or None if there is nothing to read
        with (no variant, no reader, no point the variant addresses)."""
        reader = self._reader(inst)
        if variant is None or reader is None:
            return None
        points = tuple(
            p
            for p in identification_points(profile)
            if p in variant.points and p not in variant.unsupported
        )
        if not points:
            return None
        try:
            (group,) = plan_groups(
                profile,
                variant,
                [ReadGroup(name=IDENTIFY_GROUP, points=points)],
                default_interval=IDENTIFY_REREAD,
                instance=inst.config.id,
            )
            job = self._job(inst, plugin, context, discovery, profile, variant, group, reader)
        except Exception as error:  # noqa: BLE001 - identification is never a reason to fail
            log.warning(
                "plugin instance %s: identification not planned: %s",
                inst.config.id,
                type(error).__name__,
            )
            return None
        # nothing is published: the points are helpers
        return replace(job, group=replace(group, publish=frozenset()), publish=_no_publish)

    async def _read_run(self, job: ReadJob) -> LastRun:
        """One run of the identification job, within its time budget. Raises TimeoutError."""
        budget = min(IDENTIFY_READ_BUDGET, self._settings.setup_timeout / 3)
        return await within(
            self._clock, run_once(job, priority=Priority.SCHEDULED, clock=self._clock), budget
        )

    async def _read_identity(
        self, inst: _Instance, job: ReadJob, profile: DeviceProfile
    ) -> Identity:
        """The first read of the identification; UNKNOWN if it fails or takes too long. Failed
        reads count in the availability of the device like any read job."""
        try:
            run = await self._read_run(job)
        except TimeoutError:
            log.warning("plugin instance %s: identification timed out", inst.config.id)
            return UNKNOWN
        except Exception as error:  # noqa: BLE001 - never a reason to fail the start
            log.warning(
                "plugin instance %s: identification failed: %s",
                inst.config.id,
                type(error).__name__,
            )
            return UNKNOWN
        if run.error is not None:
            log.warning(
                "plugin instance %s: identification not read: %s", inst.config.id, run.error
            )
        return identity_from_run(profile, run)

    def _stored_identity(
        self, context: HostContext, discovery: Discovery, profile: DeviceProfile
    ) -> Identity:
        """What the registry remembers of the firmware of the device, as an unread identity."""
        assert profile.identify is not None
        uid = device_uid(context.plugin_id, discovery.device_key)
        try:
            text = self._registry.device(uid).firmware
        except RegistryError:
            return UNKNOWN
        if not text:
            return UNKNOWN
        numbers = firmware_numbers(text, profile.identify.firmware_pattern)
        return Identity(None, text, None, numbers, False)

    async def _try_reread(
        self, inst: _Instance, plugin: Plugin, context: HostContext, job: ReadJob
    ) -> bool | None:
        """One guarded re-read: True if it did not succeed, None when the context is closed."""
        try:
            return await self._reread_once(inst, plugin, context, job)
        except PluginError as error:
            if error.code == "closed":
                return None
            log.warning("plugin instance %s: identification: %s", inst.config.id, error.code)
        except Exception as error:  # noqa: BLE001 - the re-reading must not end by itself
            log.warning(
                "plugin instance %s: identification failed: %s",
                inst.config.id,
                type(error).__name__,
            )
        return True

    async def _reread_identity(
        self, inst: _Instance, plugin: Plugin, context: HostContext, job: ReadJob
    ) -> None:
        """Read the identification again: soon and often while it is unknown, daily when known.
        A new firmware renews the read plan. Ends silently when the context is closed."""
        first = True
        skipped = False  # the last turn was skipped because the device is expected to be silent
        failed = False  # the last attempt did not succeed (no answer, or no new read plan)
        while True:
            report = inst.identity_report
            if report is None:
                return
            delay = _identify_delay(
                report.identity, inst, job, first=first, skipped=skipped, failed=failed
            )
            first = False
            await self._clock.sleep(delay)
            skipped = _offline_expected(job)
            if skipped:
                continue
            outcome = await self._try_reread(inst, plugin, context, job)
            if outcome is None:
                return
            failed = outcome

    async def _reread_once(
        self, inst: _Instance, plugin: Plugin, context: HostContext, job: ReadJob
    ) -> bool:
        """One re-read. True if it did not succeed: no answer, or a new read plan that could
        not be made."""
        report, raw = inst.identity_report, inst.discovery_raw
        if report is None or raw is None or inst.candidate is None:
            return False
        try:
            run = await self._read_run(job)
        except TimeoutError:
            return True
        found = identity_from_run(job.profile, run)
        if not found.read:
            return True
        old = report.identity
        identity = merge(old, found)
        if identity == old:
            inst.firmware_confirmed = inst.firmware_confirmed or found.firmware is not None
            return False
        excluded = firmware_excluded(job.profile, identity.numbers)
        restricted = restrict_discovery(raw, excluded, identity)
        replan = identity.numbers != old.numbers and self._scheduler is not None
        # plan first: if that fails nothing changes and the next try may succeed
        if replan and not self._renew_plan(
            inst, plugin, context, restricted, job.profile, job.variant
        ):
            log.error("instance %s: read plan not renewed after a firmware change", inst.config.id)
            return True
        inst.firmware_confirmed = inst.firmware_confirmed or found.firmware is not None
        inst.identity_report = report_for(
            job.profile,
            instance_profiles(inst.config.device_profile, inst.candidate.profiles),
            identity,
        )
        context.register_device(restricted)
        if replan:
            log.info("instance %s: firmware changed, read plan renewed", inst.config.id)
        return False

    async def _cancel_identity(self, inst: _Instance) -> None:
        identity_task, inst.identity_task = inst.identity_task, None
        if identity_task is not None:
            identity_task.cancel()
            for hung in await wait_tasks(self._clock, [identity_task], CANCEL_GRACE):
                abandon(hung, "identification task")

    async def _stop_plugin_code(
        self, inst: _Instance, plugin: Plugin, stop_timeout: float, until: float | None
    ) -> None:
        left = None if until is None else max(0.0, until - self._clock.monotonic())
        budget = stop_timeout if left is None else min(stop_timeout, left)
        grace = CANCEL_GRACE if left is None else min(CANCEL_GRACE, max(0.0, left - budget))
        try:
            await within(self._clock, _contained(plugin.stop()), budget, grace=grace)
        except TimeoutError:
            log.error("plugin instance %s: stop() did not finish in time", inst.config.id)
        except Exception as error:  # noqa: BLE001 - plugin code
            log.error(
                "plugin instance %s: stop() failed: %s",
                inst.config.id,
                type(error).__name__,
            )
            log.debug("plugin instance %s stop frames:\n%s", inst.config.id, _frames(error))

    @staticmethod
    def _close_context(inst: _Instance) -> None:
        context, inst.context = inst.context, None
        if context is None:
            return
        try:
            context.close()
        except Exception as error:  # noqa: BLE001 - closing must not hide the stop
            log.error(
                "plugin instance %s: closing failed: %s",
                inst.config.id,
                type(error).__name__,
            )

    async def _release(self, inst: _Instance, stop_timeout: float, until: float | None) -> None:
        """Stop plugin code, end its task group and close the context.

        Never waits unbounded. `until` is a monotonic deadline for the whole release, or None
        for a budget of `stop_timeout` for each step. Each resource is taken from the instance
        only when its step starts, and the context is closed even if this is cancelled, so a
        later release by stop() finishes what was left."""
        await self._cancel_identity(inst)
        plugin, inst.plugin = inst.plugin, None
        inst.profile_writers.clear()
        inst.write_points.clear()  # nothing can be written to a device whose instance ends
        if self._scheduler is not None:
            self._scheduler.remove(inst.config.id)  # before stop(): no read meets a stopped plugin
        if inst.context is not None:
            inst.context.stop_recording()  # run() may still push until stop() has taken effect
        try:
            if plugin is not None:
                await self._stop_plugin_code(inst, plugin, stop_timeout, until)
            group, inst.group = inst.group, None
            if group is not None:
                left = None if until is None else max(0.0, until - self._clock.monotonic())
                await group.stop(stop_timeout if left is None else left)
        finally:
            self._close_context(inst)

    def _set(
        self, inst: _Instance, state: InstanceState, problem: PluginProblem | None = None
    ) -> None:
        inst.state = state
        inst.problem = problem
        code = problem.code if problem is not None else None
        log.info(
            "plugin instance %s (%s): %s%s",
            inst.config.id,
            inst.config.plugin,
            state.value,
            f" [{code}]" if code else "",
        )
        self._bus.publish(
            PluginStateChanged(
                instance=inst.config.id, plugin=inst.config.plugin, state=state.value, code=code
            )
        )
