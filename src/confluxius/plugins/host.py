"""Plugin instance lifecycle: setup under a deadline, retries with a growing delay,
visible failure and a bounded stop.

Every wait on plugin code is bounded: setup and discover by `setup_timeout`, `stop()` by
`stop_timeout`, the platform stop by its deadline. Plugin exceptions are reported by type
only; their text may carry setting values or secrets."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from typing import TypeVar

from confluxius.core.bus import EventBus
from confluxius.core.clock import CANCEL_GRACE, Clock, abandon, wait_tasks, within
from confluxius.core.diagnostics import frames_text
from confluxius.core.events import PluginStateChanged
from confluxius.core.export_selection import ExportSelection
from confluxius.core.history import HistoryExportAccess
from confluxius.core.registry import (
    EntityRecord,
    Registry,
    RegistryWatch,
)
from confluxius.core.scheduler import Scheduler
from confluxius.core.series import SeriesAccess
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.core.supervisor import GroupState, SupervisedGroup
from confluxius.plugin_api import (
    DeviceIntegration,
    Plugin,
    PluginError,
    SiteLocation,
)
from confluxius.plugin_api.schema import validate
from confluxius.plugins.context import HostContext, RoleOverrides
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.instance_facts import InstanceFacts
from confluxius.plugins.instance_memory import InstanceMemory
from confluxius.plugins.instances import (
    HostSettings,
    Instance,
    InstanceConfig,
    InstanceState,
    InstanceStatus,
    chosen_profile,
    instance_profiles,
)
from confluxius.plugins.problems import CONFIGURATION_CODES, PluginProblem
from confluxius.plugins.read_planning import ReadPlanning
from confluxius.plugins.source_watch import SourceGraph

log = logging.getLogger(__name__)

T = TypeVar("T")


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
        memory: InstanceMemory | None = None,
    ) -> None:
        self._memory = memory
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
        self._instances: dict[str, Instance] = {}
        # answers about the instances, for everybody who does not start or stop any
        self.facts = InstanceFacts(
            self._instances,
            clock=clock,
            registry=registry,
            skip_confirmation=settings.skip_confirmation,
        )
        self.planning = ReadPlanning(
            clock=clock,
            registry=registry,
            settings=settings,
            scheduler=scheduler,
            on_outputs=on_outputs,
        )
        self._started: list[Instance] = []  # in start order
        self._stopping = False
        self._running = False  # run() is under way: an added instance starts at once

    @property
    def source_graph(self) -> SourceGraph:
        """What the running instances declared to compute from what; to be read only."""
        return self._source_graph

    def candidates(self) -> list[Candidate]:
        return list(self._candidates)

    def prepare(self, candidates: Sequence[Candidate], instances: Sequence[InstanceConfig]) -> None:
        self._candidates = list(candidates)
        self._stopping = False
        self._instances.clear()  # `facts` looks at the same one
        self._started = []
        for config in instances:
            self._register(config)

    def _known(self) -> dict[str, Candidate]:
        known: dict[str, Candidate] = {}
        for c in self._candidates:  # the first candidate of an id is the one that was accepted
            if c.manifest is not None:
                known.setdefault(c.manifest.id, c)
        return known

    def _register(self, config: InstanceConfig) -> Instance:
        """Check one instance and enter it; it is startable (`STOPPED`) or ends in the state
        that names why it is not."""
        inst = Instance(config=config)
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
        return next(s for s in self.facts.status() if s.instance_id == config.id)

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

    async def _start_again(self, inst: Instance) -> bool:
        """End the run of an instance and begin a new one, with a fresh count of attempts.
        False if there is nothing to start, also if it is removed meanwhile."""
        async with inst.ending:
            return await self._end_and_start(inst)

    async def _end_and_start(self, inst: Instance) -> bool:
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

    async def _supervise(self, inst: Instance) -> None:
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

    def _end_run(self, inst: Instance) -> None:
        """A run that lasted long enough starts the count of attempts anew."""
        if inst.running_since is None:
            return
        ran = self._clock.monotonic() - inst.running_since
        inst.running_since = None
        if ran >= self._settings.stable_after:
            inst.attempts = 0

    def _gave_up(self, inst: Instance, problem: PluginProblem) -> bool:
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

    async def _attempt(self, inst: Instance) -> PluginProblem:
        """One start and run of the instance. Returns the problem that ended it."""
        assert inst.candidate is not None and inst.candidate.plugin_class is not None
        assert inst.candidate.manifest is not None
        plugin_id = inst.config.plugin
        candidate = inst.candidate
        profiles = instance_profiles(inst.config.device_profile, candidate.profiles)
        profile, variant = chosen_profile(inst.config, profiles)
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
            schedule=lambda discovery, learned, learned_variant: self.planning.reschedule(
                inst, context, discovery, learned, learned_variant
            ),
            owner=self.facts.device_owner,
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
            memory=self._memory,
        )
        inst.plugin, inst.context, inst.group = None, context, None
        inst.identity = None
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
        self.planning.warn_unknown_devices(inst, plugin, context)
        self.planning.watch_identity(inst, plugin, context)
        final = await group.wait()
        error_name = group.error if final is GroupState.FAILED and group.error else "ExitedEarly"
        log.warning("plugin instance %s ended unexpectedly: %s", inst.config.id, error_name)
        return PluginProblem(plugin_id, "crashed", {"error": error_name})

    async def _guarded_setup(
        self,
        inst: Instance,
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
                await self.planning.start_device(inst, plugin, context, discovery)
        except (Exception, SystemExit) as error:  # noqa: BLE001 - plugin code
            failures.append(error)  # CancelledError and KeyboardInterrupt pass through

    async def _stop_plugin_code(
        self, inst: Instance, plugin: Plugin, stop_timeout: float, until: float | None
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
    def _close_context(inst: Instance) -> None:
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

    async def _release(self, inst: Instance, stop_timeout: float, until: float | None) -> None:
        """Stop plugin code, end its task group and close the context.

        Never waits unbounded. `until` is a monotonic deadline for the whole release, or None
        for a budget of `stop_timeout` for each step. Each resource is taken from the instance
        only when its step starts, and the context is closed even if this is cancelled, so a
        later release by stop() finishes what was left."""
        if inst.identity is not None:
            await inst.identity.cancel()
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
        self, inst: Instance, state: InstanceState, problem: PluginProblem | None = None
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
