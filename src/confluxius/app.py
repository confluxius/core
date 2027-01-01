"""Process lifecycle: start sequence, the two operating modes, controlled stop.

Start (concept section 3, subset):
  1. load and validate the configuration; on errors run in diagnose mode
  2. normal mode only: open the database, load registry and last states; any
     failure selects diagnose mode (the heartbeat thread is not running yet)
  3. start the loop monitor, the system group (metrics), the state group (normal
     mode with storage) and the heartbeat thread
  4. report readiness
The status API (group "web", uvicorn inside the event loop) starts last, in both modes, when
web.enabled holds; the web stack is imported only then.
Stop: announce, stop the web group first (it ends the open streams and frees the port, with
min(2 s, a tenth of the stop window)), stop integration groups in reverse order with a
deadline, then the state group, save the states and close the database, then the system group.
Plugins are started in normal mode only, after the storage is open, and stopped first, by
a deadline that keeps min(5 s, a quarter of the stop window) for the rest of the stop.
Communication resources are opened (bounded) before the plugin host starts and closed right
after the plugins, with the full stop deadline, before the storage is closed.
The interval scheduler (group "scheduler") runs the read jobs of devices with a profile; it is
stopped right after the plugins, before the resources close.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, tzinfo
from enum import Enum
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar

from confluxius import __version__
from confluxius.auth import AuthService
from confluxius.auth_settings import AuthSettings
from confluxius.automation_adapters import (
    AutomationMessenger,
    CommandSubmitter,
    OutputResolver,
    StateReadings,
)
from confluxius.automation_service import AutomationService
from confluxius.backup_admin import BackupAdmin
from confluxius.backup_copy import BackupCopier
from confluxius.backup_keeper import BackupKeeper
from confluxius.backup_service import BackupService
from confluxius.battery_groups import BatteryGroups
from confluxius.battery_storages import BatteryStorages
from confluxius.charge_history import ChargeHistory
from confluxius.commands import CommandManager
from confluxius.computed_review import PLUGIN as COMPUTED
from confluxius.computed_review import Checked, EditorService, Reviewer
from confluxius.config import (
    CORE_CROSS_CHECKS,
    ConfigIssue,
    ConfigResult,
    VersionDocument,
    default_settings,
    load_config,
    profile_checks,
)
from confluxius.config.loader import load_yaml
from confluxius.config.merge import owned_sections
from confluxius.config.notifications import (
    SECTION as NOTIFICATIONS,
)
from confluxius.config.notifications import (
    NotificationSettings,
    resolve_section,
    settings_from,
)
from confluxius.config.secret_store import SecretStore
from confluxius.config.versions import ActiveSource, ConfigVersions, active_version
from confluxius.config_service import MasterDataService
from confluxius.control import HostExecutor, HostWritePoints, StateBridge, StateReader
from confluxius.core.automation import AutomationEngine
from confluxius.core.automation_rules import parse_rules, uses_local_time
from confluxius.core.bus import EventBus
from confluxius.core.catalog import Catalog, default_catalog
from confluxius.core.clock import Clock, SystemClock
from confluxius.core.delivery import delivery_of
from confluxius.core.draftload import SchedulerLoadEstimator
from confluxius.core.events import PlatformStarted, PlatformStopping
from confluxius.core.export_selection import ExportSelection
from confluxius.core.levels import LevelNotice
from confluxius.core.loadcheck import LoadMonitor
from confluxius.core.outages import OutageNotice
from confluxius.core.outputs import ControlState, OutputId
from confluxius.core.readplan import instance_display, instance_roles, instance_schedules
from confluxius.core.registry import EntityRecord, Registry, RegistryError
from confluxius.core.resources import ResourceManager
from confluxius.core.schedule import SunUp
from confluxius.core.scheduler import NightMode, Scheduler
from confluxius.core.session import Session
from confluxius.core.suncalendar import SunCalendar
from confluxius.core.supervisor import SupervisedGroup
from confluxius.core.timewatch import TimeWatch
from confluxius.core.timezones import use_bundled_timezones, zone
from confluxius.core.transport import Transport
from confluxius.core.watchdog import HeartbeatThread, LoopLagMonitor, RestartGuard, exit_on_stall
from confluxius.device_owners import DeviceOwners
from confluxius.geocode import Geocoder
from confluxius.i18n import CORE_LOCALES, Translator, description_text
from confluxius.integration_service import (
    IntegrationService,
    LiveHooks,
    LiveStartError,
)
from confluxius.logsetup import (
    RingBufferHandler,
    configure_logging,
    loop_exception_handler,
    reset_logging,
)
from confluxius.notification_runtime import NotificationRuntime, PlatformFacts
from confluxius.notification_service import NotificationService
from confluxius.notify_channels import ChannelSender
from confluxius.notify_delivery import Delivery
from confluxius.notify_text import Kind, level_message, message_of
from confluxius.notify_text import Message as NotificationText
from confluxius.outputs_service import OutputsService
from confluxius.platform import PlatformServices
from confluxius.platform_backup import PlatformBackup, apply_confirmed_restore
from confluxius.platform_checks import PlatformChecks
from confluxius.platform_connections import PlatformConnections, resource_of
from confluxius.platform_storage import PlatformStorage
from confluxius.platform_web import Listening, PlatformWeb
from confluxius.plugin_api import (
    BrokerProtocol,
    EntityType,
    OutputKind,
    ProtocolAdapter,
    SiteLocation,
)
from confluxius.plugin_api.export import SELECTION_SCHEMA, Selection
from confluxius.plugin_api.schema import Issue, validate
from confluxius.plugin_facts import PluginFacts
from confluxius.plugins import device_profiles
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import (
    BUILTIN_ROOT,
    Candidate,
    check_plugins,
    find_plugins,
    load_plugins,
)
from confluxius.plugins.host import PluginHost
from confluxius.plugins.instance_facts import InstanceFacts
from confluxius.plugins.instance_memory import InstanceMemory
from confluxius.plugins.instances import (
    HostSettings,
    InstanceConfig,
    InstanceState,
    instance_profiles,
)
from confluxius.plugins.profile_check import parse_record
from confluxius.restore_service import RestoreService
from confluxius.runtime_metrics import runtime_metrics, write_metrics
from confluxius.status import AppStatus
from confluxius.storage.backup import SECRETS_FILE
from confluxius.storage.history_export import TargetSpec
from confluxius.storage.history_settings import HistorySettings
from confluxius.storage.restore_pending import Outcome
from confluxius.update_check import UpdateChecker

if TYPE_CHECKING:
    from confluxius.setup_service import SetupService
    from confluxius.submission_service import SubmissionService
    from confluxius.system_tools import SystemToolsService
    from confluxius.web.server import ASGIApp, WebServer

log = logging.getLogger(__name__)
_ENTRY_PROBLEM = "integration %s: %s"


PLUGIN_STOP_RESERVE = 5.0  # seconds of the stop window kept back from the plugin stop


class Mode(Enum):
    NORMAL = "normal"
    DIAGNOSE = "diagnose"


def entity_namer(
    registry: Registry, translator: Translator, language: str | Callable[[], str]
) -> Callable[[EntityRecord], str]:
    """The name of an entity for export plugins: the user's name, else the text of the
    description's name key in `language` (looked up in the namespace of the device's plugin,
    then as given), else the key. `language` may be a function: the language can change while the
    namer lives."""

    def name(record: EntityRecord) -> str:
        if record.overrides.name:
            return record.overrides.name
        description = record.description
        params = description.name_params_map
        try:
            plugin = registry.device(record.device_uid).integration
        except RegistryError:
            plugin = ""
        chosen = language() if callable(language) else language
        return description_text(translator, plugin, description.name, chosen, params)

    return name


def running_in_container(env: Mapping[str, str] = os.environ) -> bool:
    """The Docker image sets CONFLUXIUS_CONTAINER=1; no other value counts."""
    return env.get("CONFLUXIUS_CONTAINER") == "1"


def install_kind(env: Mapping[str, str] = os.environ) -> Literal["service", "container", "other"]:
    """How this platform was installed, so that the UI can name the right way to update."""
    if running_in_container(env):
        return "container"
    if env.get("INVOCATION_ID"):
        return "service"
    return "other"


def running_as_service() -> bool:
    """A service manager starts the platform again after a clean stop: systemd sets
    INVOCATION_ID for every unit it runs (`Restart=always` in the shipped unit), and the Docker
    image runs with `restart: unless-stopped`, which starts it again after any end it did not ask
    for. Started from the sources or a shell, a stop would only end the platform, so no restart
    button then."""
    return bool(os.environ.get("INVOCATION_ID")) or running_in_container()


class _AppHooks:
    """`LiveHooks` of the running app."""

    def __init__(self, app: App) -> None:
        self._app = app

    async def start(self, resource_id: str | None, integration_id: str) -> str:
        return await self._app.start_integration(resource_id, integration_id)

    async def stop(self, resource_id: str | None, integration_id: str) -> None:
        await self._app.stop_integration(resource_id, integration_id)

    def mark_applied(self, revision: int) -> None:
        self._app.mark_applied(revision)

    def forget_profile(self, integration_id: str) -> None:
        self._app.forget_profile(integration_id)

    async def forget_memory(self, integration_id: str) -> None:
        await self._app.forget_memory(integration_id)

    def running(self, integration_id: str) -> bool:
        plugins = self._app.instance_facts
        return plugins is not None and any(
            s.instance_id == integration_id for s in plugins.status()
        )

    def devices_of(self, integration_id: str) -> tuple[str, ...]:
        return self._app.owners.devices_of(integration_id)

    def device_keys(self, integration_id: str) -> tuple[str, ...]:
        plugins = self._app.instance_facts
        return () if plugins is None else plugins.device_keys_of(integration_id)

    def outputs_of(self, integration_id: str, device_key: str) -> Mapping[str, OutputKind]:
        plugins = self._app.instance_facts
        if plugins is None:
            return {}
        for uid in plugins.devices_of(integration_id):
            # a device that two instances registered counts for the one that owns it
            if (
                plugins.device_owner(uid) == integration_id
                and self._app.registry.device(uid).device_key == device_key
            ):
                return {point.output: point.kind for point in plugins.write_points(uid).values()}
        return {}

    def present_outputs(self, integration_id: str, device_key: str) -> frozenset[str] | None:
        return self._app.present_outputs(integration_id, device_key)

    def set_display(
        self, integration_id: str, device_display: Mapping[str, tuple[str, ...]]
    ) -> None:
        plugins = self._app.plugins
        if plugins is not None:
            plugins.set_display(integration_id, device_display)

    def is_export(self, plugin: str) -> bool:
        return self._app.plugin_facts.is_export(plugin)

    def broker_adapter(self, plugin: str) -> str | None:
        return self._app.plugin_facts.broker_adapter(plugin)

    def multicast_group(self, plugin: str) -> tuple[str, int] | None:
        return self._app.plugin_facts.multicast_group(plugin)

    def bluetooth_adapter(self, plugin: str) -> str | None:
        return self._app.plugin_facts.bluetooth_adapter(plugin)

    def known_devices(self) -> tuple[str, ...]:
        return tuple(device.uid for device in self._app.registry.devices())

    def set_export_selection(self, integration_id: str, selection: ExportSelection | None) -> None:
        # first the positions: what a value may not do any more must hold before the plugin
        # looks again
        if self._app.history_exports is not None:
            self._app.history_exports.set_selection(integration_id, selection)
        plugins = self._app.plugins
        if plugins is not None:
            plugins.set_export_selection(integration_id, selection)

    def resource_users(self, resource_id: str) -> tuple[str, ...] | None:
        return self._app.resource_users(resource_id)

    def resource_instances(self, resource_id: str) -> tuple[str, ...] | None:
        return self._app.resource_instances(resource_id)

    def export_delivery(self, integration_id: str, plugin: str) -> Mapping[str, object] | None:
        return self._app.export_delivery(integration_id, plugin)

    def export_entries(self) -> list[Mapping[str, object]]:
        return [
            entry
            for entry in self._app.integration_entries.values()
            if self._app.plugin_facts.is_export(entry["plugin"])
        ]

    def export_status(self, integration_id: str, plugin: str) -> Mapping[str, object]:
        return self._app.export_status(integration_id, plugin)

    def target_removed(self, integration_id: str) -> None:
        if self._app.history_exports is not None:
            self._app.history_exports.remove(integration_id)

    def orphan(self, device_uids: tuple[str, ...]) -> None:
        self._app.orphan_devices(device_uids)

    def rename(self, device_uids: tuple[str, ...], name: str) -> None:
        for uid in device_uids:
            self._app.registry.update_device(uid, name=name)


# for releases that are being withdrawn when the versions close without a deadline
WITHDRAW_STOP_SECONDS = 5.0


def _history_target(entry: Mapping, known: Mapping[str, Candidate]) -> TargetSpec | None:
    """What the history positions need of an integration entry; None if its plugin does not
    send from the history (or was not found)."""
    candidate = known.get(entry["plugin"])
    if candidate is None or candidate.manifest is None or not candidate.manifest.reads_history:
        return None
    return _target_spec(entry)


def _target_spec(entry: Mapping) -> TargetSpec:
    return TargetSpec(
        entry["plugin"],
        ExportSelection.from_entry(entry.get("export_selection")),
        _yaml_lists(entry.get("settings")),
    )


def _yaml_lists(settings: object) -> Selection | None:
    """`include` and `exclude` of an entry, if they have the shape the plugin API gives them
    (`SELECTION_SCHEMA`); None if there is nothing to filter by. The positions must know what
    these leave out: a value taken off such a list gets nothing from that time. They are read
    as the settings of the plugin are: a line left empty counts as if it were not there."""
    if not isinstance(settings, Mapping):
        return None
    lists = []
    for name in ("include", "exclude"):
        given, issues = validate(SELECTION_SCHEMA, settings.get(name))
        if issues:  # another plugin may give the name another meaning
            return None
        lists.append(given)
    selection = Selection.from_settings(*lists)
    return None if selection.include.empty and selection.exclude.empty else selection


def _control_at_start(config: Mapping | None, config_file: Path) -> ControlState:
    """The master switch and the releases as the configuration read at start has them;
    `config` None (no usable configuration): everything off."""
    if config is None:
        return ControlState()
    try:
        # unchecked, only to know which part comes from the file
        raw = load_yaml(config_file).data
        return ControlState.at_start(config, raw)
    # without knowing that, nothing is switched on
    except Exception as error:  # noqa: BLE001
        log.error("control_unreadable_at_start: %s", type(error).__name__)  # never its text
        return ControlState()


T = TypeVar("T")


class _Stored(Generic[T]):
    """An attribute of the app that lives in its storage, under the same name."""

    def __init__(self, read: Callable[[PlatformStorage], T]) -> None:
        self._read = read
        self._name = ""

    def __set_name__(self, _owner: type, name: str) -> None:
        self._name = name

    def __get__(self, app: App, _owner: type | None = None) -> T:
        return self._read(app.storage)

    def __set__(self, app: App, value: T) -> None:
        setattr(app.storage, self._name, value)


class App:
    registry = _Stored(lambda s: s.registry)
    sources = _Stored(lambda s: s.sources)
    states = _Stored(lambda s: s.states)
    database = _Stored(lambda s: s.database)
    history_store = _Stored(lambda s: s.history_store)
    history_writer = _Stored(lambda s: s.history_writer)
    history_cleaner = _Stored(lambda s: s.history_cleaner)
    history_keep_days = _Stored(lambda s: s.history_keep_days)
    history_exports = _Stored(lambda s: s.history_exports)
    never_recorded = _Stored(lambda s: s.never_recorded)
    statistics_store = _Stored(lambda s: s.statistics_store)
    statistics_service = _Stored(lambda s: s.statistics_service)
    closings = _Stored(lambda s: s.closings)
    series = _Stored(lambda s: s.series)
    series_failed = _Stored(lambda s: s.series_failed)
    commands = _Stored(lambda s: s.commands)
    config_versions = _Stored(lambda s: s.config_versions)

    def __init__(
        self,
        platform: PlatformServices,
        *,
        config_file: Path | None = None,
        clock: Clock | None = None,
        start_web: bool = True,
        only_instance: str | None = None,
        lent: Mapping[str, Session] | None = None,
    ) -> None:
        use_bundled_timezones()
        self.platform = platform
        # Probe (D23): only this integration entry and its resource are prepared and started.
        self._only_instance = only_instance
        self.instance_memory: InstanceMemory | None = None
        # Created in run(); read-only for AppStatus. Not in self.groups, which fixes the stop order.
        self.core_groups: dict[str, SupervisedGroup] = {}
        self.clock: Clock = clock or SystemClock()
        self.config_file = config_file or platform.config_dir / "confluxius.yaml"
        self.bus = EventBus()
        self.translator = Translator()
        self.lag = LoopLagMonitor()
        self.mode: Mode | None = None
        self.issues: list[ConfigIssue] = []
        self.settings: dict = default_settings()
        self.groups: dict[str, SupervisedGroup] = {}
        self.plugins: PluginHost | None = None
        self.plugin_facts = PluginFacts(lambda: self.plugins)
        self.scheduler: Scheduler | None = None
        self.time_watch: TimeWatch | None = None  # whether the wall clock can be trusted
        self.load_monitor: LoadMonitor | None = None
        # the configuration entries of the instances the platform runs, by id
        self.integration_entries: dict[str, dict] = {}
        self.checks = PlatformChecks(
            self.clock,
            registry=lambda: self.registry,
            plugins=lambda: self.instance_facts,
            entries=lambda: self.integration_entries,
            is_export=self.plugin_facts.is_export,
        )
        self._location: dict = {}
        self.sun_calendar: SunCalendar | None = None  # with a complete location
        self._connections = PlatformConnections(
            self.clock,
            self.bus,
            place=lambda: self._location,
            calendar=lambda: self.sun_calendar,
            lent=lent or {},  # the sessions of a running platform a probe borrows, by resource
        )
        self._moves: set[asyncio.Task] = set()  # plugins taking over a new location
        self.log_ring: RingBufferHandler | None = None
        self.catalog: Catalog = default_catalog()
        self.storage = PlatformStorage(
            self.clock,
            self.bus,
            self.catalog,
            platform.data_dir,
            settings=lambda: self.settings,
            zone=self.user_zone,
            calendar=self.balance_calendar,
            owner=self._owner_of,
        )
        self.owners = DeviceOwners(lambda: self.registry, lambda: self.instance_facts)
        self._web = PlatformWeb(
            platform,
            self.clock,
            self.bus,
            self.config_file,
            lambda: self.settings,
            wanted=start_web,
        )
        self.loaded_revision: int | None = None  # the version read_config loaded
        # the one service that changes devices on top of them, built when first asked for
        self._integrations: IntegrationService | None = None
        self._backups: PlatformBackup | None = None  # None in diagnose mode
        self.restore: RestoreService | None = None  # the restore of the first setup
        self._control_bridge: StateBridge | None = None  # states to the command core (8b1)
        self.automation_messenger: AutomationMessenger | None = None
        self.automation: AutomationEngine | None = None  # the rules (automations 2a)
        self.automation_rules_from_yaml = False  # the section stands in the file
        self.notifications: NotificationRuntime | None = None  # tells about silent devices
        # the master switch and the releases; everything off until a configuration was read
        self.control = ControlState()
        self.outdated_releases: list[OutputId] = []  # releases from before the regrouping
        # the outputs by (instance id, device key), as the last discovery showed them
        self._reported_outputs: dict[tuple[str, str], frozenset[str]] = {}
        self._active_source: ActiveSource | None = None
        self._stop: asyncio.Event | None = None
        self._probe_resources: asyncio.Task[None] | None = None
        self._started: float | None = None

    def sun_today(self) -> tuple[str | None, str | None]:
        """Sunrise and sunset of today at the configured place, as local times with their
        offset to the minute; None for each that there is not (no place, polar day or night)."""
        calendar = self.sun_calendar
        if calendar is None:
            return None, None
        zone = calendar.zone
        times = calendar.times(self.clock.utc_now().astimezone(zone).date())

        def local(moment: datetime | None) -> str | None:
            return None if moment is None else moment.astimezone(zone).isoformat(timespec="minutes")

        return local(times.sunrise), local(times.sunset)

    def uptime(self) -> float:
        """Seconds since `run()` started; 0.0 before that."""
        if self._started is None:
            return 0.0
        return self.clock.monotonic() - self._started

    def request_stop(self) -> None:
        if self._stop is not None:
            self._stop.set()

    def read_config(self, *, log_source: bool = True) -> ConfigResult:
        """Load and validate the configuration; settings and issues are kept on the app.
        `log_source` False defers the message about where the active version came from to
        log_active_source(), for run() which sets up logging only afterwards."""
        self.translator.load_namespace("core", CORE_LOCALES)
        secrets_file = self.config_file.parent / SECRETS_FILE
        source = active_version(self.platform.data_dir)
        self._active_source = source
        self.loaded_revision = source.document.revision if source.document else None
        result = load_config(
            self.config_file,
            secrets_file,
            cross_checks=CORE_CROSS_CHECKS,
            version=source.document,
        )
        if result.ok:
            self.settings = result.config
        self.outdated_releases = []
        if source.source == "backup":
            # a version from the backup brings its switch and releases only by a user's hand
            self.control = ControlState()
        else:
            self.control = _control_at_start(result.config if result.ok else None, self.config_file)
            self.outdated_releases = self.control.outdated
        self.issues = result.issues
        if log_source:  # last: the warning about outdated releases needs the list found above
            self.log_active_source()
        return result

    def log_active_source(self) -> None:
        """Warn when the active version came from a backup or was lost."""
        for instance, device_key, output in self.outdated_releases:
            log.warning(
                "output_release_outdated: instance %s device %s output %s",
                instance,
                device_key,
                output,
            )
        source = self._active_source
        if source is None:
            return
        if source.source == "backup":
            log.warning(
                "configuration version %d taken from backup; config.db is missing or unreadable"
                " (config_versions_from_backup)",
                source.document.revision,
            )
            log.warning(
                "control starts off, its releases are not taken from a backup"
                " (control_off_from_backup)"
            )
        elif source.source == "lost":
            log.error(
                "configuration versions are unreadable and there is no backup; starting with"
                " the YAML file only (config_versions_lost)"
            )

    async def start_probe(self, result: ConfigResult, series_dir: Path | None = None) -> None:
        """Prepare the plugin host for the one instance of `only_instance` and open its resource.

        Neither the scheduler nor the host is run: the caller starts `self.plugins.run()` and
        reads the jobs from `self.scheduler`. Nothing is stored in the data directory; with
        `series_dir` (a throwaway directory of the caller) a service can publish its series
        there, so that its round runs as it does in operation."""
        if series_dir is not None:
            await self.storage.open_series(series_dir)
        self._prepare_plugins(result)
        if self.resources is not None and self.resources.info():
            await self.resources.open_all()
            # the read loops of stream resources (a meter's bytes) run during the probe
            self._probe_resources = asyncio.create_task(
                self.resources.run(), name="probe-resources"
            )

    async def stop_probe(self) -> None:
        """Stop the plugin and close the resource of a probe; bounded by the stop window."""
        deadline = self.clock.monotonic() + self.settings["lifecycle"]["stop_timeout_seconds"]
        try:
            await self._stop_plugins(deadline)
        finally:
            runner, self._probe_resources = self._probe_resources, None
            try:
                if runner is not None:
                    runner.cancel()
                    await asyncio.gather(runner, return_exceptions=True)
            finally:
                try:
                    await self._connections.close(deadline)
                finally:
                    await self.storage.close_series(deadline)

    def _prepare_run(self) -> ConfigResult:
        """The start of `run` before the groups: stop handler, data directory, configuration,
        logging and the access to the secrets file."""
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(loop_exception_handler)
        self.platform.install_stop_handler(loop, self.request_stop)
        self.platform.data_dir.mkdir(parents=True, exist_ok=True)
        result = self.read_config(log_source=False)
        secrets_file = self.config_file.parent / SECRETS_FILE
        self.log_ring = configure_logging(
            level=self.settings["logging"]["level"],
            ring_buffer_size=self.settings["logging"]["ring_buffer_size"],
            log_file=self.platform.log_file(),
        )
        self.log_active_source()
        if secrets_file.exists():
            try:
                self.platform.protect_secret_file(secrets_file)
            except OSError as error:
                log.warning("cannot restrict access to %s: %s", secrets_file, type(error).__name__)
        return result

    def _choose_mode(self, guard: RestartGuard) -> None:
        self.mode = Mode.NORMAL
        if self.issues:
            self.mode = Mode.DIAGNOSE
            for issue in self.issues:
                log.error("configuration: %s", issue.render(self.translator, "en"))
        elif guard.diagnose_required(self.clock.utc_now().timestamp()):
            self.mode = Mode.DIAGNOSE
            log.error("repeated event loop stalls; starting in diagnose mode without plugins")

    async def _open_and_prepare(self, result: ConfigResult) -> SupervisedGroup | None:
        """Open the storage and prepare the plugins (normal mode only). A failure of the
        preparation drops to diagnose mode. Returns the group the plugin host runs in."""
        if self.mode is not Mode.NORMAL:
            return None
        await self._open_storage()
        plugin_group = SupervisedGroup("plugin-host", self.bus)
        try:
            self._prepare_plugins(result)
        except Exception as error:  # noqa: BLE001 - e.g. RecursionError from a profile
            log.error(
                "cannot prepare plugins: %s; starting in diagnose mode",
                type(error).__name__,
            )
            self.plugins = None
            self.scheduler = None
            self._connections.forget()
            if self.database is not None:
                await self._fall_back_to_diagnose()
            self.mode = Mode.DIAGNOSE
            return None
        return plugin_group

    def _set_load_estimator(self) -> None:
        if (
            self.config_versions is not None
            and self.scheduler is not None
            and self.load_monitor is not None
        ):
            self.config_versions.set_estimator(
                SchedulerLoadEstimator(
                    self.scheduler,
                    self.load_monitor,
                    default_interval=self.settings["scheduler"]["default_interval_seconds"],
                )
            )

    def _state_factories(self) -> list:
        """The tasks of the state group: states, sources, history, statistics and the services
        that need the state store."""
        factories = [
            self.states.run,
            self.sources.run,
            self.storage.save_states_periodically,
            self.checks.export_selections,
        ]
        if self.history_writer is not None and self.history_cleaner is not None:
            factories += [
                self.history_writer.read,
                self.history_writer.flush_periodically,
                self.history_cleaner.run,
            ]
        if self.statistics_service is not None:
            factories += [
                self.statistics_service.read,
                self.statistics_service.flush_periodically,
                self.checks.balance,
            ]
            if self.closings is not None:
                factories.append(self.closings.run)
        if self.series is not None:
            factories.append(self.series.run)
        if self.commands is not None and self.commands.available:
            factories.append(self.commands.run)
            if self._control_bridge is not None:
                factories.append(self._control_bridge.run)
            if self.automation is not None:
                factories.append(self.automation.run)
        if self.backup is not None:
            factories.append(self.backup.run)
        return factories

    async def _start_plugin_groups(
        self, plugin_group: SupervisedGroup, plugins: PluginHost
    ) -> None:
        """Open the resources, then start their loop, the scheduler and the plugin host."""
        if self.resources is not None:
            # open first (bounded): a plugin's first transaction must not meet a
            # resource that is not yet open. The loop runs without any resource too:
            # one that is added later (the device wizard) needs its read loop
            await self.resources.open_all()
            resource_group = SupervisedGroup("resources", self.bus)
            resource_group.start(self.resources.run)
            self.groups["resources"] = resource_group
        if self.scheduler is not None:
            scheduler_group = SupervisedGroup("scheduler", self.bus)
            if self.time_watch is not None:
                scheduler_group.start(self.scheduler.run, self.time_watch.run)
            else:
                scheduler_group.start(self.scheduler.run)
            self.groups["scheduler"] = scheduler_group
        plugin_group.start(plugins.run)
        self.groups["plugin-host"] = plugin_group

    async def _shut_down(
        self,
        heartbeat: HeartbeatThread,
        state_group: SupervisedGroup,
        system: SupervisedGroup,
        monitor: SupervisedGroup,
    ) -> None:
        log.info("platform stopping")
        self.platform.notify_stopping()
        self.bus.publish(PlatformStopping())
        if self.notifications is not None:
            self.notifications.freeze()
        heartbeat.stop()
        window = self.settings["lifecycle"]["stop_timeout_seconds"]
        deadline = self.clock.monotonic() + window
        # Hung plugin code may use up its share, but not the time that saving the states
        # and closing the database need.
        reserve = min(PLUGIN_STOP_RESERVE, 0.25 * window)
        await self._web.stop()
        await self._close_restore(deadline - reserve / 2)
        await self._web.close_auth(deadline)
        await self._stop_plugins(deadline - reserve)
        await self._stop_scheduler(deadline - reserve)
        # the storage keeps at least half of the reserve, whatever a transport does
        await self._connections.close(deadline - reserve / 2)
        others = [group for name, group in self.groups.items() if name != "web"]
        await self._stop_groups([*reversed(others), state_group], deadline)
        if self._backups is not None:
            await self._backups.close(deadline - reserve / 2)
        await self._close_storage(deadline)
        await self._stop_groups([system, monitor], deadline)
        reset_logging()

    async def _apply_restore(self) -> Outcome | None:
        if self._only_instance is not None:  # a probe
            return None
        return await apply_confirmed_restore(self.platform, self.config_file, self.clock)

    @property
    def instance_facts(self) -> InstanceFacts | None:
        """Answers about the plugin instances; None while there is no plugin host."""
        return None if self.plugins is None else self.plugins.facts

    def _owner_of(self, device_uid: str) -> str | None:
        facts = self.instance_facts
        return None if facts is None else facts.device_owner(device_uid)

    async def run(self) -> int:
        self._stop = asyncio.Event()
        self._started = self.clock.monotonic()
        restored = await self._apply_restore()
        result = self._prepare_run()
        if restored is not None:  # said only now: the log is set up from the restored files
            if restored.ok:
                log.warning("restore applied: the data comes from a backup")
            else:
                log.error("restore failed: %s", restored.problem)

        guard = RestartGuard(self.platform.data_dir / "watchdog.json")
        self._choose_mode(guard)

        # The loop monitor runs alone: nothing else may stop it, or the heartbeat
        # thread would take a healthy loop for a blocked one.
        monitor = SupervisedGroup("loop-monitor", self.bus)
        system = SupervisedGroup("system", self.bus)
        state_group = SupervisedGroup("state", self.bus)
        self.core_groups = {"loop-monitor": monitor, "system": system, "state": state_group}
        heartbeat = HeartbeatThread(
            self.lag,
            notify_alive=self.platform.notify_alive,
            on_stall=exit_on_stall(guard),
            stall_after=self.settings["watchdog"]["stall_seconds"],
        )
        try:
            self._web.preload()  # before anything is connected that waits for an answer
            plugin_group = await self._open_and_prepare(result)
            self._set_load_estimator()
            monitor.start(self.lag.run)
            system.start(self._write_metrics)
            if self.storage.state_store is not None:
                state_group.start(*self._state_factories())
            if plugin_group is not None and self.plugins is not None:
                await self._start_plugin_groups(plugin_group, self.plugins)
                self._start_notifications(self.plugins)
            await self._web.open_auth(self._backups, log_code=running_in_container())
            self._build_restore()
            self._start_web()
            heartbeat.start()
            self.bus.publish(PlatformStarted(mode=self.mode.value))
            self.platform.notify_ready()
            log.info("platform ready (mode=%s)", self.mode.value)
            await self._stop.wait()
        finally:
            await self._shut_down(heartbeat, state_group, system, monitor)
        return 0

    async def _database_size(self) -> tuple[int, int] | None:
        """The bytes in use of the database and the limit of the history (0: none); None while
        there is no history to measure it with."""
        store = self.history_store
        if store is None:
            return None
        limit = HistorySettings.from_settings(self.settings["storage"]["history"]).max_database_mb
        return await store.used_bytes(), limit * 1024 * 1024

    def _job_services(
        self, port: int
    ) -> tuple[SystemToolsService, SetupService, SubmissionService]:
        """The services that open a port or ask a device on request: listening, the connection
        test and the capture for a missing device. Only one of them works at a time."""
        from confluxius.setup_service import SetupService
        from confluxius.submission_service import SubmissionService
        from confluxius.system_tools import SystemToolsService

        # each `blocked` is only called once all three exist
        tools = SystemToolsService(
            self._connections.serial_devices,
            self.clock,
            blocked=lambda: setup.testing or submission.capturing,
            adapter_of=self._connections.adapter_of,
        )
        setup = SetupService(
            candidates=lambda: self.plugins.candidates() if self.plugins else [],
            ports=tools.ports,
            settings=lambda: self.settings,
            clock=self.clock,
            platform=self.platform,
            translator=self.translator,
            listening=lambda: tools.running or submission.capturing,
            own_ports=lambda: {port},
            resources=lambda: list(self._connections.entries.values()),
            broker=lambda name, wanted: self.adapters[name].broker(name, wanted),
            server=self._connections.probe_server,
        )
        setup.dial_broker = self._dial_broker_of
        setup.lend = self._connections.lendable
        setup.configured = lambda: list(self.integration_entries.values())
        submission = SubmissionService(
            tools.ports,
            self.clock,
            version=__version__,
            blocked=lambda: setup.testing or tools.running,
            own_ports=lambda: {port},
        )
        return tools, setup, submission

    def _start_web(self) -> None:
        """Start the status API and, with it, the daily look for a newer release."""
        updates = self._update_checker()
        group = self._web.start(lambda listening: self._web_app(listening, updates))
        if group is None:
            return
        self.groups["web"] = group
        if updates.enabled:
            checking = SupervisedGroup("update-check", self.bus)
            checking.start(updates.run)
            self.groups["update-check"] = checking

    def _web_app(self, listening: Listening, updates: UpdateChecker) -> ASGIApp:
        """What the status API offers; `PlatformWeb.preload` has loaded what is imported here."""
        from confluxius.system_metrics import SystemMetrics
        from confluxius.web.api import create_app
        from confluxius.web.stream import StreamLimiter

        section = self.settings["web"]
        settings = AuthSettings.from_settings(self.settings["auth"], section)
        tools, setup, submission = self._job_services(section["port"])
        integrations = self._integration_service()
        groups = self._battery_groups()
        return create_app(
            AppStatus(self),
            self.translator,
            streams=StreamLimiter(section["max_streams"]),
            auth=self.auth,
            allowed_hosts=settings.allowed_hosts,
            network_bind=listening.network,
            setup_mode=listening.setup_mode,
            commands=self.commands,
            system=tools,
            metrics=SystemMetrics(
                lambda: self.platform.data_dir,
                self.uptime,
                database=self._database_size,
                sun=self.sun_today,
            ),
            geocoder=Geocoder(self.clock, __version__),
            updates=updates,
            setup=setup,
            submission=submission,
            integration_api=integrations,
            outputs=self._outputs_service(),
            control=None if integrations is None else integrations.releases,
            control_state=self.control,
            automations=self._automation_service(),
            notifications=self._notification_service(),
            editor=self._editor_service(),
            battery_groups=groups,
            storages=self._storages(groups),
            calendar=self._days(),
            restart=self.request_stop,
            restart_available=running_as_service,
            install_kind=install_kind,
            series=self.series,
            config=self._master_data(),
            backups=self._backup_admin(),
            restore=self.restore,
            language=lambda: str(self.settings["language"]),
        )

    def _update_checker(self) -> UpdateChecker:
        """The daily look for a newer release; it does not run in diagnose mode."""
        section = self.settings["updates"]
        return UpdateChecker(
            self.clock,
            __version__,
            section["repository"],
            section["check"] and self.mode is Mode.NORMAL,
        )

    def _automation_service(self) -> AutomationService | None:
        """The service behind the automation routes; None while there are no versions."""
        sections = self._integration_service()
        if sections is None or self.automation is None:
            return None
        engine = self.automation
        messenger = self.automation_messenger
        return AutomationService(
            sections,
            engine.status,
            lambda: self.automation_rules_from_yaml,
            lambda: list(self.settings["automations"]),
            targets=None
            if messenger is None
            else lambda: {
                "notify_available": messenger.notify_available(),
                "brokers": messenger.brokers(),
            },
        )

    def _notification_service(self) -> NotificationService | None:
        """The service behind the page "notifications"; None in diagnose mode and while there
        are no versions."""
        sections = self._integration_service()
        if sections is None or self.notifications is None:
            return None
        owned = NOTIFICATIONS in self._yaml_sections()  # read once: the page asks every 5 s
        return NotificationService(
            sections,
            self.notifications,
            ChannelSender.for_version(__version__),
            clock=self.clock,
            yaml_owned=lambda: owned,
            entries=lambda: self.integration_entries,
            location_set=lambda: self.sun_calendar is not None,
            language=lambda: str(self.settings["language"]),
            translator=self.translator,
        )

    def _integration_service(self) -> IntegrationService | None:
        """The service that adds a device while running; None while there are no versions.
        All callers share it: its lock keeps one change from running into another."""
        versions = self.config_versions
        if versions is None:
            return None
        if self._integrations is None:
            self._integrations = self._new_integration_service(versions)
        return self._integrations

    @cached_property
    def _secret_store(self) -> SecretStore:
        """One for all who write secrets: its lock keeps their changes apart."""
        return SecretStore(
            self.config_file.parent / SECRETS_FILE, self.platform.protect_secret_file
        )

    def _new_integration_service(self, versions: ConfigVersions) -> IntegrationService:
        service = IntegrationService(
            versions,
            hooks=self.live_hooks(),
            settings=lambda: self.settings,
            translator=self.translator,
            secrets=self._secret_store,
            secret_settings=self.plugin_facts.secret_settings,
            settings_schema=self.plugin_facts.settings_schema,
            reviewer=self._review_settings,
            export_attachment=self.plugin_facts.export_attachment,
            control=self.control,
        )
        service.configured = lambda: list(self.integration_entries.values())
        return service

    def _outputs_service(self) -> OutputsService:
        """The list of outputs. Without versions nothing in it is editable."""

        async def editable() -> set[str]:
            service = self._integration_service()
            return set() if service is None else await service.editable_ids()

        return OutputsService(
            control=self.control,
            registry=self.registry,
            host=lambda: self.instance_facts,
            plugin_of=lambda instance: self.integration_entries.get(instance, {}).get("plugin"),
            editable=editable,
        )

    def _editor_service(self) -> EditorService | None:
        """What the editor of computed values asks; None while there are no versions."""
        service = self._integration_service()
        if service is None:
            return None

        def plugin_of(instance_id: str) -> str | None:
            facts = self.instance_facts
            status = [] if facts is None else facts.status()
            return next((s.plugin_id for s in status if s.instance_id == instance_id), None)

        return EditorService(
            catalog=self.registry.catalog,
            translator=self.translator,
            reviewer=self._reviewer,
            saved=service.saved,
            plugin_of=plugin_of,
        )

    def _battery_groups(self) -> BatteryGroups:
        def described(instance: str) -> Mapping[str, Any]:
            facts = self.instance_facts
            return {} if facts is None else facts.describe(instance)

        return BatteryGroups(
            registry=self.registry,
            states=self.states,
            describe=described,
            entry=lambda instance: self.integration_entries.get(instance),
            entity_name=lambda record, language: entity_namer(
                self.registry, self.translator, language
            )(record),
        )

    def _storages(self, groups: BatteryGroups) -> BatteryStorages:
        def role_source(record: EntityRecord) -> str:
            facts = self.instance_facts
            return "profile" if facts is None else facts.role_source(record)

        return BatteryStorages(
            registry=self.registry,
            groups=groups,
            role_source=role_source,
            history=self._days(),
        )

    def _days(self) -> ChargeHistory:
        """The days at the place of the plant, and the state of charge over one of them."""
        return ChargeHistory(
            history=lambda: self.history_store,
            statistics=lambda: self.statistics_store,
            clock=self.clock,
            zone=self.user_zone,
        )

    def _reviewer(self) -> Reviewer | None:
        """The review of computed values; None while there is no plugin host."""
        host = self.plugins
        if host is None:
            return None
        return Reviewer(
            self.registry,
            self.states,
            lambda: host.source_graph,
            self.translator,
            lambda: str(self.settings.get("language", "en")),
        )

    def _review_settings(
        self, plugin: str, instance_id: str, settings: Mapping, stored: Mapping | None
    ) -> Checked | None:
        reviewer = self._reviewer() if plugin == COMPUTED else None
        return None if reviewer is None else reviewer.review(instance_id, settings, stored)

    @property
    def resources(self) -> ResourceManager | None:
        return self._connections.manager

    @property
    def adapters(self) -> Mapping[str, ProtocolAdapter]:
        return self._connections.adapters

    @property
    def resource_kinds(self) -> Mapping[str, str]:
        """Configured resource id -> its kind."""
        return self._connections.kinds

    def link_facts(self, integration_id: str) -> dict[str, Any] | None:
        """How the device of an integration is reached (core.endpoints.link_facts); None: it has
        no connection."""
        entry = self.integration_entries.get(integration_id) or {}
        connection = entry.get("connection") or {}
        return self._connections.link_facts(
            connection.get("resource") or "", connection.get("address")
        )

    def resource_users(self, resource_id: str) -> tuple[str, ...] | None:
        """The plugins of the running instances on a resource; None: it is not running."""
        if resource_id not in self._connections.entries:
            return None
        return tuple(
            str(entry.get("plugin"))
            for entry in self.integration_entries.values()
            if (entry.get("connection") or {}).get("resource") == resource_id
        )

    def resource_instances(self, resource_id: str) -> tuple[str, ...] | None:
        """The ids of the running instances on a resource; None: it is not running."""
        if resource_id not in self._connections.entries:
            return None
        return tuple(
            instance
            for instance, entry in self.integration_entries.items()
            if (entry.get("connection") or {}).get("resource") == resource_id
        )

    def _dial_broker_of(self, integration_id: str) -> tuple[Transport, BrokerProtocol, bool] | None:
        """A new, unopened connection to the broker of a running instance that reads one,
        and whether it logs in; None for any other instance. Its own connection, because a
        further filter on the running one would make the broker repeat retained messages to
        the device, as if it had just said them."""
        entry = self.integration_entries.get(integration_id)
        if not entry or self.resources is None:
            return None
        plugin = str(entry.get("plugin"))
        if (
            self.plugin_facts.broker_adapter(plugin) is None
            or self.plugin_facts.export_attachment(plugin) is not None
        ):
            return None
        return self._connections.dial_broker(resource_of(entry))

    def _yaml_sections(self) -> frozenset[str]:
        """The sections of the YAML file: they cannot be changed from the web UI."""
        try:
            data = load_yaml(self.config_file).data
        except Exception:  # noqa: BLE001 - a broken file owns nothing it can show
            return frozenset()
        # the language in the file is only the value to start with
        return owned_sections(data) - {"language"}

    def _backup_admin(self) -> BackupAdmin | None:
        """The service of the backup page; None while there is no backup (diagnose mode)."""
        if self._backups is None or self.auth is None:
            return None
        return self._backups.admin(
            versions=self.config_versions,
            secrets=self._secret_store,
            yaml_sections=self._yaml_sections,
            user_name=self.auth.user_name,
        )

    def _master_data(self) -> MasterDataService | None:
        """The master data service of the web UI; None while there are no configuration versions."""
        versions = self.config_versions
        if versions is None:
            return None

        return MasterDataService(
            versions,
            settings=lambda: self.settings,
            yaml_sections=self._yaml_sections,
            translator=self.translator,
            apply=self.apply_master,
        )

    def _build_restore(self) -> None:
        """The restore of the first setup; only with a login that can say whether the setup
        code is the right one."""
        if self.auth is None or not self.auth.available:
            return
        self.restore = RestoreService(
            data_dir=self.platform.data_dir, clock=self.clock, version=__version__
        )
        self.auth.setup_blocked = self.restore.is_confirmed
        self.auth.setup_done = self.restore.setup_done

    async def _close_restore(self, deadline: float) -> None:
        """End a check under way; what was confirmed stays for the next start."""
        if self.restore is not None:
            await self.restore.close(deadline - self.clock.monotonic())

    def _prepare_plugins(self, result: ConfigResult) -> None:
        """Find, check and import plugins and hand the configured instances to the host."""
        config = result.config
        assert config is not None
        section = config["plugins"]
        roots = [BUILTIN_ROOT]
        for entry in section["search_paths"]:
            path = Path(entry)
            roots.append(path if path.is_absolute() else self.platform.config_dir / path)
        candidates = find_plugins(roots)
        check_plugins(candidates, Environment.current())
        load_plugins(
            candidates,
            self.translator,
            self.catalog,
            allow_unverified=True,  # they load and read; they never write
        )
        self._log_plugin_problems(candidates)
        known: dict[str, Candidate] = {}
        for candidate in candidates:  # the first candidate of an id is the one the host uses
            if candidate.manifest is not None:
                known.setdefault(candidate.manifest.id, candidate)
        integrations = list(enumerate(config["integrations"]))
        resources = config["resources"]
        if self._only_instance is not None:
            integrations = [(i, e) for i, e in integrations if e["id"] == self._only_instance]
            wanted = {e["connection"]["resource"] for _, e in integrations}
            resources = [r for r in resources if r["id"] in wanted]
        self._configure_history_exports(config["integrations"], known)
        self._location = config["location"]
        self.sun_calendar = _sun_calendar(self._location)
        self._connections.prepare(resources, candidates)
        self.load_monitor = LoadMonitor(self._connections.info)
        self.time_watch = TimeWatch(
            self.clock,
            grace_seconds=config["scheduler"]["time_sync_grace_seconds"],
            container=running_in_container(),
        )
        self.scheduler = Scheduler(
            self.clock,
            calendar=self.sun_calendar,
            zone=_user_zone(self._location),
            state_of=self.states.get,
            time=self.time_watch,
            load=self.load_monitor,
        )
        entity_name = entity_namer(
            self.registry, self.translator, lambda: str(self.settings["language"])
        )
        host = PluginHost(
            scheduler=self.scheduler,
            entity_name=entity_name,
            series=self.series,
            history_exports=self.history_exports,
            # a probe changes nothing
            on_outputs=self._on_outputs if self._only_instance is None else None,
            memory=self._loaded_memory() if self._only_instance is None else None,
            clock=self.clock,
            bus=self.bus,
            registry=self.registry,
            states=self.states,
            sources=self.sources,
            settings=HostSettings(
                setup_timeout=section["setup_timeout_seconds"],
                stop_timeout=section["stop_timeout_seconds"],
                retry_initial=section["retry_initial_seconds"],
                retry_max=section["retry_max_seconds"],
                retry_attempts=section["retry_attempts"],
                stable_after=section["stable_seconds"],
                default_interval=config["scheduler"]["default_interval_seconds"],
                location=_site_location(self._location),
                skip_confirmation=section["allow_unverified_profiles"],
            ),
        )
        readers = self._connections.reader_addressing()
        instances = [self._instance_config(i, entry, known, readers) for i, entry in integrations]
        host.prepare(candidates, instances)
        self._log_instance_issues(host, instances, result)
        self.integration_entries = {entry["id"]: entry for _, entry in integrations}
        self.plugins = host
        self._connect_control(host)

    def _log_plugin_problems(self, candidates: list[Candidate]) -> None:
        for candidate in candidates:
            for problem in candidate.problems:
                log.error("plugin: %s", problem.render(self.translator, "en"))
            for problem in candidate.warnings:
                log.warning("plugin: %s", problem.render(self.translator, "en"))

    def _log_instance_issues(self, host: PluginHost, instances: list, result: ConfigResult) -> None:
        """Log what the host found wrong with the prepared instances, with the place in the
        configuration."""
        for status in host.facts.status():
            for issue in status.entry_issues:
                log.error(
                    _ENTRY_PROBLEM,
                    status.instance_id,
                    result.locate(issue).render(self.translator, "en"),
                )
            for issue in status.issues:
                index = next(c.path[1] for c in instances if c.id == status.instance_id)
                located = result.locate(
                    Issue(
                        ("integrations", index, "settings", *issue.path), issue.code, issue.params
                    )
                )
                log.error(_ENTRY_PROBLEM, status.instance_id, located.render(self.translator, "en"))

    def _configure_history_exports(self, entries: list[dict], known: dict[str, Candidate]) -> None:
        """Tell the history positions which targets there are, before any plugin starts."""
        if self.history_exports is None or self._only_instance is not None:
            return
        targets, missing = {}, {}
        for entry in entries:
            spec = _history_target(entry, known)
            if spec is not None:  # also a switched off one: it keeps its position
                targets[entry["id"]] = spec
            elif entry["plugin"] not in known:
                missing[entry["id"]] = _target_spec(entry)
        # a configuration from a backup, or after a loss, can lack targets of the platform
        source = self._active_source
        forget = source is not None and source.source in ("database", "none")
        try:
            self.history_exports.configure(targets, missing, forget)
        except Exception as error:  # noqa: BLE001
            # only these targets stop, not the platform
            log.error("history export positions cannot be set up: %s", type(error).__name__)
            self.history_exports = None

    def _instance_config(
        self, index: int, entry: dict, known: dict[str, Candidate], readers: dict[str, str]
    ) -> InstanceConfig:
        candidate = known.get(entry["plugin"])
        own = self._device_profile(entry, known)
        # what is wrong with the entry whatever its file says
        plain = self._profile_issues(index, entry, known, readers)
        profile = None if own is None else own.profile
        if profile is not None and candidate is not None:  # what this entry sees of its plugin
            profiles = list(instance_profiles(profile, candidate.profiles))
            known = {**known, entry["plugin"]: replace(candidate, profiles=profiles)}
        problem = None
        if own is not None and own.problem is not None:
            problem = device_profiles.problem_of(entry["plugin"], own.problem)
            if entry["enabled"]:
                log.error(
                    _ENTRY_PROBLEM,
                    entry["id"],
                    problem.render(self.translator, "en"),
                )
        issues = self._profile_issues(index, entry, known, readers)
        if problem is None and profile is not None and issues and not plain:
            # the file was changed in a way the entry no longer fits
            found = device_profiles.misfit(own.path, issues[0].code)
            problem = device_profiles.problem_of(entry["plugin"], found)
            log.error(_ENTRY_PROBLEM, entry["id"], problem.render(self.translator, "en"))
        return InstanceConfig(
            device_profile=profile,
            profile_modified=own is not None and own.modified,
            profile_newer=own is not None and own.newer,
            profile_file="" if own is None else f"{device_profiles.PROFILE_DIR}/{own.path.name}",
            profile_problem=problem,
            id=entry["id"],
            plugin=entry["plugin"],
            enabled=entry["enabled"],
            settings=entry["settings"],
            title=entry.get("title", ""),
            path=("integrations", index),
            connection=self._connections.connection_for(entry, known),
            profile=entry["profile"],
            variant=entry["variant"],
            profile_check=parse_record(entry.get("profile_check")),
            entry_issues=issues,
            **instance_schedules(entry),
            **instance_roles(entry),
            **instance_display(entry),
            export_selection=ExportSelection.from_entry(entry.get("export_selection")),
            night=self._night_mode(entry),
        )

    def _connect_control(self, host: PluginHost) -> None:
        """Give the command core its write points, its executor and the state bridge,
        whenever it runs, also while control is off: the source and the executor read
        `self.control` at every check, so switching on needs no restart. Never in a probe:
        there is no command core."""
        if self.mode is not Mode.NORMAL:
            return
        if self.settings["control"]["devices"]:
            log.warning(
                "control_devices_obsolete: control.devices releases nothing any more;"
                " each output has to be allowed with its device"
            )
        manager = self.commands
        if manager is None or not manager.available:
            return
        manager.connect(
            HostWritePoints(self.registry, host.facts, self.control),
            HostExecutor(self.registry, host.facts, self.control),
            current_value=StateReader(self.states, self.registry, self.clock.utc_now()),
            control_status=self.control.summary,
            entity_type=self._entity_type,
        )
        self._control_bridge = StateBridge(self.bus, self.registry, manager)
        self._build_automation(host, manager)

    def _build_automation(self, host: PluginHost, manager: CommandManager) -> None:
        """The engine of the automations, with the rules of the configuration read at start.
        It runs with the command core; whether it may switch is decided there, at every
        command."""
        try:
            data = load_yaml(self.config_file).data
            self.automation_rules_from_yaml = isinstance(data, dict) and "automations" in data
        except Exception:  # noqa: BLE001 - a broken file owns nothing
            self.automation_rules_from_yaml = False
        self.automation_messenger = AutomationMessenger(
            self.registry,
            self._notification_settings,
            ChannelSender.for_version(__version__),
            lambda: self.resources,
        )
        self.automation = AutomationEngine(
            clock=self.clock,
            bus=self.bus,
            readings=StateReadings(self.states, self.registry),
            resolver=OutputResolver(self.registry, host.facts),
            submitter=CommandSubmitter(manager),
            calendar=lambda: self.sun_calendar,
            zone=lambda: _user_zone(self._location) or UTC,
            control_active=lambda: self.control.active,
            night=self._is_night,
            messenger=self.automation_messenger,
            time=self.time_watch,
        )
        self._load_automations(self.settings["automations"])

    def _load_automations(self, raw: object) -> None:
        """Hand the rules to the engine; a rule that is not valid is left out."""
        if self.automation is None:
            return
        rules, issues = parse_rules(raw)
        if issues:
            log.warning("automations: %d problems; the rules concerned are left out", len(issues))
        if uses_local_time(rules) and _user_zone(self._location) is None:
            log.warning("automations: times of day run in UTC; set location.timezone")
        self.automation.load(rules)

    def _apply_automations(self, content: Mapping[str, object]) -> None:
        """A version was activated: its rules replace the running ones without a restart,
        unless the file holds the section (it wins; the API refuses to change it)."""
        if self.automation_rules_from_yaml:
            return
        self._load_automations(content.get("automations"))

    def _notification_settings(self) -> NotificationSettings | None:
        """The settings in force; None while no notifications run."""
        return None if self.notifications is None else self.notifications.settings

    def _start_notifications(self, host: PluginHost) -> None:
        """Watch the chosen devices; a probe and a platform in diagnose mode watch nothing."""
        if self.resources is None or self._only_instance is not None:
            return
        facts = PlatformFacts(
            self.clock,
            host=host.facts,
            resources=self.resources,
            registry=self.registry,
            states=self.states,
            entries=lambda: self.integration_entries,
            language=lambda: str(self.settings["language"]),
        )
        self.notifications = NotificationRuntime(
            self.clock,
            facts,
            lambda target: Delivery(
                self.clock,
                ChannelSender.for_version(__version__),
                self.platform.data_dir / "notifications.json",
                target=target,
                compose=self._notification,
            ),
            settings_from(self.settings[NOTIFICATIONS]),
            fallback_name=lambda: self.translator.translate(
                "core.notify.device", str(self.settings["language"])
            ),
        )
        group = SupervisedGroup("notifications", self.bus)
        group.start(self.notifications.run, self.notifications.deliver)
        self.groups["notifications"] = group

    def _notification(self, kind: Kind, notice: OutageNotice | LevelNotice) -> NotificationText:
        """The text of a notification, with the times as the clock of the place shows them."""
        assert self.notifications is not None
        moment = self.notifications.moment
        # without a place: the zone of the machine
        zone = _user_zone(self._location) or datetime.now().astimezone().tzinfo or UTC
        language = str(self.settings["language"])
        if isinstance(notice, LevelNotice):
            return level_message(
                notice,
                at=moment(notice.at),
                now=self.clock.utc_now(),
                zone=zone,
                language=language,
                translator=self.translator,
            )
        return message_of(
            kind,
            notice.names,
            moment(notice.started),
            None if notice.ended is None else moment(notice.ended),
            notice.last_value,
            now=self.clock.utc_now(),
            zone=zone,
            language=language,
            translator=self.translator,
        )

    def _apply_notifications(self, content: Mapping[str, object]) -> None:
        """A version was activated: its notification settings apply at once, unless the file
        holds the section."""
        if self.notifications is None or NOTIFICATIONS in self._yaml_sections():
            return
        secrets = self.config_file.parent / SECRETS_FILE
        settings = resolve_section(content.get(NOTIFICATIONS), secrets)
        if settings is None:
            log.warning("the notification settings cannot be used; the running ones stay")
            return
        self.notifications.apply(settings)

    def apply_master(self, values: Mapping[str, object]) -> None:
        """Take over saved master data while the platform runs: name, language, place and
        the order of the device list."""
        for key in ("name", "language", "device_order"):
            if key in values:
                self.settings[key] = values[key]
        if "location" in values:
            self._move({**_NO_PLACE, **values["location"]})

    def _move(self, location: dict) -> None:
        """Give a new place to everything that holds the old one."""
        if location == self.settings.get("location"):
            return
        self.settings["location"] = self._location = location
        self.sun_calendar = _sun_calendar(location)  # a new object: nobody's cache is changed
        if self.scheduler is not None:
            self.scheduler.set_place(self.sun_calendar, _user_zone(location))
        if self.automation is not None:
            self.automation.replan()
        if self.plugins is not None:
            task = asyncio.create_task(
                self.plugins.set_location(_site_location(location)), name="plugins-location"
            )
            self._moves.add(task)
            task.add_done_callback(self._moved)

    def _moved(self, task: asyncio.Task) -> None:
        self._moves.discard(task)
        if task.cancelled() or task.exception() is None:
            return
        log.error("plugins did not take over the new location: %s", type(task.exception()).__name__)
        if self.config_versions is not None:
            self.config_versions.require_restart()

    def _is_night(self) -> bool | None:
        """Whether it is night at the place now; None without a location."""
        calendar = self.sun_calendar
        if calendar is None:
            return None
        now = self.clock.utc_now()
        span = calendar.day_span(now.astimezone(calendar.zone).date(), 0, 0)
        if span in ("day", "night"):
            return span == "night"
        start, end = span
        return not start <= now < end

    def _entity_type(self, entity_id: str) -> EntityType | None:
        """The type the registry holds, also of an entity whose instance is gone."""
        try:
            return self.registry.entity_by_id(entity_id).description.entity_type
        except RegistryError:
            return None

    def _device_profile(
        self, entry: dict, known: dict[str, Candidate]
    ) -> device_profiles.DeviceProfileResult | None:
        """The profile file of one integration, made from the plugin's profile if there is none;
        None for an integration that names no profile of an accepted plugin."""
        candidate = known.get(entry["plugin"])
        if candidate is None or not candidate.accepted or candidate.manifest is None:
            return None
        chosen = next((p for p in candidate.profiles if p.key == entry["profile"]), None)
        if chosen is None:
            return None
        return device_profiles.ensure(
            self.config_file.parent,
            entry["id"],
            entry["plugin"],
            candidate.manifest.version,
            chosen,
            candidate.directory / "profiles" / f"{chosen.key}.yaml",
            self.catalog,
            create=self._only_instance is None,  # a probe changes nothing
            now=self.clock.utc_now(),
            known={(key, p.key) for key, c in known.items() for p in c.profiles},
        )

    def _loaded_memory(self) -> InstanceMemory:
        self.instance_memory = InstanceMemory(self.platform.data_dir / "instance-memory.json")
        self.instance_memory.load()
        return self.instance_memory

    async def forget_memory(self, integration_id: str) -> None:
        """Drop what the plugin instance of a removed integration kept."""
        if self.instance_memory is not None:
            await self.instance_memory.drop(integration_id)

    def forget_profile(self, integration_id: str) -> None:
        """Put the profile file of a device aside, if it has one."""
        try:
            device_profiles.retire(self.config_file.parent, integration_id, self.clock.utc_now())
        except OSError as error:
            log.error(
                "integration %s: cannot put the profile file aside: %s",
                integration_id,
                type(error).__name__,
            )

    def _profile_issues(
        self, index: int, entry: dict, known: dict[str, Candidate], readers: dict[str, str]
    ) -> tuple[Issue, ...]:
        """Profile and variant findings of one enabled entry of an accepted plugin."""
        candidate = known.get(entry["plugin"])
        if not entry["enabled"] or candidate is None or not candidate.accepted:
            return ()
        profiles = {profile.key: profile for profile in candidate.profiles}
        return tuple(
            profile_checks(index, entry, profiles, self._connections.adapter_names, readers)
        )

    async def start_integration(self, resource_id: str | None, integration_id: str) -> str:
        """Live hook of the device wizard: take the new resource and integration from the active
        configuration version and start them while the platform runs."""
        host, manager, versions = self.plugins, self.resources, self.config_versions
        if host is None or manager is None or versions is None:
            raise LiveStartError("not_available")
        config = await self._active_config(versions)
        index, entry = next(
            ((i, e) for i, e in enumerate(config["integrations"]) if e["id"] == integration_id),
            (0, None),
        )
        if entry is None:
            raise LiveStartError("start_failed")
        if resource_id is not None:
            await self._connections.start(config, resource_id)
        known = {c.manifest.id: c for c in reversed(host.candidates()) if c.manifest is not None}
        instance = self._instance_config(index, entry, known, self._connections.reader_addressing())
        target = _history_target(entry, known)
        if target is not None and self.history_exports is not None:
            self.history_exports.add(integration_id, target)  # before it can read
        status = await host.add_instance(instance)
        self.integration_entries[integration_id] = entry
        await asyncio.sleep(0)  # a startable instance begins its setup
        if status.state in (InstanceState.REJECTED, InstanceState.CONFIG_INVALID):
            code = "" if status.problem is None else status.problem.code
            raise LiveStartError(code if code.startswith("device_profile_") else "start_failed")
        return next(s.state for s in host.facts.status() if s.instance_id == integration_id).value

    async def _active_config(self, versions: ConfigVersions) -> dict:
        """The valid configuration with the active version; `start_failed` without one."""
        revision = versions.active_revision
        found = None if revision is None else await versions.get(revision)
        if found is None:
            raise LiveStartError("start_failed")
        result = load_config(
            self.config_file,
            self.config_file.parent / SECRETS_FILE,
            cross_checks=CORE_CROSS_CHECKS,
            version=VersionDocument(revision, found[1]),
        )
        config = result.config
        if not result.ok or config is None:
            raise LiveStartError("start_failed")
        return config

    async def stop_integration(self, resource_id: str | None, integration_id: str) -> None:
        """Stop the instance and close `resource_id` (undo of `start_integration`, or removal of a
        device; the caller says whether the resource is still needed by another instance)."""
        window = self.settings["plugins"]["stop_timeout_seconds"]
        if self.plugins is not None:
            await self.plugins.remove_instance(integration_id, self.clock.monotonic() + window)
        self.integration_entries.pop(integration_id, None)
        if resource_id is not None:
            await self._connections.remove(resource_id, window)

    def export_status(self, integration_id: str, plugin: str | None = None) -> dict[str, object]:
        """State and counters of an export instance, and how its broker connection is. With
        `plugin`: nothing, if the entry that runs under this id has another one."""
        entry = self.integration_entries.get(integration_id) or {}
        if plugin is not None and entry and entry["plugin"] != plugin:
            return {"state": None, "counters": {}, "peer": "", "connected": None}
        found = None
        if self.plugins is not None:
            found = next(
                (s for s in self.plugins.facts.status() if s.instance_id == integration_id), None
            )
        wanted = resource_of(entry)
        connected = None
        if self.resources is not None:
            connected = self.resources.broker_connected(wanted)
        return {
            "state": None if found is None else found.state.value,
            "counters": {} if found is None else dict(found.counters),
            "peer": self._connections.peer(entry),
            "connected": connected,
        }

    def export_delivery(self, integration_id: str, plugin: str) -> dict[str, object] | None:
        """How far a target of this plugin has got that sends from the history, and which of
        the values meant for it the history never stores. None for any other plugin. A target
        that does not run, say until the restart, gets an entry that says nothing."""
        if self.plugins is None:
            return None
        manifest = self.plugin_facts.manifest(plugin)
        if manifest is None or not manifest.reads_history:
            return None
        never: list[dict[str, str]] = []
        total = 0
        entry = self.integration_entries.get(integration_id)
        if entry is None or entry["plugin"] != plugin:
            # nothing of what runs under this id belongs to the asked target
            return {
                **delivery_of({}, self.clock.utc_now()),
                "peer": "",
                "never_recorded": never,
                "never_recorded_total": total,
            }
        if self.history_exports is not None and self.never_recorded is not None:
            language = self.settings["language"]
            never, total = self.never_recorded.of(
                integration_id,
                entry,
                entity_namer(self.registry, self.translator, language),
                language,
            )
        return {
            **delivery_of(self.plugins.facts.describe(integration_id), self.clock.utc_now()),
            "peer": self._connections.peer(entry),
            "never_recorded": never,
            "never_recorded_total": total,
        }

    def orphan_devices(self, device_uids: tuple[str, ...]) -> None:
        """A device whose instance was removed: its entities are orphaned and show no value that
        could be trusted. History and statistics stay."""
        removed: list[str] = []
        for uid in device_uids:
            for entity in self.registry.orphan_device(uid):
                self.states.mark_unavailable(entity)
            # all of them, also those the device had stopped reporting before
            removed += [record.uid for record in self.registry.entities(uid)]
        if self.history_exports is not None:
            self.history_exports.entities_removed(removed)
        self.sources.reload(self.registry.entities(), self.states.all())

    def live_hooks(self) -> LiveHooks:
        """The hooks the integration service uses to start and undo a device."""
        return _AppHooks(self)

    def mark_applied(self, revision: int) -> None:
        """The running state is that of this configuration version."""
        self.loaded_revision = revision

    def _night_mode(self, entry: dict) -> NightMode | None:
        """How often a device that sleeps at night is asked then; None without the setting or
        without a location (the configuration requires one)."""
        availability = entry["availability"]
        if not availability["offline_at_night"] or self.sun_calendar is None:
            return None
        # the day lasts from sunrise - before until sunset + after
        after_sunrise = -availability["before_sunrise_minutes"]
        before_sunset = -availability["after_sunset_minutes"]
        return NightMode(
            night=SunUp(False, after_sunrise, before_sunset),
            day=SunUp(True, after_sunrise, before_sunset),
            interval=availability["night_interval_seconds"],
        )

    async def _stop_plugins(self, deadline: float) -> None:
        if self.plugins is None:
            return
        try:
            await self.plugins.stop(deadline)
        except Exception as error:  # noqa: BLE001 - a failing host must not block the rest of the stop
            log.error("cannot stop plugins: %s", type(error).__name__)

    async def _stop_scheduler(self, deadline: float) -> None:
        """Stop the read jobs before the resources close; they are gone with their instances
        already, this is the bound for any that are not."""
        group = self.groups.get("scheduler")
        if group is None:
            return
        try:
            await group.stop(max(0.1, deadline - self.clock.monotonic()))
        except Exception as error:  # noqa: BLE001 - a failing group must not block the rest
            log.error("cannot stop group scheduler: %s", type(error).__name__)

    async def _open_storage(self) -> None:
        """Open the databases; without the main one the platform runs in diagnose mode."""
        if not await self.storage.open():
            self.mode = Mode.DIAGNOSE
            return
        self._build_backup()
        await self._open_config_versions()

    def _build_backup(self) -> None:
        self._backups = PlatformBackup(
            self.platform,
            self.clock,
            self.config_file,
            lambda: self.settings,
            zone=self.user_zone,
            notifications=self._notification_settings,
            translator=self.translator,
        )
        self._backups.check_target()

    @property
    def web(self) -> WebServer | None:
        return self._web.server

    @property
    def auth(self) -> AuthService | None:
        """The login of the status API; None unless that runs."""
        return self._web.auth

    @property
    def binding(self) -> dict[str, bool]:
        return self._web.binding

    @property
    def tls(self) -> dict[str, object]:
        return self._web.tls

    @property
    def backup(self) -> BackupService | None:
        return None if self._backups is None else self._backups.service

    @property
    def backup_copier(self) -> BackupCopier | None:
        return None if self._backups is None else self._backups.copier

    @property
    def backup_keeper(self) -> BackupKeeper | None:
        return None if self._backups is None else self._backups.keeper

    async def _open_config_versions(self) -> None:
        await self.storage.open_versions(
            self._active_source,
            config_file=self.config_file,
            loaded_revision=self.loaded_revision,
            listeners=(self._apply_releases, self._apply_automations, self._apply_notifications),
        )

    def present_outputs(self, instance_id: str, device_key: str) -> frozenset[str] | None:
        """The outputs the last discovery of a device showed; None if there was none."""
        return self._reported_outputs.get((instance_id, device_key))

    def _on_outputs(self, instance_id: str, device_key: str, outputs: frozenset[str]) -> None:
        """A discovery showed which outputs a device has. An allowed one that is missing is
        locked at once, with nothing awaited, and then saved as withdrawn."""
        before = self._reported_outputs.get((instance_id, device_key), frozenset())
        self._reported_outputs[(instance_id, device_key)] = outputs
        settings = {
            output: setting
            for (key, output), setting in self.control.settings_of(instance_id).items()
            if key == device_key
        }
        gone = sorted(
            output
            for output, setting in settings.items()
            if setting.allowed and output not in outputs
        )
        if self.control.from_yaml(instance_id):  # only the user can change the file
            for output in gone:
                log.warning(
                    "output_gone_yaml: instance %s device %s output %s",
                    instance_id,
                    device_key,
                    output,
                )
            return
        # not only what is allowed: a request under way may be allowing any of the others, and
        # one that is locked already vanishes anew. On an output that is not allowed the
        # lock shows nowhere, and the next version ends it.
        for output in sorted((before | settings.keys()) - outputs):
            self.control.withdraw((instance_id, device_key, output))
        # also with nothing to lock: a version that is being activated may allow it
        service = self._integration_service()
        if service is not None:
            service.releases.start_withdrawal(instance_id, device_key)
        elif gone:
            log.warning(
                "output_withdraw_not_saved: instance %s device %s (no_versions)",
                instance_id,
                device_key,
            )

    def _apply_releases(self, content: Mapping[str, object]) -> None:
        """The one place where the master switch and the releases follow an activated
        version. What cannot be taken over switches everything off."""
        try:
            self.control.apply_version(content)
        except Exception:
            self.control.close()
            raise  # the versions log the type of the error
        # here, as the version applies: its activation goes on for a while, and commands
        # are taken in meanwhile
        gone = self.control.withdraw_absent(self.present_outputs)
        service = self._integration_service() if gone else None
        if service is not None:
            for device in gone:
                service.releases.start_withdrawal(*device)

    async def _close_config_versions(self, deadline: float | None = None) -> None:
        if self._integrations is not None:  # while the versions can still be written
            budget = WITHDRAW_STOP_SECONDS
            if deadline is not None:
                budget = max(0.1, (deadline - self.clock.monotonic()) / 2)
            await self._integrations.releases.close(budget)
        self._integrations = None
        await self.storage.close_versions(deadline)

    async def _fall_back_to_diagnose(self) -> None:
        await self.storage.close_main()
        await self._close_config_versions()
        await self.storage.discard()
        self.mode = Mode.DIAGNOSE

    def balance_calendar(self) -> SunCalendar | None:
        """A sun calendar of the configured place for one balance request: the request
        runs in the database thread and must not share the cache of the schedules."""
        return _sun_calendar(self._location)

    def user_zone(self) -> tzinfo | None:
        """The configured time zone; None without one."""
        return _user_zone(self.settings["location"])

    async def _close_storage(self, deadline: float) -> None:
        await self._close_config_versions(deadline)
        await self.storage.close(deadline)

    async def _stop_groups(self, groups: list[SupervisedGroup], deadline: float) -> None:
        """Stop the groups in the given order before the deadline (a clock.monotonic() value).

        Failures do not abort the sequence.
        """
        for group in groups:
            try:
                await group.stop(max(0.1, deadline - self.clock.monotonic()))
            except Exception as error:  # noqa: BLE001 - a failing group must not block the others
                log.error("cannot stop group %s: %s", group.name, type(error).__name__)

    def _metrics(self) -> dict:
        """The runtime figures of the moment."""
        return {
            "mode": self.mode.value if self.mode else None,
            "uptime_seconds": round(self.uptime(), 1),
            **self.lag.snapshot(),
            **runtime_metrics(self.resources, self.scheduler, self.database),
        }

    async def _write_metrics(self) -> None:
        await write_metrics(self.clock, self.platform.data_dir / "metrics.json", self._metrics)


# a location nothing is known about, as the configuration fills it in
_NO_PLACE = {"latitude": None, "longitude": None, "elevation": 0.0, "timezone": None}


def _sun_calendar(location: dict) -> SunCalendar | None:
    """The sun calendar of a complete location; None without one or with an unknown zone."""
    if None in (location.get("latitude"), location.get("longitude"), location.get("timezone")):
        return None
    try:
        return SunCalendar(
            location["latitude"],
            location["longitude"],
            location.get("elevation", 0.0),
            location["timezone"],
        )
    except KeyError:
        return None


def _site_location(location: dict) -> SiteLocation | None:
    """The site location plugins see; None unless latitude and longitude are both set."""
    latitude, longitude = location.get("latitude"), location.get("longitude")
    if latitude is None or longitude is None:
        return None
    return SiteLocation(float(latitude), float(longitude))


def _user_zone(location: dict) -> tzinfo | None:
    """The time zone the user configured; None without one (never the system's zone)."""
    name = location.get("timezone")
    if name is None:
        return None
    try:
        return zone(name)
    except KeyError:
        return None
