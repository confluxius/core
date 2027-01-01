"""AppStatus: the read-only view of the running App that the web layer asks for.

Every call reads the App's current attributes, because the App replaces its registry,
state manager and plugin host while it starts.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

import confluxius
from confluxius.computed_review import PLUGIN as COMPUTED
from confluxius.config import ConfigIssue
from confluxius.core.balance import (
    BalancePeriod,
    NowBalance,
    Spans,
    assign,
    balance_now,
    balance_periods,
)
from confluxius.core.bus import EventBus
from confluxius.core.closings import StoredClosing
from confluxius.core.display import EffectiveDisplay
from confluxius.core.energy import EnergyView
from confluxius.core.history import HistoryRead
from confluxius.core.registry import DeviceRecord, EntityRecord, RegistryError
from confluxius.core.state import State
from confluxius.core.statistics import PeriodStat, StatRow
from confluxius.core.supervisor import GroupState
from confluxius.energy_view import EnergyViews
from confluxius.plugin_api import API_VERSION
from confluxius.plugins.problems import PluginProblem
from confluxius.plugins.raw_values import raw_values_block
from confluxius.storage.history import ts_ms_of
from confluxius.web.provider import (
    BalanceAssignment,
    ConfigVersionStatus,
    GroupDiagnostics,
    Health,
    IntegrationInfo,
    PluginInfo,
    Problem,
    ResourceLoad,
    RoleProblem,
)
from confluxius.web.serialize import diagnostics_json

if TYPE_CHECKING:
    from confluxius.app import App

BAD_INSTANCE_STATES = {"failed", "rejected", "config_invalid", "retrying"}


def _config_problem(issue: ConfigIssue) -> Problem:
    return Problem(
        code=issue.code,
        params=dict(issue.params),
        message_key=issue.message_key,
        path=tuple(issue.path),
        file=issue.file,
        line=issue.line,
    )


def _plugin_problem(problem: PluginProblem) -> Problem:
    return Problem(code=problem.code, params=dict(problem.params), message_key=problem.message_key)


def _value_problems(host, instance_id: str, plugin: str) -> tuple[tuple[str, str], ...]:
    """Why values of a device have no result, as a computed or an MQTT device describes
    it."""
    if plugin not in (COMPUTED, "mqtt_device"):
        return ()
    problems = host.describe(instance_id).get("problems")
    if not isinstance(problems, Mapping):
        return ()
    return tuple(sorted((str(key), str(code)) for key, code in problems.items()))


_SERIAL_KINDS = frozenset({"serial", "serial_stream"})
_NETWORK_KINDS = frozenset({"tcp", "http", "mqtt", "multicast"})


def attachment_of(resource: str | None, kinds: Mapping[str, str]) -> str:
    """How a device is attached, from the kind of its resource: `serial`, `network`,
    `bluetooth` or `unknown` (no resource, or one of another kind)."""
    kind = kinds.get(resource or "")
    if kind == "bluetooth":
        return "bluetooth"
    if kind in _SERIAL_KINDS:
        return "serial"
    return "network" if kind in _NETWORK_KINDS else "unknown"


class AppStatus:
    def __init__(self, app: App) -> None:
        self._app = app
        self._energy = EnergyViews(
            statistics=lambda: app.statistics_store,
            history=lambda: app.history_store,
            entities=lambda: app.registry.entities(),
            calendar=app.balance_calendar,
            place=lambda: app.settings["location"],
            zone=app.user_zone,
            clock=app.clock,
            write_delay=self._statistics_delay,
        )

    def _statistics_delay(self) -> float:
        service = self._app.statistics_service
        return 0.0 if service is None else service.flush_seconds

    @property
    def bus(self) -> EventBus:
        return self._app.bus

    def health(self) -> Health:
        app = self._app
        groups = {
            name: group.state.value for name, group in {**app.core_groups, **app.groups}.items()
        }
        uptime = app.uptime()
        database = None
        if app.database is not None:
            database = {"failed_writes": app.database.failed_writes}
            try:
                database["bytes"] = app.database.size_bytes()
            except OSError:
                pass
        return Health(
            status=self._status(groups),
            mode=app.mode.value if app.mode is not None else None,
            version=confluxius.__version__,
            plugin_api_version=API_VERSION,
            started_at=app.clock.utc_now() - timedelta(seconds=uptime),
            uptime_seconds=round(uptime, 1),
            groups=groups,
            loop=app.lag.snapshot(),
            database=database,
            config_problems=tuple(_config_problem(issue) for issue in app.issues),
            time_state=None if app.time_watch is None else app.time_watch.state,
            last_jump=None if app.time_watch is None else app.time_watch.last_jump,
            load=self._load(),
            config_version=self._config_version(),
            history=self._history_counters(),
            statistics=self._statistics_counters(),
            backup=None if app.backup is None else app.backup.status(),
            commands=None if app.commands is None else app.commands.status(),
            auth=None if app.auth is None else self._auth_status(app),
            series=self._series_status(),
        )

    @staticmethod
    def _auth_status(app) -> dict[str, object]:
        """The login block with how the API is bound; the open setup ends with the first user."""
        status = {**app.auth.status(), **app.binding}
        status["setup_mode"] = bool(status["setup_mode"]) and not app.auth.enforcing
        return status

    def _series_status(self) -> dict[str, object] | None:
        app = self._app
        if app.series is not None:
            return app.series.status()
        return {"available": False} if app.series_failed else None  # None: switched off

    def _history_counters(self) -> dict[str, int] | None:
        app = self._app
        if app.history_writer is None or app.history_cleaner is None:
            return None
        return {**app.history_writer.counters(), **app.history_cleaner.counters()}

    def _statistics_counters(self) -> dict[str, int] | None:
        service = self._app.statistics_service
        return None if service is None else service.counters()

    def statistics_available(self) -> bool:
        return self._app.statistics_store is not None

    async def statistics(
        self, entity_uid: str, start: datetime, end: datetime, period: str
    ) -> list[PeriodStat] | None:
        store = self._app.statistics_store
        if store is None:
            return None
        return await store.read_periods(
            entity_uid, int(start.timestamp()), int(end.timestamp()), period
        )

    def history_available(self) -> bool:
        return self._app.history_store is not None

    async def balance(
        self, start: datetime, end: datetime, period: str
    ) -> list[BalancePeriod] | None:
        store = self._app.statistics_store
        if store is None:
            return None
        assignment = assign(self._app.registry.entities(), history=True)
        start_s, end_s = int(start.timestamp()), int(end.timestamp())
        calendar = self._app.balance_calendar()  # its own: the DB thread uses it
        zone = self._app.user_zone() or UTC

        def compute(rows: dict[str, list[StatRow]], spans: Spans) -> list[BalancePeriod]:
            return balance_periods(
                assignment,
                rows,
                start_s,
                end_s,
                period,
                calendar=calendar,
                zone=zone,
                spans=spans,
            )

        return await store.read_balance(
            assignment.uids, start_s, end_s, compute, siblings=assignment.siblings
        )

    async def energy_view(self, span: str, day: date) -> EnergyView | None:
        return await self._energy.get(span, day)

    def local_today(self) -> date:
        return self._energy.today()

    def balance_now(self) -> NowBalance:
        assignment = assign(self._app.registry.entities())
        states = {}
        for uid in assignment.uids:
            current = self._app.states.get(uid)
            if current is not None:
                states[uid] = current
        return balance_now(assignment, states)

    def closings_available(self) -> bool:
        return self._app.closings is not None

    def closings_today(self) -> str:
        closings = self._app.closings
        return "" if closings is None else closings.today()

    async def closings_range(
        self, first_day: str, last_day: str, *, all_versions: bool
    ) -> list[StoredClosing]:
        closings = self._app.closings
        if closings is None:
            return []
        return await closings.range(first_day, last_day, all_versions=all_versions)

    async def closing_versions(self, day: str) -> list[StoredClosing]:
        closings = self._app.closings
        return [] if closings is None else await closings.versions(day)

    def balance_assignment(self) -> BalanceAssignment:
        records = self._app.registry.entities()
        assignment = assign(records)
        host = self._app.instance_facts
        problems: tuple[RoleProblem, ...] = ()
        if host is not None:
            problems = tuple(
                RoleProblem(
                    instance=f.instance,
                    device_key=f.device_key,
                    point=f.point,
                    code=f.code,
                    reason=f.reason,
                )
                for f in host.role_findings()
            )
        uids = set(assignment.uids)
        devices = {s.device_uid for found in assignment.sources.values() for s in found}
        owners = {d: host.device_owner(d) if host is not None else None for d in devices}
        return BalanceAssignment(
            assignment=assignment,
            role_problems=problems,
            owners=owners,
            role_sources={r.uid: self.role_source(r) for r in records if r.uid in uids},
            absent_sources=tuple(
                s
                for found in assignment.sources.values()
                for s in found
                if owners.get(s.device_uid) is None
            ),
        )

    def device_display(self, uid: str) -> EffectiveDisplay | None:
        host = self._app.instance_facts
        return None if host is None else host.display_of(uid)

    def role_source(self, record: EntityRecord) -> str:
        host = self._app.instance_facts
        if host is None:
            return "profile"
        return host.role_source(record)

    def raw_keep_days(self, entity_uid: str) -> int | None:
        keep_days = self._app.history_keep_days
        return None if keep_days is None else keep_days(entity_uid)

    async def history(
        self, entity_uid: str, start: datetime, end: datetime, max_points: int
    ) -> HistoryRead | None:
        store = self._app.history_store
        if store is None:
            return None
        result = await store.read(entity_uid, ts_ms_of(start), ts_ms_of(end), max_points)
        return HistoryRead([], False) if result is None else result

    def _config_version(self) -> ConfigVersionStatus | None:
        versions = self._app.config_versions
        if versions is None:
            return None
        return ConfigVersionStatus(
            active_revision=versions.active_revision,
            activated_at=versions.activated_at,
            loaded_revision=versions.loaded_revision,
            drafts=versions.drafts,
            restart_required=versions.restart_required,
        )

    def _load(self) -> dict[str, ResourceLoad]:
        monitor = self._app.load_monitor
        if monitor is None:
            return {}
        return {
            resource: ResourceLoad(
                utilization=monitor.utilization(resource) or 0.0,
                findings=tuple(monitor.findings(resource)),
            )
            for resource in monitor.resources()
        }

    def _status(self, groups: dict[str, str]) -> str:
        app = self._app
        if app.mode is None:
            return "starting"
        if app.mode.value == "diagnose":
            return "diagnose"
        if GroupState.FAILED.value in groups.values():
            return "degraded"
        if app.instance_facts is not None and any(
            status.state.value in BAD_INSTANCE_STATES for status in app.instance_facts.status()
        ):
            return "degraded"
        return "ok"

    def devices(self) -> list[DeviceRecord]:
        return self._app.registry.devices()

    def device_order(self) -> list[str]:
        return list(self._app.settings["device_order"])

    def device_instance(self, uid: str) -> str | None:
        return self._app.owners.setup_of(uid)

    def remove_device(self, uid: str) -> None:
        self._app.orphan_devices((uid,))

    def device(self, uid: str) -> DeviceRecord | None:
        try:
            return self._app.registry.device(uid)
        except RegistryError:
            return None

    def entities(self, device_uid: str | None = None) -> list[EntityRecord]:
        return self._app.registry.entities(device_uid)

    def entity(self, entity_id: str) -> EntityRecord | None:
        try:
            return self._app.registry.entity_by_id(entity_id)
        except RegistryError:
            return None

    def entity_by_uid(self, uid: str) -> EntityRecord | None:
        try:
            return self._app.registry.entity(uid)
        except RegistryError:
            return None

    def set_entity_name(self, entity_id: str, name: str | None) -> EntityRecord | None:
        record = self.entity(entity_id)
        if record is None:
            return None
        return self._app.registry.set_name(record.uid, name)

    def states(self) -> list[State]:
        return self._app.states.all()

    def state(self, entity_uid: str) -> State | None:
        return self._app.states.get(entity_uid)

    def plugins(self) -> list[PluginInfo]:
        host = self._app.plugins
        if host is None:
            return []
        result = []
        for candidate in host.candidates():
            manifest = candidate.manifest
            plugin_id = manifest.id if manifest is not None else candidate.directory.name
            result.append(
                PluginInfo(
                    id=plugin_id,
                    version=manifest.version if manifest is not None else "",
                    kind=manifest.kind.value if manifest is not None else "",
                    name_key=None
                    if manifest is None
                    else f"plugin.{plugin_id}.{manifest.name_key}",
                    accepted=candidate.accepted,
                    problems=tuple(_plugin_problem(p) for p in candidate.problems),
                    warnings=tuple(_plugin_problem(p) for p in candidate.warnings),
                )
            )
        return result

    def integrations(self) -> list[IntegrationInfo]:
        host = self._app.instance_facts
        if host is None:
            return []
        return [
            IntegrationInfo(
                id=status.instance_id,
                plugin=status.plugin_id,
                state=status.state.value,
                attempts=status.attempts,
                next_retry_in=status.next_retry_in,
                problem=None if status.problem is None else _plugin_problem(status.problem),
                issues=tuple(
                    Problem(
                        code=issue.code,
                        params=dict(issue.params),
                        message_key=f"core.config.error.{issue.code}",
                        path=tuple(issue.path),
                    )
                    for issue in status.issues
                ),
                counters=status.counters,
                value_problems=_value_problems(host, status.instance_id, status.plugin_id),
                profile_check_state=host.profile_check_state(status.instance_id),
                profile_file=host.profile_file(status.instance_id)[0],
                profile_newer=host.profile_file(status.instance_id)[1],
                profile_check=host.profile_check_record(status.instance_id),
                profile_in_use=host.profile_in_use(status.instance_id),
                feedback=host.feedback_kind(status.instance_id),
                attachment=attachment_of(
                    host.resource(status.instance_id), self._app.resource_kinds
                ),
                link=self._app.link_facts(status.instance_id),
                title=status.title,
                expects_device=status.expects_device,
            )
            for status in host.status()
        ]

    def diagnostics(self, device_uid: str) -> list[GroupDiagnostics] | None:
        if self.device(device_uid) is None:
            return None
        scheduler = self._app.scheduler
        if scheduler is None:
            return []
        return [
            GroupDiagnostics(run=run, stats=stats)
            for run, stats in scheduler.diagnostics_for_device(device_uid)
        ]

    def raw_values(self, device_uid: str) -> dict[str, object] | None:
        if self.device(device_uid) is None:
            return None
        scheduler = self._app.scheduler
        entries = [] if scheduler is None else scheduler.profile_runs_for_device(device_uid)
        blocks = [
            raw_values_block(
                entry.profile,
                entry.variant,
                [diagnostics_json(GroupDiagnostics(run, stats)) for run, stats in entry.runs],
                waiting=entry.waiting,
            )
            for entry in entries
        ]
        if not blocks:
            return self._received(device_uid)
        return {"kind": "profile", "blocks": blocks}

    def _received(self, device_uid: str) -> dict[str, object]:
        """What the plugin of a device received itself, if it reports that."""
        host = self._app.instance_facts
        instance = self.device_instance(device_uid)
        if host is None or instance is None or host.feedback_kind(instance) != "message":
            return {"kind": "none"}
        return {"kind": "message", "message": host.feedback_message(instance)}

    def logs(self, after: int = 0) -> list[dict[str, str | int]]:
        ring = self._app.log_ring
        return ring.records(after) if ring is not None else []
