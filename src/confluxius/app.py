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
import contextlib
import json
import logging
import os
import sqlite3
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, tzinfo
from enum import Enum
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from confluxius import __version__
from confluxius.auth import SETUP_CODE_FILE, AuthService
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
from confluxius.closings import ClosingService
from confluxius.commands import CommandManager, NoWritePoints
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
    resolve_section,
    settings_from,
)
from confluxius.config.secret_store import SecretStore
from confluxius.config.validation import RESOURCE_SCHEMA
from confluxius.config.versions import ActiveSource, ConfigVersions, active_version
from confluxius.config_service import MasterDataService
from confluxius.control import HostExecutor, HostWritePoints, StateBridge, StateReader
from confluxius.core.automation import AutomationEngine
from confluxius.core.automation_rules import parse_rules, uses_local_time
from confluxius.core.balance import assign
from confluxius.core.broker_check import generate_client_id
from confluxius.core.bus import EventBus
from confluxius.core.catalog import Catalog, default_catalog
from confluxius.core.clock import Clock, SystemClock
from confluxius.core.delivery import delivery_of
from confluxius.core.draftload import SchedulerLoadEstimator
from confluxius.core.endpoints import is_serial_bus
from confluxius.core.events import PlatformStarted, PlatformStopping
from confluxius.core.export_selection import ExportSelection
from confluxius.core.loadcheck import LoadMonitor, ResourceInfo
from confluxius.core.outages import OutageNotice
from confluxius.core.outputs import ControlState, OutputId, is_value
from confluxius.core.readplan import instance_display, instance_roles, instance_schedules
from confluxius.core.registry import EntityRecord, Registry, RegistryError
from confluxius.core.resources import (
    ResourceError,
    ResourceKind,
    ResourceManager,
    ResourceSpec,
    ResourceStatus,
)
from confluxius.core.schedule import SunUp
from confluxius.core.scheduler import NightMode, Scheduler
from confluxius.core.session import DeviceTiming, Session
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.core.sun import NightRule
from confluxius.core.suncalendar import SunCalendar
from confluxius.core.supervisor import SupervisedGroup
from confluxius.core.timewatch import TimeWatch
from confluxius.core.timezones import use_bundled_timezones, zone
from confluxius.core.tool_errors import ToolError
from confluxius.core.transport import Transport
from confluxius.core.watchdog import HeartbeatThread, LoopLagMonitor, RestartGuard, exit_on_stall
from confluxius.geocode import Geocoder
from confluxius.i18n import CORE_LOCALES, Translator, description_text
from confluxius.integration_service import (
    ExportAttachment,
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
from confluxius.notify_system import SystemNotices
from confluxius.notify_text import Kind, message_of
from confluxius.notify_text import Message as NotificationText
from confluxius.outputs_service import OutputsService
from confluxius.platform import PlatformServices
from confluxius.plugin_api import (
    BrokerProtocol,
    BrokerSettings,
    Connection,
    EntityType,
    Message,
    OutputKind,
    PluginKind,
    ProtocolAdapter,
    SiteLocation,
)
from confluxius.plugin_api.export import SELECTION_SCHEMA, Selection
from confluxius.plugin_api.schema import Field, Issue, validate
from confluxius.plugins import device_profiles
from confluxius.plugins.compat import Environment
from confluxius.plugins.connections import ManagedConnection
from confluxius.plugins.discovery import (
    BUILTIN_ROOT,
    Candidate,
    check_plugins,
    find_plugins,
    load_plugins,
)
from confluxius.plugins.host import (
    HostSettings,
    InstanceConfig,
    InstanceState,
    PluginHost,
    instance_profiles,
)
from confluxius.plugins.profile_check import parse_record
from confluxius.plugins.profiles import variant_pause
from confluxius.restore_service import RestoreService
from confluxius.series_service import SeriesService
from confluxius.status import AppStatus
from confluxius.storage.auth import AUTH_DB, AUTH_MIGRATIONS
from confluxius.storage.backup import BACKUP_PREFIX as _BACKUP_PREFIX  # noqa: F401
from confluxius.storage.backup import SECRETS_FILE
from confluxius.storage.backup_package import remove_leftovers
from confluxius.storage.backup_remote import RemoteCopy, RemoteSettings
from confluxius.storage.backup_remote import available as remote_available
from confluxius.storage.backup_settings import BackupSettings
from confluxius.storage.backup_target import bounded
from confluxius.storage.closings import CLOSINGS_DB, CLOSINGS_MIGRATIONS
from confluxius.storage.closings_settings import ClosingsSettings
from confluxius.storage.commands import COMMANDS_DB, COMMANDS_MIGRATIONS
from confluxius.storage.commands_settings import CommandsSettings
from confluxius.storage.config_backup import newest_backup
from confluxius.storage.config_versions import CONFIG_DB, CONFIG_MIGRATIONS
from confluxius.storage.database import Database, SchemaTooNew
from confluxius.storage.history import HistoryStore
from confluxius.storage.history_cleaner import HistoryCleaner
from confluxius.storage.history_export import HistoryExports, TargetSpec
from confluxius.storage.history_policy import PolicyResolver, subject_for
from confluxius.storage.history_settings import HistorySettings, ignored_thresholds
from confluxius.storage.history_writer import HistoryWriter
from confluxius.storage.metadata import MetadataStore
from confluxius.storage.never_recorded import NeverRecorded
from confluxius.storage.restore import KNOWN_SCHEMAS
from confluxius.storage.restore_pending import PENDING_DIR, Outcome, apply_pending
from confluxius.storage.series import SERIES_DB, SERIES_MIGRATIONS
from confluxius.storage.series_settings import SeriesSettings
from confluxius.storage.states import StateStore
from confluxius.storage.statistics import StatisticsStore
from confluxius.storage.statistics_service import StatisticsService
from confluxius.storage.statistics_settings import StatisticsSettings
from confluxius.transports import create_transports, peer_of, resource_spec
from confluxius.transports.resolver import Resolver
from confluxius.update_check import UpdateChecker

if TYPE_CHECKING:
    from confluxius.setup_service import SetupService
    from confluxius.submission_service import SubmissionService
    from confluxius.system_tools import SystemToolsService
    from confluxius.web.server import WebServer

log = logging.getLogger(__name__)
_ENTRY_PROBLEM = "integration %s: %s"

BALANCE_CHECK_SECONDS = 120  # after the start, then again: devices register late
SELECTION_CHECK_SECONDS = 120  # the same for the device ids an export selection names

METRICS_INTERVAL = 5.0
PLUGIN_STOP_RESERVE = 5.0  # seconds of the stop window kept back from the plugin stop
# while a restore is applied at the start: ask this often for this much more time
RESTORE_EXTEND_EVERY = 30.0
RESTORE_EXTEND_SECONDS = 120.0
WEB_STOP_SHARE = 0.1  # share of the stop window for the web group ...
WEB_STOP_MIN = 0.5  # ... at least this many seconds (uvicorn needs about 0.3 s to shut down) ...
WEB_STOP_MAX = 2.0  # ... at most this many seconds, and never more than half the window


PROBE_SERVER = "probe_server"  # the resource of one test of a server target
PROBE_SERVER_SECONDS = 5.0  # how long its server may take to answer
PROBE_CLOSE_SECONDS = 2.0


class Mode(Enum):
    NORMAL = "normal"
    DIAGNOSE = "diagnose"


def web_stop_budget(window: float) -> float:
    """Seconds the web group gets to shut down: 10 % of the window, 0.5-2 s, at most half of it."""
    return min(WEB_STOP_MAX, max(WEB_STOP_MIN, WEB_STOP_SHARE * window), 0.5 * window)


def _offers_broker(adapter: ProtocolAdapter) -> bool:
    return type(adapter).broker is not ProtocolAdapter.broker


def broker_factory(
    adapter: ProtocolAdapter, name: str, spec: ResourceSpec
) -> Callable[[], BrokerProtocol]:
    """The factory of an `mqtt` resource. The client id is chosen once here, so that every
    connection of the resource reuses it (decision D7)."""
    will = None
    if spec.status is not None:
        topic, _online, offline = spec.status
        will = Message(topic, offline.encode(), 1, True)
    settings = BrokerSettings(
        spec.client_id or generate_client_id(), spec.keepalive, spec.credentials, will
    )
    return lambda: adapter.broker(name, settings)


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

    def running(self, integration_id: str) -> bool:
        plugins = self._app.plugins
        return plugins is not None and any(
            s.instance_id == integration_id for s in plugins.status()
        )

    def devices_of(self, integration_id: str) -> tuple[str, ...]:
        plugins = self._app.plugins
        return () if plugins is None else plugins.devices_of(integration_id)

    def device_keys(self, integration_id: str) -> tuple[str, ...]:
        plugins = self._app.plugins
        return () if plugins is None else plugins.device_keys_of(integration_id)

    def outputs_of(self, integration_id: str, device_key: str) -> Mapping[str, OutputKind]:
        plugins = self._app.plugins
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
        return self._app.is_export_plugin(plugin)

    def broker_adapter(self, plugin: str) -> str | None:
        return self._app.broker_adapter_of(plugin)

    def multicast_group(self, plugin: str) -> tuple[str, int] | None:
        return self._app.multicast_group_of(plugin)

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
            if self._app.is_export_plugin(entry["plugin"])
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

# the least a target that sends from the history waits for an answer: InfluxDB 1 gives up a
# write after 10 s and has to be able to say so
EXPORT_RESPONSE_TIMEOUT = 15.0


def _resource_of(entry: Mapping) -> str:
    return str((entry.get("connection") or {}).get("resource") or "")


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


class App:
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
        # resource id -> the session of a running platform's resource this probe borrows
        self._lent = dict(lent or {})
        self.start_web = start_web
        self.web: WebServer | None = None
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
        self.scheduler: Scheduler | None = None
        self.time_watch: TimeWatch | None = None  # whether the wall clock can be trusted
        self.load_monitor: LoadMonitor | None = None
        # the configuration entries of the instances the platform runs, by id
        self.integration_entries: dict[str, dict] = {}
        self._resource_entries: dict[str, dict] = {}
        self.resources: ResourceManager | None = None
        self.resolver: Resolver | None = None
        self.adapters: dict[str, ProtocolAdapter] = {}
        self._resource_adapters: dict[str, str] = {}  # configured resource id -> adapter name
        self.resource_kinds: dict[str, str] = {}  # configured resource id -> its kind
        self._rejected_resources: set[str] = set()
        self._location: dict = {}
        self.sun_calendar: SunCalendar | None = None  # with a complete location
        self._moves: set[asyncio.Task] = set()  # plugins taking over a new location
        self.log_ring: RingBufferHandler | None = None
        self.catalog: Catalog = default_catalog()
        self.registry = Registry(self.catalog)
        self.sources = SourceSelector(self.clock, self.bus, hold_seconds=60.0)
        self.states = StateManager(self.clock, self.bus, observer=self.sources.observe)
        self.database: Database | None = None
        self._state_store: StateStore | None = None
        # raw history (phase 7a); all three are None when it is off or without a database
        self.history_store: HistoryStore | None = None
        self.history_writer: HistoryWriter | None = None
        self.history_cleaner: HistoryCleaner | None = None
        # raw retention in days per entity uid; None like the store
        self.history_keep_days: Callable[[str], int] | None = None
        # positions of export targets that send from the history; None like the store
        self.history_exports: HistoryExports | None = None
        self.never_recorded: NeverRecorded | None = None
        self._exports_check_waiting = False
        # hourly statistics (phase 7b); both None when off or without a database
        self.statistics_store: StatisticsStore | None = None
        self.statistics_service: StatisticsService | None = None
        # configuration versions (phase 6b): the revision read_config loaded, and the store
        self.loaded_revision: int | None = None
        self.config_versions: ConfigVersions | None = None
        self._config_db: Database | None = None
        # the one service that changes devices on top of them, built when first asked for
        self._integrations: IntegrationService | None = None
        self.closings: ClosingService | None = None
        self.backup: BackupService | None = None
        self.backup_notices: SystemNotices | None = None
        self.backup_copier: BackupCopier | None = None
        self.backup_keeper: BackupKeeper | None = None
        self.restore: RestoreService | None = None  # the restore of the first setup
        self._closings_db: Database | None = None
        self.series: SeriesService | None = None  # versioned series (phase 9a)
        self.series_failed = False  # series.db was wanted but could not be opened
        self._series_db: Database | None = None
        self.commands: CommandManager | None = None  # the command core (phase 8a)
        self._commands_db: Database | None = None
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
        # access control (phase 8c-1): opened only when the status API runs
        self.auth: AuthService | None = None
        self._auth_db: Database | None = None
        self.binding: dict[str, bool] = {
            "network_binding": False,
            "binding_fallback": False,
            "setup_mode": False,
            "tls": False,
            "tls_fallback": False,
        }
        # the certificate of the status API: whether HTTPS is on, where it stands and what it is
        self.tls: dict[str, object] = {
            "enabled": False,
            "generated": False,
            "fingerprint": None,
            "fallback": False,
        }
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
            await self._open_series(series_dir)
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
                    await self._close_resources(deadline)
                finally:
                    await self._close_series(deadline)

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
            self.resources = None
            self.adapters = {}
            if self.database is not None:
                await self._fall_back_to_diagnose(self.database)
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
            self._save_states_periodically,
            self._check_export_selections_periodically,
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
                self._check_balance_periodically,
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
        await self._stop_web(self._web_budget())
        await self._close_restore(deadline - reserve / 2)
        await self._close_auth(deadline)
        await self._stop_plugins(deadline - reserve)
        await self._stop_scheduler(deadline - reserve)
        # the storage keeps at least half of the reserve, whatever a transport does
        await self._close_resources(deadline - reserve / 2)
        others = [group for name, group in self.groups.items() if name != "web"]
        await self._stop_groups([*reversed(others), state_group], deadline)
        await self._close_backup(deadline - reserve / 2)
        await self._close_storage(deadline)
        await self._stop_groups([system, monitor], deadline)
        reset_logging()

    async def _apply_restore(self) -> Outcome | None:
        """Put a restore confirmed in the first setup in place: before the configuration is
        read and before a database is opened, which are both part of it. The service manager
        is asked for more time while it runs (a large history takes a while on a small
        device)."""
        data_dir = self.platform.data_dir
        if self._only_instance is not None or not (data_dir / PENDING_DIR).exists():
            return None
        work = asyncio.create_task(
            asyncio.to_thread(
                apply_pending,
                data_dir,
                self.config_file.parent,
                now=self.clock.utc_now(),
                known_schemas=KNOWN_SCHEMAS,
                config_name=self.config_file.name,
            )
        )
        while True:
            self.platform.extend_start_timeout(RESTORE_EXTEND_SECONDS)
            done, _ = await asyncio.wait({work}, timeout=RESTORE_EXTEND_EVERY)
            if done:
                return work.result()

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
            plugin_group = await self._open_and_prepare(result)
            self._set_load_estimator()
            monitor.start(self.lag.run)
            system.start(self._write_metrics)
            if self._state_store is not None:
                state_group.start(*self._state_factories())
            if plugin_group is not None and self.plugins is not None:
                await self._start_plugin_groups(plugin_group, self.plugins)
                self._start_notifications(self.plugins)
            await self._open_auth()
            self._start_web()
            heartbeat.start()
            self.bus.publish(PlatformStarted(mode=self.mode.value))
            self.platform.notify_ready()
            log.info("platform ready (mode=%s)", self.mode.value)
            await self._stop.wait()
        finally:
            await self._shut_down(heartbeat, state_group, system, monitor)
        return 0

    def _web_budget(self) -> float:
        return web_stop_budget(self.settings["lifecycle"]["stop_timeout_seconds"])

    def _serial_devices(self) -> dict[str, str]:
        """Serial devices the configured resources use (device -> resource id)."""
        return {
            entry["device"]: resource_id
            for resource_id, entry in self._resource_entries.items()
            if entry["kind"] in ("serial", "serial_stream")
        }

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
            self._serial_devices,
            self.clock,
            blocked=lambda: setup.testing or submission.capturing,
            adapter_of=self._adapter_of_resource,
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
            resources=lambda: list(self._resource_entries.values()),
            broker=lambda name, wanted: self.adapters[name].broker(name, wanted),
            server=self.probe_server,
        )
        setup.dial_broker = self._dial_broker_of
        setup.lend = self._lendable
        setup.configured = lambda: list(self.integration_entries.values())
        submission = SubmissionService(
            tools.ports,
            self.clock,
            version=__version__,
            blocked=lambda: setup.testing or tools.running,
            own_ports=lambda: {port},
        )
        return tools, setup, submission

    def _lendable(self, resource_id: str) -> Session | None:
        """The session of an open resource, for a setup test that borrows its connection."""
        return self.resources.lendable(resource_id) if self.resources is not None else None

    def _start_web(self) -> None:
        """Start the status API as group "web" (both modes), importing the web stack only now."""
        section = self.settings["web"]
        if not (self.start_web and section["enabled"]):
            return
        try:
            from confluxius.system_metrics import SystemMetrics
            from confluxius.web.access import effective_bind, present_host
            from confluxius.web.api import create_app
            from confluxius.web.server import WebServer
            from confluxius.web.stream import StreamLimiter

            settings = AuthSettings.from_settings(self.settings["auth"], section)
            has_users = self.auth is not None and self.auth.enforcing
            configured = section["host"]
            listen = present_host(configured)
            if listen != configured:
                log.warning(
                    "web_host_absent: %s is not an address of this machine (a backup of another"
                    " device, or the network is not up yet); listening on all addresses",
                    configured,
                )
            host, network = effective_bind(
                listen,
                has_users=has_users,
                # without a login that works there is nothing to set up: loopback only
                setup_from_network=section["setup_from_network"]
                and self.auth is not None
                and self.auth.available,
            )
            setup_mode = network and not has_users
            pair, tls_fallback = self._web_tls(section, network)
            if tls_fallback and network:  # never plain HTTP on the network
                host, network, setup_mode = "127.0.0.1", False, False
            self._log_binding(
                section["host"], host, network, setup_mode, pair is not None, tls_fallback
            )
            tools, setup, submission = self._job_services(section["port"])
            updates = self._update_checker()
            asgi = create_app(
                AppStatus(self),
                self.translator,
                streams=StreamLimiter(section["max_streams"]),
                auth=self.auth,
                allowed_hosts=settings.allowed_hosts,
                network_bind=network,
                setup_mode=setup_mode,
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
                integration_api=self._integration_service(),
                outputs=self._outputs_service(),
                control=self._integration_service(),
                control_state=self.control,
                automations=self._automation_service(),
                notifications=self._notification_service(),
                editor=self._editor_service(),
                restart=self.request_stop,
                restart_available=running_as_service,
                install_kind=install_kind,
                series=self.series,
                config=self._master_data(),
                backups=self._backup_admin(),
                restore=self.restore,
                language=lambda: str(self.settings["language"]),
            )
            self.web = WebServer(
                asgi,
                host=host,
                port=section["port"],
                graceful_seconds=0.8 * self._web_budget(),  # uvicorn gives up before we cancel
                tls=pair,
            )
        except Exception as error:  # noqa: BLE001 - the status API must not stop the platform
            log.error("cannot set up the status API: %s", type(error).__name__)
            return
        group = SupervisedGroup("web", self.bus)
        group.start(self.web.run)
        self.groups["web"] = group
        if updates.enabled:
            checking = SupervisedGroup("update-check", self.bus)
            checking.start(updates.run)
            self.groups["update-check"] = checking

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
            secret_settings=self._secret_settings,
            settings_schema=self._settings_schema,
            reviewer=self._review_settings,
            export_attachment=self._export_attachment,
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
            host=lambda: self.plugins,
            plugin_of=lambda instance: self.integration_entries.get(instance, {}).get("plugin"),
            editable=editable,
        )

    def _editor_service(self) -> EditorService | None:
        """What the editor of computed values asks; None while there are no versions."""
        service = self._integration_service()
        if service is None:
            return None

        def plugin_of(instance_id: str) -> str | None:
            status = [] if self.plugins is None else self.plugins.status()
            return next((s.plugin_id for s in status if s.instance_id == instance_id), None)

        return EditorService(
            catalog=self.registry.catalog,
            translator=self.translator,
            reviewer=self._reviewer,
            saved=service.saved,
            plugin_of=plugin_of,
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

    def _settings_schema(self, plugin_id: str) -> Field | None:
        """The settings schema of a plugin. `None` if it cannot be told (no host, unknown plugin):
        the caller must then not change any setting. The first candidate of an id is the one the
        host runs."""
        host = self.plugins
        if host is None:
            return None
        found = next(
            (c for c in host.candidates() if c.manifest and c.manifest.id == plugin_id), None
        )
        if found is None or found.plugin_class is None:
            return None
        return found.plugin_class.settings_schema

    def resource_users(self, resource_id: str) -> tuple[str, ...] | None:
        """The plugins of the running instances on a resource; None: it is not running."""
        if resource_id not in self._resource_entries:
            return None
        return tuple(
            str(entry.get("plugin"))
            for entry in self.integration_entries.values()
            if (entry.get("connection") or {}).get("resource") == resource_id
        )

    def resource_instances(self, resource_id: str) -> tuple[str, ...] | None:
        """The ids of the running instances on a resource; None: it is not running."""
        if resource_id not in self._resource_entries:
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
        if self.broker_adapter_of(plugin) is None or self._export_attachment(plugin) is not None:
            return None
        resource = _resource_of(entry)
        wanted = self._resource_entries.get(resource)
        if wanted is None or self.resources.broker_connected(resource) is None:
            return None
        adapter = self.adapters.get(wanted["adapter"])
        if adapter is None or self.resolver is None:
            return None
        spec = resource_spec(wanted)
        # a client id of its own, and no last will: the platform's connection stays
        settings = BrokerSettings(generate_client_id(), spec.keepalive, spec.credentials)
        return (
            create_transports(wanted, self.clock, self.resolver)[0],
            adapter.broker(wanted["adapter"], settings),
            spec.credentials is not None,
        )

    def broker_adapter_of(self, plugin_id: str) -> str | None:
        """ "mqtt" for a plugin whose manifest names that adapter."""
        host = self.plugins
        if host is None:
            return None
        reads = any(
            c.manifest.id == plugin_id and "mqtt" in c.manifest.adapters
            for c in host.candidates()
            if c.manifest
        )
        return "mqtt" if reads else None

    def multicast_group_of(self, plugin_id: str) -> tuple[str, int] | None:
        """Group and port of the `multicast` attachment of a device or service plugin."""
        host = self.plugins
        if host is None:
            return None
        for candidate in host.candidates():
            if candidate.manifest is None or candidate.manifest.id != plugin_id:
                continue
            wizard = getattr(candidate.plugin_class, "wizard", None)
            declared = None if wizard is None else wizard.attachment.multicast
            if declared is not None and "multicast" in wizard.attachment.kinds:
                return declared.group, declared.port
        return None

    def _export_attachment(self, plugin_id: str) -> ExportAttachment | None:
        """How an export target is connected that is set up in the interface: at a broker, or
        at an HTTP server."""
        host = self.plugins
        found = None
        if host is not None:
            found = next(
                (c for c in host.candidates() if c.manifest and c.manifest.id == plugin_id), None
            )
        wizard = None if found is None else getattr(found.plugin_class, "wizard", None)
        if wizard is None:
            return None
        attachment = wizard.attachment
        if tuple(attachment.kinds) == ("server",):
            return ExportAttachment("server", attachment.adapter, "", attachment.default_port)
        if tuple(attachment.kinds) != ("broker",):
            return None
        topic = found.plugin_class.settings_schema.fields["base_topic"].default
        return ExportAttachment("broker", attachment.adapter, str(topic), attachment.default_port)

    def _secret_settings(self, plugin_id: str) -> tuple[str, ...] | None:
        """The settings of a plugin that hold a secret (its schema says so). `None` if the schema
        cannot be told (no host, unknown plugin): the caller must then not keep any setting."""
        schema = App._settings_schema(self, plugin_id)
        if schema is None:
            return None
        return tuple(name for name, spec in schema.fields.items() if spec.secret)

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
        auth = self.auth
        if self.backup is None or self.backup_keeper is None or auth is None:
            return None
        return BackupAdmin(
            self.backup,
            copier=self.backup_copier,
            keeper=self.backup_keeper,
            versions=self.config_versions,
            secrets=self._secret_store,
            data_dir=self.platform.data_dir,
            settings=lambda: self.settings,
            yaml_sections=self._yaml_sections,
            user_name=auth.user_name,
            translator=self.translator,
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

    def _web_tls(self, section: dict, network: bool) -> tuple[tuple[Path, Path] | None, bool]:
        """(the certificate and key files the status API speaks HTTPS with, or None; whether
        the certificate was wanted but cannot be had). HTTPS is on while the API listens on the
        network or has a certificate of its own, unless `web.tls` is off. A certificate of
        its own is only read; the made one lives in `<config>/tls/`."""
        from confluxius.web import tls as certificates

        self.tls = {"enabled": False, "generated": False, "fingerprint": None, "fallback": False}
        own = bool(section["tls_cert"]) and bool(section["tls_key"])
        if not section["tls"] or not (network or own):
            return None, False
        base = self.config_file.parent
        now = self.clock.utc_now()
        try:
            if own:
                found = certificates.load_certificate(
                    base / section["tls_cert"], base / section["tls_key"], now
                )
            else:
                found = certificates.ensure_certificate(
                    base / "tls", certificates.local_names(section["allowed_hosts"]), now
                )
        except (certificates.TlsError, OSError) as error:
            code = error.code if isinstance(error, certificates.TlsError) else type(error).__name__
            log.warning(
                "tls_unavailable: %s; the status API listens on 127.0.0.1 without TLS", code
            )
            self.tls["fallback"] = True
            return None, True
        self.tls = {
            "enabled": True,
            "generated": found.generated,
            "fingerprint": found.fingerprint,
            "fallback": False,
        }
        if found.generated:
            log.info(
                "tls_certificate_created: a self-signed certificate for %s", ", ".join(found.names)
            )
        log.info("tls_certificate: sha256=%s", found.fingerprint)
        return (found.cert, found.key), False

    def _log_binding(
        self,
        configured: str,
        host: str,
        network: bool,
        setup_mode: bool,
        tls: bool,
        tls_fallback: bool,
    ) -> None:
        self.binding = {
            "network_binding": network,
            "binding_fallback": host != configured,
            "setup_mode": setup_mode,
            "tls": tls,
            "tls_fallback": tls_fallback,
        }
        if setup_mode:
            log.warning(
                "web_setup_from_network: the status API listens on %s and serves only the first"
                " setup (one-time code in %s) until the first user exists",
                host,
                self.platform.data_dir / SETUP_CODE_FILE,
            )
        elif network:
            log.warning(
                "web_network_binding: the status API listens on %s with login%s; use this only in a"
                " trusted home network, never open the port to the internet",
                host,
                " and a self-signed certificate" if tls else " (no TLS)",
            )
        elif host != configured and not tls_fallback:
            log.warning(
                "auth_required_for_network: web.host %s needs a user; listening on %s only"
                " (one-time setup code in %s)",
                configured,
                host,
                self.platform.data_dir / SETUP_CODE_FILE,
            )
        elif (
            self.auth is not None
            and self.auth.available
            and not self.auth.enforcing
            and self.settings["control"]["active"]
        ):
            log.warning("auth_not_set_up: control.active is on but no user exists; no command")

    async def _open_auth(self) -> None:
        """Open auth.db for the login of the status API. A failure leaves the API open on
        loopback only (a network host falls back to 127.0.0.1); the file stays where it is."""
        if not (self.start_web and self.settings["web"]["enabled"]):
            return
        settings = AuthSettings.from_settings(self.settings["auth"], self.settings["web"])
        path = self.platform.data_dir / AUTH_DB
        database: Database | None = Database(
            path,
            migrations=AUTH_MIGRATIONS,
            thread_name="confluxius-auth-db",
            recover=False,
            synchronous="FULL",
        )
        assert database is not None
        try:
            await database.open(self.clock.utc_now())
        except (SchemaTooNew, sqlite3.Error, OSError) as error:
            log.warning("cannot open auth %s: %s; login is unavailable", path, type(error).__name__)
            database = None
        self._auth_db = database
        self.auth = AuthService(
            database,
            self.clock,
            session_hours=settings.session_hours,
            data_dir=self.platform.data_dir,
            log_code=running_in_container(),
            web_port=int(self.settings["web"]["port"]),
        )
        if self.backup_keeper is not None:
            self.auth.password_seen = self.backup_keeper.password_seen
        if self.backup is not None:
            self.auth.key_renewed = self.backup.key_renewed
        await self.auth.start()
        self._build_restore()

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

    async def _close_auth(self, deadline: float | None = None) -> None:
        database, self._auth_db = self._auth_db, None
        if database is not None:
            await self._close(database, deadline)

    async def _stop_web(self, budget: float) -> None:
        """Ask the server to exit and give it `budget` seconds; cancel it only after that."""
        group = self.groups.get("web")
        if group is None or self.web is None:
            return
        self.web.request_exit()
        waiter = asyncio.ensure_future(group.wait())
        try:
            done, _ = await asyncio.wait({waiter}, timeout=budget)
            if not done:
                log.error("web server did not stop within %.1f s", budget)
                await group.stop(0.1)
        except Exception as error:  # noqa: BLE001 - a failing web stop must not block the rest
            log.error("cannot stop group web: %s", type(error).__name__)
        finally:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)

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
        self._prepare_resources(resources, candidates)
        self._resource_entries = {entry["id"]: entry for entry in resources}
        self.load_monitor = LoadMonitor(self._resource_info)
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
        readers = self._reader_addressing()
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
        for status in host.status():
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

    async def _load_history_exports(self) -> None:
        if self.history_exports is None:
            return
        try:
            await self.history_exports.load()
        except Exception as error:  # noqa: BLE001
            # only these targets stop, not the platform
            log.error("history export positions cannot be loaded: %s", type(error).__name__)
            self.history_exports = None

    def _history_exports_changed(self) -> None:
        """A change of the registry may change what a target gets. One check per turn of the
        loop is enough: a discovery changes many entities at once."""
        if self.history_exports is None or self._exports_check_waiting:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._check_history_exports()
            return
        self._exports_check_waiting = True
        loop.call_soon(self._check_history_exports)

    def _check_history_exports(self) -> None:
        self._exports_check_waiting = False
        if self.history_exports is None:
            return
        try:
            self.history_exports.reconcile()
        except Exception as error:  # noqa: BLE001 - a change of the registry must go on
            log.error("history export check failed: %s", type(error).__name__)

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
            connection=self._connection_for(entry, known),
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
            HostWritePoints(self.registry, host, self.control),
            HostExecutor(self.registry, host, self.control),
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
            lambda: None if self.notifications is None else self.notifications.settings,
            ChannelSender.for_version(__version__),
            lambda: self.resources,
        )
        self.automation = AutomationEngine(
            clock=self.clock,
            bus=self.bus,
            readings=StateReadings(self.states, self.registry),
            resolver=OutputResolver(self.registry, host),
            submitter=CommandSubmitter(manager),
            calendar=lambda: self.sun_calendar,
            zone=lambda: _user_zone(self._location) or UTC,
            control_active=lambda: self.control.active,
            night=self._is_night,
            messenger=self.automation_messenger,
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

    def _start_notifications(self, host: PluginHost) -> None:
        """Watch the chosen devices; a probe and a platform in diagnose mode watch nothing."""
        if self.resources is None or self._only_instance is not None:
            return
        facts = PlatformFacts(
            self.clock,
            host=host,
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

    def _notification(self, kind: Kind, notice: OutageNotice) -> NotificationText:
        """The text of a notification, with the times as the clock of the place shows them."""
        assert self.notifications is not None
        moment = self.notifications.moment
        return message_of(
            kind,
            notice.names,
            moment(notice.started),
            None if notice.ended is None else moment(notice.ended),
            notice.last_value,
            now=self.clock.utc_now(),
            # without a place: the zone of the machine
            zone=_user_zone(self._location) or datetime.now().astimezone().tzinfo or UTC,
            language=str(self.settings["language"]),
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
        """Take over saved master data while the platform runs: name, language and place."""
        for key in ("name", "language"):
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

    def _reader_addressing(self) -> dict[str, str]:
        """Adapter name -> addressing of its point reader; adapters without a reader are absent."""
        found: dict[str, str] = {}
        for name, adapter in self.adapters.items():
            try:
                reader = adapter.reader(name)
            except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
                log.error("adapter %s: reader failed: %s", name, type(error).__name__)
                continue
            if reader is not None:
                found[name] = reader.addressing
        return found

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
        return tuple(profile_checks(index, entry, profiles, self._resource_adapters, readers))

    def _prepare_resources(self, entries: list[dict], candidates: list[Candidate]) -> None:
        """Register the configured resources and create one adapter object per protocol plugin.

        A rejected or unusable resource only produces log entries; the platform keeps running."""
        manager = ResourceManager(self.clock, self.bus)
        self.resolver = Resolver()
        self.adapters = {}
        for candidate in candidates:
            manifest = candidate.manifest
            if (
                not candidate.accepted
                or manifest is None
                or manifest.kind is not PluginKind.PROTOCOL
                or candidate.plugin_class is None
            ):
                continue
            try:
                adapter = candidate.plugin_class()
            except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
                log.error(
                    "adapter plugin %s cannot be created: %s", manifest.id, type(error).__name__
                )
                continue
            for name in manifest.provides_adapters:
                self.adapters.setdefault(name, adapter)
        self._resource_adapters = {entry["id"]: entry["adapter"] for entry in entries}
        self.resource_kinds = {entry["id"]: entry["kind"] for entry in entries}
        self._rejected_resources = set()
        for entry in entries:
            try:
                self._add_resource(manager, entry)
            except ResourceError as error:
                log.error("resource %s rejected: %s", entry["id"], error.code)
                self._rejected_resources.add(entry["id"])
                continue
            if entry["adapter"] and entry["adapter"] not in self.adapters:
                log.error("resource %s: adapter %s is not available", entry["id"], entry["adapter"])
        self.resources = manager

    def _add_resource(self, manager: ResourceManager, entry: dict) -> None:
        """Register one resource entry, or borrow it when the probe was lent its session."""
        lent = self._lent.get(entry["id"])
        if lent is not None:
            manager.lend(resource_spec(entry), lent)
            return
        spec, transports, broker = self._resource_parts(entry)
        manager.register(spec, transports, broker=broker)

    def _resource_parts(self, entry: dict):
        """Spec, transports and broker of one resource entry; `ResourceError` if it is unusable."""
        assert self.resolver is not None
        spec = resource_spec(entry)
        broker = None
        if spec.kind is ResourceKind.MQTT:
            adapter = self.adapters.get(entry["adapter"])
            if adapter is None or not _offers_broker(adapter):
                raise ResourceError("adapter_unavailable")
            broker = broker_factory(adapter, entry["adapter"], spec)
        return spec, create_transports(entry, self.clock, self.resolver), broker

    @asynccontextmanager
    async def probe_server(
        self, adapter_name: str, address: str, port: int, host: str
    ) -> AsyncIterator[ManagedConnection]:
        """A connection of its own for one test of a server target: to the checked `address`,
        naming the typed `host`. It lies in a manager of its own, so it neither collides with
        a resource of the platform at the same server nor shows up anywhere."""
        adapter = self.adapters.get(adapter_name)
        if adapter is None or self.resolver is None:
            raise ToolError("setup_unavailable")
        entry, issues = validate(
            RESOURCE_SCHEMA,
            {
                "id": PROBE_SERVER,
                "kind": "http",
                "adapter": adapter_name,
                "host": address,
                "port": port,
                "response_timeout_seconds": PROBE_SERVER_SECONDS,
            },
        )
        if issues:
            raise ToolError("invalid_parameter")
        spec = replace(resource_spec(entry), peer=peer_of({**entry, "host": host}))
        manager = ResourceManager(self.clock, EventBus())
        try:
            await manager.add(spec, create_transports(entry, self.clock, self.resolver))
            yield ManagedConnection(
                manager,
                spec.id,
                PROBE_SERVER,
                adapter_name,
                adapter,
                DeviceTiming(response_timeout=PROBE_SERVER_SECONDS),
            )
        finally:
            await manager.remove(spec.id, PROBE_CLOSE_SECONDS)

    async def start_integration(self, resource_id: str | None, integration_id: str) -> str:
        """Live hook of the device wizard: take the new resource and integration from the active
        configuration version and start them while the platform runs."""
        host, manager, versions = self.plugins, self.resources, self.config_versions
        if host is None or manager is None or versions is None or self.resolver is None:
            raise LiveStartError("not_available")
        config = await self._active_config(versions)
        index, entry = next(
            ((i, e) for i, e in enumerate(config["integrations"]) if e["id"] == integration_id),
            (0, None),
        )
        if entry is None:
            raise LiveStartError("start_failed")
        if resource_id is not None:
            await self._start_resource(manager, config, resource_id)
        known = {c.manifest.id: c for c in reversed(host.candidates()) if c.manifest is not None}
        instance = self._instance_config(index, entry, known, self._reader_addressing())
        target = _history_target(entry, known)
        if target is not None and self.history_exports is not None:
            self.history_exports.add(integration_id, target)  # before it can read
        status = await host.add_instance(instance)
        self.integration_entries[integration_id] = entry
        await asyncio.sleep(0)  # a startable instance begins its setup
        if status.state in (InstanceState.REJECTED, InstanceState.CONFIG_INVALID):
            code = "" if status.problem is None else status.problem.code
            raise LiveStartError(code if code.startswith("device_profile_") else "start_failed")
        return next(s.state for s in host.status() if s.instance_id == integration_id).value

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

    async def _start_resource(
        self, manager: ResourceManager, config: Mapping, resource_id: str
    ) -> None:
        """Open the resource of the configuration; `resource_busy` if it is open already."""
        resource = next((r for r in config["resources"] if r["id"] == resource_id), None)
        if resource is None:
            raise LiveStartError("start_failed")
        try:
            spec, transports, broker = self._resource_parts(resource)
            self._resource_entries[resource_id] = resource
            self._resource_adapters[resource_id] = resource["adapter"]
            status = await manager.add(spec, transports, broker=broker)
        except ResourceError as error:
            self._resource_entries.pop(resource_id, None)
            self._resource_adapters.pop(resource_id, None)
            busy = error.code == "duplicate_resource"
            raise LiveStartError("resource_busy" if busy else "resource_unavailable") from error
        if status is ResourceStatus.FAILED:
            log.warning("resource %s cannot be opened yet; it is retried", resource_id)

    async def stop_integration(self, resource_id: str | None, integration_id: str) -> None:
        """Stop the instance and close `resource_id` (undo of `start_integration`, or removal of a
        device; the caller says whether the resource is still needed by another instance)."""
        window = self.settings["plugins"]["stop_timeout_seconds"]
        if self.plugins is not None:
            await self.plugins.remove_instance(integration_id, self.clock.monotonic() + window)
        self.integration_entries.pop(integration_id, None)
        if resource_id is not None:
            if self.resources is not None:
                await self.resources.remove(resource_id, window)
            self._resource_entries.pop(resource_id, None)
            self._resource_adapters.pop(resource_id, None)

    def is_export_plugin(self, plugin: str) -> bool:
        """Whether the plugin with this id is an export target."""
        found = () if self.plugins is None else self.plugins.candidates()
        return any(
            c.manifest is not None
            and c.manifest.id == plugin
            and c.manifest.kind == PluginKind.EXPORT
            for c in found
        )

    def _peer(self, entry: Mapping) -> str:
        """The address of the connection of an integration entry; "" if it has none."""
        resource = self._resource_entries.get(_resource_of(entry))
        return "" if resource is None else peer_of(resource)

    def export_status(self, integration_id: str, plugin: str | None = None) -> dict[str, object]:
        """State and counters of an export instance, and how its broker connection is. With
        `plugin`: nothing, if the entry that runs under this id has another one."""
        entry = self.integration_entries.get(integration_id) or {}
        if plugin is not None and entry and entry["plugin"] != plugin:
            return {"state": None, "counters": {}, "peer": "", "connected": None}
        found = None
        if self.plugins is not None:
            found = next(
                (s for s in self.plugins.status() if s.instance_id == integration_id), None
            )
        wanted = _resource_of(entry)
        connected = None
        if self.resources is not None:
            connected = self.resources.broker_connected(wanted)
        return {
            "state": None if found is None else found.state.value,
            "counters": {} if found is None else dict(found.counters),
            "peer": self._peer(entry),
            "connected": connected,
        }

    def export_delivery(self, integration_id: str, plugin: str) -> dict[str, object] | None:
        """How far a target of this plugin has got that sends from the history, and which of
        the values meant for it the history never stores. None for any other plugin. A target
        that does not run, say until the restart, gets an entry that says nothing."""
        if self.plugins is None:
            return None
        manifest = next(
            (
                found.manifest
                for found in self.plugins.candidates()
                if found.manifest is not None and found.manifest.id == plugin
            ),
            None,
        )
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
            **delivery_of(self.plugins.describe(integration_id), self.clock.utc_now()),
            "peer": self._peer(entry),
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

    def _connection_for(self, entry: dict, known: dict[str, Candidate]) -> Connection | None:
        """The connection of one integration entry; None (with a log entry) if it is unusable."""
        wanted = entry["connection"]
        resource = wanted["resource"]
        candidate = known.get(entry["plugin"])
        if (
            not resource
            or not entry["enabled"]
            or candidate is None
            or not candidate.accepted
            or candidate.manifest is None
            or self.resources is None
        ):
            return None
        adapter_name = self._resource_adapters.get(resource, "")
        adapter = self.adapters.get(adapter_name)
        if resource in self._rejected_resources:
            # the connection still exists; its transactions answer resource_unavailable
            log.error("integration %s: no usable connection (resource_unavailable)", entry["id"])
        else:
            reason = None
            if adapter_name and adapter is None:
                reason = "adapter_unavailable"
            elif adapter_name and adapter_name not in candidate.manifest.adapters:
                reason = "adapter_mismatch"
            if reason is not None:
                log.error("integration %s: no usable connection (%s)", entry["id"], reason)
                return None
        timeout = wanted["response_timeout_seconds"]
        # a target that sends from the history is no device: a database answers after it has
        # written, which takes longer than a device on a bus gets
        long_answers = candidate.manifest.reads_history
        if long_answers and timeout is None:
            timeout = max(self._resource_timeout(resource), EXPORT_RESPONSE_TIMEOUT)
        pause = wanted["min_pause_seconds"]
        if pause is None:  # the entry names none: the profile may ask for one
            pause = variant_pause(candidate.profiles, entry["profile"], entry["variant"]) or 0.0
        timing = DeviceTiming(
            response_timeout=timeout,
            min_pause=pause,
            extends_transaction=long_answers,
        )
        self._register_night_rule(entry, resource, str(wanted["address"]))
        return ManagedConnection(
            self.resources, resource, str(wanted["address"]), adapter_name, adapter, timing
        )

    def _resource_timeout(self, resource_id: str) -> float:
        """The response timeout of a resource; 0 for one that was rejected."""
        try:
            return self.resources.spec(resource_id).limits.response_timeout
        except ResourceError:
            return 0.0

    def _adapter_of_resource(self, resource_id: str) -> str | None:
        if self.resources is None:
            return None
        try:
            return self.resources.spec(resource_id).adapter
        except ResourceError:
            return None

    def _resource_info(self, resource: str) -> ResourceInfo | None:
        """Kind and baudrate of a resource for the load check; None for kinds that are not
        checked (mqtt, serial_stream) and unknown resources."""
        entry = self._resource_entries.get(resource)
        if entry is None:
            return None
        kind = entry["kind"]
        if kind == "serial":
            return ResourceInfo("serial", entry["baudrate"])
        if kind == "tcp":
            return ResourceInfo("tcp", entry["baudrate"] if is_serial_bus(entry) else None)
        if kind == "http":
            return ResourceInfo("http", None)
        return None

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

    def _register_night_rule(self, entry: dict, resource: str, address: str) -> None:
        """A device that is dark at night is expected to be offline between the sun times."""
        availability = entry["availability"]
        location = self._location
        if self.resources is None:
            return
        if not availability["offline_at_night"]:
            self._drop_night_rule(resource, address)
            return
        if None in (location.get("latitude"), location.get("longitude"), location.get("timezone")):
            log.warning("integration %s: night rule not registered (no_location)", entry["id"])
            return
        if self.sun_calendar is None:
            log.warning("integration %s: night rule not registered (timezone_unknown)", entry["id"])
            return
        try:
            rule = NightRule(
                lambda: self.sun_calendar,
                after_sunset_minutes=availability["after_sunset_minutes"],
                before_sunrise_minutes=availability["before_sunrise_minutes"],
            )
            self.resources.health(resource).expect_offline(address, rule)
        except ResourceError as error:
            # a rejected resource is not registered
            log.warning("integration %s: night rule not registered (%s)", entry["id"], error.code)

    def _drop_night_rule(self, resource: str, address: str) -> None:
        """The instance was started again without the setting: the rule it had before goes."""
        if self.resources is None:
            return
        try:
            self.resources.health(resource).expect_offline(address, None)
        except ResourceError:
            return  # a rejected resource has no rules

    async def _close_resources(self, deadline: float) -> None:
        try:
            if self.resources is not None:
                await self.resources.close(deadline)
        except Exception as error:  # noqa: BLE001 - a failing manager must not block the rest
            log.error("cannot close resources: %s", type(error).__name__)
        finally:
            if self.resolver is not None:
                self.resolver.close()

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
        """Open the database and load registry and last states; failures select diagnose mode."""
        path = self.platform.data_dir / "confluxius.db"
        database = Database(path)
        try:
            opened = await database.open(self.clock.utc_now())
        except SchemaTooNew as error:
            log.error(
                "database schema %d is newer than this version supports (%d); "
                "starting in diagnose mode",
                error.found,
                error.supported,
            )
            self.mode = Mode.DIAGNOSE
            return
        except (sqlite3.Error, OSError) as error:
            log.error("cannot open database %s: %s", path, type(error).__name__)
            self.mode = Mode.DIAGNOSE
            return
        if opened.recovered_from is not None:
            log.error(
                "database was damaged and moved to %s; starting with empty history",
                opened.recovered_from,
            )
        try:
            store = MetadataStore(database)
            registry = Registry(self.catalog, store)
            devices, entities = await store.load()
            registry.load(devices, entities)
            sources = SourceSelector(
                self.clock, self.bus, hold_seconds=self.settings["state"]["source_hold_seconds"]
            )
            sources.load(registry.entities())
            states = StateManager(
                self.clock,
                self.bus,
                stale_factor=self.settings["state"]["stale_factor"],
                restore_grace_seconds=self.settings["scheduler"]["restore_grace_seconds"],
                observer=sources.observe,
            )
            state_store = StateStore(database)
            # an earlier version may have stored a state for a button
            buttons = {r.uid for r in registry.entities() if not is_value(r.description)}
            states.restore(s for s in await state_store.load() if s.entity_uid not in buttons)
        except RegistryError as error:
            log.error("cannot load the registry: %s", error.code)
            await self._fall_back_to_diagnose(database)
            return
        except (sqlite3.Error, OSError, ValueError, TypeError) as error:
            log.error("cannot load stored data: %s", type(error).__name__)
            await self._fall_back_to_diagnose(database)
            return
        except BaseException:
            await self._close(database)
            raise
        self.registry = registry
        self.sources = sources
        self.states = states
        self.database = database
        self._state_store = state_store
        self._start_history(database, registry)
        await self._load_history_exports()
        await self._start_statistics(database, registry)
        await self._open_closings()
        await self._open_series()
        await self._open_commands()
        self._build_backup()
        await self._open_config_versions()

    def _start_history(self, database: Database, registry: Registry) -> None:
        """Build the raw history services; the group starts them with the state group."""
        settings = HistorySettings.from_settings(self.settings["storage"]["history"])
        if not settings.enabled:
            return
        for index in ignored_thresholds(self.settings["storage"]["history"]):
            log.warning(
                "storage.history.rules[%d]: threshold has no effect without strategy on_change",
                index,
            )
        store = HistoryStore(database)
        resolver = PolicyResolver(
            settings, lambda key: self.catalog.measurement_classes.get(key).counter
        )

        def keep_days_for(uid: str) -> int:
            subject = subject_for(registry, uid)
            return settings.raw_days if subject is None else resolver.resolve(subject).keep_days

        self.history_store = store
        self.history_keep_days = keep_days_for
        self.history_writer = HistoryWriter(
            clock=self.clock,
            bus=self.bus,
            registry=registry,
            store=store,
            resolver=resolver,
            bundle_seconds=settings.bundle_seconds,
        )
        self.history_cleaner = HistoryCleaner(
            clock=self.clock,
            store=store,
            settings=settings,
            keep_days_for=keep_days_for,
            tz=self.user_zone,
        )
        self.history_exports = HistoryExports(
            database,
            registry,
            self.history_writer.settle,
            owner=lambda uid: None if self.plugins is None else self.plugins.device_owner(uid),
        )
        self.never_recorded = NeverRecorded(
            self.history_exports,
            registry,
            resolver,
            lambda uid: None if self.plugins is None else self.plugins.device_owner(uid),
        )
        registry.add_listener(self._history_exports_changed)

    async def _start_statistics(self, database: Database, registry: Registry) -> None:
        """Build the hourly statistics service; the group starts it with the state group."""
        settings = StatisticsSettings.from_settings(self.settings["storage"]["statistics"])
        if not settings.enabled:
            return

        def offset_for(timestamp: int) -> int:
            zone_of = self.user_zone()  # asked every time: the place may change
            if zone_of is None:
                return 0
            offset = datetime.fromtimestamp(timestamp, UTC).astimezone(zone_of).utcoffset()
            return 0 if offset is None else int(offset.total_seconds())

        store = StatisticsStore(database)
        stored_counters = await store.load_counters()
        self.statistics_store = store
        self.statistics_service = StatisticsService(
            clock=self.clock,
            bus=self.bus,
            registry=registry,
            store=store,
            offset_for=offset_for,
            flush_seconds=settings.flush_seconds,
            stored_counters=stored_counters,
        )

    async def _open_closings(self) -> None:
        """Open closings.db for the daily closings. They need the statistics; a failure
        leaves the platform running without them."""
        settings = ClosingsSettings.from_settings(self.settings["storage"]["closings"])
        if not settings.enabled:
            return
        path = self.platform.data_dir / CLOSINGS_DB
        database = Database(
            path,
            migrations=CLOSINGS_MIGRATIONS,
            thread_name="confluxius-closings-db",
            recover=False,
        )
        try:
            await database.open(self.clock.utc_now())
        except (SchemaTooNew, sqlite3.Error, OSError) as error:
            log.warning(
                "cannot open closings %s: %s; closings are unavailable", path, type(error).__name__
            )
            return
        self._closings_db = database
        self.closings = ClosingService(
            database,
            self.statistics_store,  # None: the closings stay readable, nothing is written
            clock=self.clock,
            assignment=lambda: assign(self.registry.entities()),
            calendar=self.balance_calendar,
            zone=lambda: self.user_zone() or UTC,
            settings=settings,
        )

    async def _open_series(self, directory: Path | None = None) -> None:
        """Open series.db for the versioned series (prices, forecasts), in the data directory
        unless a probe names another. A failure leaves the platform running without them:
        publishing and the API answer `series_unavailable`."""
        settings = SeriesSettings.from_settings(self.settings["storage"]["series"])
        if not settings.enabled:
            return
        path = (directory or self.platform.data_dir) / SERIES_DB
        database = Database(
            path,
            migrations=SERIES_MIGRATIONS,
            thread_name="confluxius-series-db",
            recover=False,
            throwaway=directory is not None,
        )
        try:
            await database.open(self.clock.utc_now())
        except (SchemaTooNew, sqlite3.Error, OSError) as error:
            log.warning(
                "cannot open series %s: %s; series are unavailable", path, type(error).__name__
            )
            self.series_failed = True
            return
        self._series_db = database
        self.series = SeriesService(database, clock=self.clock, settings=settings)

    async def _open_commands(self) -> None:
        """Open the command log and recover what an earlier process left open, before anything
        can be accepted. A failure switches only the command core off; the file stays where it
        is. Nothing in 8a writes to a device."""
        settings = CommandsSettings.from_settings(self.settings["control"])
        if not settings.enabled:
            return
        path = self.platform.data_dir / COMMANDS_DB
        database = Database(
            path,
            migrations=COMMANDS_MIGRATIONS,
            thread_name="confluxius-commands-db",
            recover=False,
            synchronous="FULL",
        )
        try:
            await database.open(self.clock.utc_now())
        except (SchemaTooNew, sqlite3.Error, OSError) as error:
            log.warning(
                "cannot open command log %s: %s; commands are unavailable",
                path,
                type(error).__name__,
            )
            self.commands = CommandManager(
                database=None,
                clock=self.clock,
                settings=settings,
                targets=NoWritePoints(),
            )
            return
        manager = CommandManager(
            database=database,
            clock=self.clock,
            settings=settings,
            targets=NoWritePoints(),
        )
        recovered = await manager.start()
        if recovered["failed"] or recovered["unknown"]:
            log.warning(
                "commands left open by the last run: %d never sent, %d of unknown outcome",
                recovered["failed"],
                recovered["unknown"],
            )
        self._commands_db = database
        self.commands = manager

    def _build_backup(self) -> None:
        """The backup: always there, also to be started by hand; whether it runs on its own
        is a setting. An unusable target stops only the backup."""
        data_dir = self.platform.data_dir
        self.backup_keeper = BackupKeeper(data_dir, self.clock)
        section = self.settings["storage"]["backup"]
        if section["include_secrets"]:
            log.warning("backup include_secrets has no effect")
        settings = BackupSettings.from_settings(section)
        target = settings.target or self.platform.backup_dir
        create = settings.target is None and self.platform.creates_backup_dir
        self.backup_notices = SystemNotices(
            self.clock,
            ChannelSender.for_version(__version__),
            lambda: None if self.notifications is None else self.notifications.settings,
            language=lambda: str(self.settings["language"]),
            translator=self.translator,
        )
        self.backup = BackupService(
            clock=self.clock,
            data_dir=data_dir,
            config_dir=self.config_file.parent,
            config_name=self.config_file.name,
            settings=settings,
            target=target,
            create_target=create,
            keeper=self.backup_keeper,
            tz=self.user_zone,
            version=__version__,
            grace_seconds=self.settings["scheduler"]["time_sync_grace_seconds"],
            notify=self.backup_notices.backup_changed,
            after=self._copy_backup,
        )
        service = self.backup
        self.backup_copier = BackupCopier(
            self.clock,
            RemoteCopy(data_dir),
            RemoteSettings.from_settings(section.get("remote")),
            keep=lambda: service.keep,
            newest=service.newest,
            available=remote_available(),
            notify=self.backup_notices.backup_changed,
        )
        # a network drive whose server is off must not hold up the start: each look at the
        # folder waits two seconds at most, the leftovers go with the next backup
        bounded(f"leftovers:{target}", lambda: remove_leftovers(data_dir, target), None)
        if not settings.enabled:
            return
        reason = self.backup.target_check()
        if reason is not None:
            log.warning("backup target unusable: %s; no backups are made", reason)
            return
        if self.backup.same_device():
            log.warning(
                "backup target is on the same device as the data directory;"
                " a failing disk takes both"
            )

    async def _copy_backup(self, path: Path, now: datetime) -> None:
        if self.backup_copier is not None:
            await self.backup_copier.after_backup(path, now)

    async def _close_backup(self, deadline: float) -> None:
        """End a backup under way; what it has not finished is removed."""
        if self.backup_copier is not None:
            await self.backup_copier.close()
        if self.backup is not None:
            await self.backup.close(deadline - self.clock.monotonic())
        if self.backup_notices is not None:
            await self.backup_notices.close()

    async def _close_commands(self, deadline: float | None = None) -> None:
        manager, self.commands = self.commands, None
        database, self._commands_db = self._commands_db, None
        if manager is not None:
            await manager.stop()
        if database is not None:
            await self._close(database, deadline)

    async def _close_series(self, deadline: float | None = None) -> None:
        database, self._series_db = self._series_db, None
        self.series = None
        if database is not None:
            await self._close(database, deadline)

    async def _close_closings(self, deadline: float | None = None) -> None:
        database, self._closings_db = self._closings_db, None
        self.closings = None
        if database is not None:
            await self._close(database, deadline)

    def _drop_statistics(self) -> None:
        if self.statistics_service is not None:
            self.statistics_service.discard()
        self.statistics_store = self.statistics_service = None

    def _flush_statistics(self) -> None:
        if self.statistics_service is None:
            return
        try:
            self.statistics_service.drain_and_flush()
        except Exception as error:  # noqa: BLE001 - saving must never block the stop
            log.error("cannot save the statistics: %s", type(error).__name__)

    def _drop_history(self) -> None:
        if self.history_writer is not None:
            self.history_writer.discard()
        self.history_store = self.history_writer = self.history_cleaner = None
        self.history_keep_days = None
        self.history_exports = None

    def _flush_history(self) -> None:
        if self.history_writer is None:
            return
        try:
            self.history_writer.drain_and_flush()
        except Exception as error:  # noqa: BLE001 - saving must never block the stop
            log.error("cannot save the history: %s", type(error).__name__)

    async def _open_config_versions(self) -> None:
        """Open config.db and the version store. A failure leaves the platform running with
        what read_config loaded: the versions are then unavailable, not a reason to diagnose."""
        path = self.platform.data_dir / CONFIG_DB
        database = Database(path, migrations=CONFIG_MIGRATIONS, thread_name="confluxius-config-db")
        try:
            opened = await database.open(self.clock.utc_now())
        except (SchemaTooNew, sqlite3.Error, OSError) as error:
            log.warning(
                "cannot open configuration versions %s: %s; versions are unavailable",
                path,
                type(error).__name__,
            )
            return
        source = self._active_source
        restore = source.backup if source is not None and source.source == "backup" else None
        if opened.recovered_from is not None:
            log.error("config.db was damaged and moved to %s", opened.recovered_from)
            if restore is None:
                restore = await asyncio.to_thread(newest_backup, self.platform.data_dir)
                if restore is None and (source is None or source.source != "lost"):
                    log.error(
                        "configuration versions are unreadable and there is no backup;"
                        " the running configuration stays as loaded (config_versions_lost)"
                    )
        versions = ConfigVersions(
            database,
            self.clock,
            config_file=self.config_file,
            data_dir=self.platform.data_dir,
            loaded_revision=self.loaded_revision,
        )
        versions.add_activation_listener(self._apply_releases)
        versions.add_activation_listener(self._apply_automations)
        versions.add_activation_listener(self._apply_notifications)
        try:
            await versions.start(restore=restore)
        except (sqlite3.Error, OSError, ValueError) as error:
            log.warning(
                "cannot read configuration versions: %s; versions are unavailable",
                type(error).__name__,
            )
            await self._close(database)
            return
        except BaseException:
            await self._close(database)
            raise
        self._config_db = database
        self.config_versions = versions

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
            service.start_withdrawal(instance_id, device_key)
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
                service.start_withdrawal(*device)

    async def _close_config_versions(self, deadline: float | None = None) -> None:
        if self._integrations is not None:  # while the versions can still be written
            budget = WITHDRAW_STOP_SECONDS
            if deadline is not None:
                budget = max(0.1, (deadline - self.clock.monotonic()) / 2)
            await self._integrations.close(budget)
        database, self._config_db = self._config_db, None
        self.config_versions = None
        self._integrations = None
        if database is not None:
            await self._close(database, deadline)

    async def _fall_back_to_diagnose(self, database: Database) -> None:
        await self._close(database)
        await self._close_config_versions()
        await self._close_closings()
        await self._close_series()
        await self._close_commands()
        self.database = None
        self._state_store = None
        self._drop_history()
        self._drop_statistics()
        self.mode = Mode.DIAGNOSE

    async def _close(self, database: Database, deadline: float | None = None) -> None:
        timeout = None if deadline is None else max(0.1, deadline - self.clock.monotonic())
        try:
            await database.close(timeout)
        except Exception as error:  # noqa: BLE001 - closing must not hide the original problem
            log.error("cannot close database: %s", type(error).__name__)

    def balance_calendar(self) -> SunCalendar | None:
        """A sun calendar of the configured place for one balance request: the request
        runs in the database thread and must not share the cache of the schedules."""
        return _sun_calendar(self._location)

    def user_zone(self) -> tzinfo | None:
        """The configured time zone; None without one."""
        return _user_zone(self.settings["location"])

    async def _check_balance_periodically(self) -> None:
        """Log what keeps the balance from being complete, each finding once: devices
        register after the start, so the check waits and repeats."""
        logged: set[str] = set()
        while True:
            await self.clock.sleep(BALANCE_CHECK_SECONDS)
            try:
                lines = self._balance_findings()
            except Exception as error:  # noqa: BLE001 - the check must not stop the recording
                log.error("balance check failed: %s", type(error).__name__)
                continue
            for line in lines:
                if line not in logged:
                    logged.add(line)
                    log.warning("%s", line)

    async def _check_export_selections_periodically(self) -> None:
        """Name, once each, the device ids of an export selection that no device has: with
        the switch on, a mistyped id lets the device it means send everything."""
        logged: set[tuple[str, str]] = set()
        while True:
            await self.clock.sleep(SELECTION_CHECK_SECONDS)
            try:
                found = self._unknown_selected_devices()
            except Exception as error:  # noqa: BLE001 - the check must not stop the recording
                log.error("export selection check failed: %s", type(error).__name__)
                continue
            for instance, uid, new_devices in found:
                if (instance, uid) not in logged:
                    logged.add((instance, uid))
                    log.warning(
                        "export_selection of %s names %s, but no device has this id; a"
                        " device without an entry follows new_devices (%s)",
                        instance,
                        uid,
                        "sent" if new_devices else "not sent",
                    )

    def _unknown_selected_devices(self) -> list[tuple[str, str, bool]]:
        """(instance, device id, new_devices) for every id of a selection no device has."""
        known = {device.uid for device in self.registry.devices()}
        found = []
        for instance, entry in self.integration_entries.items():
            selection = entry.get("export_selection")
            if not selection or not self.is_export_plugin(entry["plugin"]):
                continue
            found += [
                (instance, uid, selection["new_devices"])
                for uid in selection.get("devices", {})
                if uid not in known
            ]
        return found

    def _balance_findings(self) -> list[str]:
        assignment = assign(self.registry.entities())
        lines = []
        if assignment.missing:
            lines.append("balance: missing roles " + ", ".join(assignment.missing))
        for finding in assignment.findings:
            lines.append(f"balance: {finding.code} {finding.entity_uid} {finding.detail}".strip())
        for found in assignment.sources.values():
            for source in found:
                if self.plugins is None or self.plugins.device_owner(source.device_uid) is None:
                    lines.append(f"balance: source_not_present {source.entity_uid}")
        if self.plugins is not None:
            for role in self.plugins.role_findings():
                lines.append(
                    f"balance: {role.code} {role.instance} {role.device_key} {role.point}"
                    f" {role.reason}".strip()
                )
        return lines

    async def _save_states_periodically(self) -> None:
        interval = self.settings["storage"]["state_save_minutes"] * 60
        while True:
            await self.clock.sleep(interval)
            self._save_states()

    def _save_states(self) -> None:
        if self._state_store is None:
            return
        try:
            self._state_store.save(self.states.all())
        except Exception as error:  # noqa: BLE001 - saving must never kill the loop or the stop
            log.error("cannot save states: %s", type(error).__name__)

    async def _close_storage(self, deadline: float) -> None:
        await self._close_config_versions(deadline)
        await self._close_closings(deadline)
        await self._close_series(deadline)
        await self._close_commands(deadline)
        if self.database is None:
            return
        self._flush_statistics()
        self._flush_history()
        self._save_states()
        await self._close(self.database, deadline)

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
        metrics = {
            "mode": self.mode.value if self.mode else None,
            "uptime_seconds": round(self.uptime(), 1),
            **self.lag.snapshot(),
        }
        if self.resources is not None:
            info = self.resources.info()
            metrics["bus_transactions"] = sum(r.transactions for r in info)
            metrics["resources"] = [
                {
                    "id": r.id,
                    "status": r.status,
                    "waiting": r.waiting,
                    "dropped_overdue": r.dropped_overdue,
                    "transactions": r.transactions,
                    "connections": r.connections,
                    "messages": r.messages,
                    "sent": r.sent,
                    "dropped": r.dropped,
                }
                for r in info
            ]
        if self.scheduler is not None:
            metrics["scheduler"] = {
                instance: {
                    group: {
                        "runs": stats.runs,
                        "skipped": stats.skipped,
                        "errors": stats.errors,
                        "expected_offline_failures": stats.expected_offline_failures,
                        "postprocess_errors": stats.postprocess_errors,
                    }
                    for group, stats in groups.items()
                }
                for instance, groups in self.scheduler.all_stats().items()
            }
        if self.database is not None:
            metrics["db_failed_writes"] = self.database.failed_writes
            with contextlib.suppress(OSError):
                metrics["db_bytes"] = self.database.size_bytes()
        return metrics

    @staticmethod
    def _store_metrics(metrics: dict, temporary: Path, target: Path, failing: bool) -> bool:
        """Write the metrics file; logs when writing starts to fail or works again. Returns
        whether writing is failing now."""
        try:
            temporary.write_text(json.dumps(metrics), encoding="utf-8")
            os.replace(temporary, target)
        except OSError as error:
            if not failing:
                log.warning("cannot write metrics file %s: %s", target, type(error).__name__)
            return True
        if failing:
            log.info("metrics file %s is writable again", target)
        return False

    async def _write_metrics(self) -> None:
        """Publish runtime figures for an outside measurement; the first write marks readiness."""
        target = self.platform.data_dir / "metrics.json"
        temporary = target.with_suffix(".tmp")
        failing = False
        while True:
            failing = self._store_metrics(self._metrics(), temporary, target, failing)
            await self.clock.sleep(METRICS_INTERVAL)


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
