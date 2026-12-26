"""Probe one instance once as a connection test (D23); nothing is stored.

Starts only the named instance with its resource, without web interface, scheduler and
database, and never `App.run()` (which writes the log file, metrics.json and watchdog.json).
Every effective read group is read once with `run_once`; the answer has the format of the
diagnostics endpoint, for this instance only. Exit codes: 0 all groups read without a
communication error; 1 configuration error, unknown or disabled instance; 2 a read failed,
the resource is not available, the instance did not start or no telegram arrived in time
(an instance without read jobs is a stream: its first push run is waited for, nothing is written
to the port)."""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path

from confluxius.app import App
from confluxius.config.validation import ConfigResult
from confluxius.core.bus import Subscription
from confluxius.core.clock import Clock, within
from confluxius.core.events import PluginStateChanged
from confluxius.core.scheduler import JobStats, LastRun, postprocess_failed_points, run_once
from confluxius.core.session import Session
from confluxius.platform import PlatformServices
from confluxius.plugin_api import Priority
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugins.identity import IdentityReport
from confluxius.plugins.problems import CONFIGURATION_CODES
from confluxius.web.provider import GroupDiagnostics
from confluxius.web.serialize import diagnostics_json, value_json

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_CONFIG = 1
EXIT_COMMUNICATION = 2
DEFAULT_PROBE_SECONDS = 10.0
POLL_SECONDS = 0.1  # how often the pushed runs of a stream instance are looked at
SETTLE_MARGIN = 5.0  # seconds beyond the setup timeout before the start is given up
_SETTLED = ("running", "retrying", "failed", "stopped", "rejected", "config_invalid")


def _stats(run: LastRun) -> JobStats:
    """The counters of a single run."""
    return JobStats(
        runs=1,
        skipped=0,
        errors=0 if run.error is None else 1,
        postprocess_errors=len(postprocess_failed_points(run)),
        last_duration=run.duration_seconds,
        last_error=run.error,
    )


def identity_json(report: IdentityReport) -> dict:
    """What the device told about itself and how it fits the chosen profile. A deviation is a
    hint for the person setting up, not a failed read."""
    identity = report.identity
    return {
        "model": identity.model,
        "firmware": identity.firmware,
        "serial": identity.serial,
        "checks": list(report.checks),
        "suggestions": list(report.suggestions),
        "firmware_unchecked": list(report.firmware_unchecked),
    }


async def _settled(app: App, instance: str, events: Subscription[PluginStateChanged]) -> str:
    """The state of the instance after its first start attempt; `starting` if none was reached
    in time. `events` was subscribed before the host started."""
    budget = app.settings["plugins"]["setup_timeout_seconds"] + SETTLE_MARGIN

    async def wait() -> str:
        while True:
            event = await events.get()
            if event.instance == instance and event.state in _SETTLED:
                return event.state

    try:
        return await within(app.clock, wait(), budget)
    except TimeoutError:
        return "starting"


async def _learned_jobs(app: App, instance: str, seconds: float) -> list:
    """A plugin that learns its devices hands them to the scheduler from its own `run()`: wait
    up to `seconds` for the jobs. An empty list means a stream plugin."""
    assert app.scheduler is not None
    deadline = app.clock.monotonic() + seconds
    while not (jobs := app.scheduler.jobs(instance)) and not app.scheduler.push_runs(instance):
        remaining = deadline - app.clock.monotonic()
        if remaining <= 0:
            break
        await app.clock.sleep(min(POLL_SECONDS, remaining))
    return list(jobs)


def _round_over(app: App, instance: str) -> bool:
    """Whether the first round of a service that fetched has ended: it published a value, or
    it failed after the fetch (its `last_error`, say a series it could not store)."""
    if any(app.states.get(record.uid) is not None for record in app.registry.entities()):
        return True
    return isinstance(_described(app, instance).get("last_error"), str)


def _service_result(app: App, instance: str, body: dict) -> int | None:
    """What a data service has told so far through `describe()`: `fetched` (its first request
    worked) is success, a `last_error` text is failure, nothing yet is `None`. A failure after
    the fetch (the series of the throwaway store) does not make a good key fail."""
    assert app.plugins is not None
    plugin = app.plugins.facts.plugin(instance)
    told = dict(plugin.describe()) if plugin is not None else {}
    if told.get("fetched") is True:
        body["device"] = told
        return EXIT_OK
    if isinstance(told.get("last_error"), str):
        body["device"] = told
        return EXIT_COMMUNICATION
    return None


def _service_answer(app: App, instance: str, body: dict, *, at_deadline: bool) -> int | None:
    """The result of a data service the probe can give now; None to wait on. After a good
    fetch the round goes on (series, values): the probe waits for its end, at the deadline the
    good fetch is enough."""
    told = _service_result(app, instance, body)
    if told is None:
        return None
    if told != EXIT_OK or at_deadline or _round_over(app, instance):
        return told
    return None


async def _probe_stream(app: App, instance: str, seconds: float, body: dict) -> tuple[int, dict]:
    """Wait up to `seconds` for the first pushed run of a stream instance (D23)."""
    assert app.scheduler is not None and app.plugins is not None and app.resources is not None
    if any(info.status != "open" for info in app.resources.info()):
        log.error("instance %s: resource_unavailable", instance)
        return EXIT_COMMUNICATION, body
    service = app.plugins.facts.kind(instance) is PluginKind.SERVICE
    deadline = app.clock.monotonic() + seconds
    while not (runs := app.scheduler.push_runs(instance)):
        remaining = deadline - app.clock.monotonic()
        if service:  # a data service pushes nothing the probe could count: it tells its result
            told = _service_answer(app, instance, body, at_deadline=remaining <= 0)
            if told is not None:
                return told, body
        if remaining <= 0:
            log.error("instance %s: no_telegram", instance)
            body["device"] = _described(app, instance)  # it may have found the reason meanwhile
            return EXIT_COMMUNICATION, body
        await app.clock.sleep(min(POLL_SECONDS, remaining))
    body["device"] = _described(app, instance)  # read again: the telegram revealed the properties
    code = EXIT_OK
    for run in runs:
        body["items"].append(diagnostics_json(GroupDiagnostics(run=run, stats=_stats(run))))
        if run.error is not None:
            code = EXIT_COMMUNICATION
    return code, body


def _discovered(app: App, body: dict) -> None:
    """What the instance's discovery told: the description of each value (name key, unit, type)
    under `described`, model and firmware of its device record under `registered`, and the
    values it published itself under `published` (point -> value and quality). The test
    of a plugin without a profile names its values and the device from this, as the device list
    will. The record of a device with a profile may carry the profile's model, not the device's:
    it is no identification. The probe runs one instance: every record is its own."""
    body["described"] = [
        {
            "point": d.point,
            "name": d.name,
            "name_params": d.name_params_map,
            "entity_type": str(d.entity_type),
            "measurement_class": d.measurement_class,
            "unit": d.unit,
            "role": d.role,
        }
        for d in (record.description for record in app.registry.entities())
    ]
    device = next((d for d in app.registry.devices() if d.model or d.firmware), None)
    if device is not None:
        body["registered"] = {"model": device.model, "firmware": device.firmware}
    # what the instance published itself: a service has no groups to read, its values are these
    published = {}
    for record in app.registry.entities():
        state = app.states.get(record.uid)
        if state is not None:
            published[record.description.point] = {
                "value": value_json(state.value)[1],
                "quality": str(state.quality),
            }
    body["published"] = published


def _described(app: App, instance: str) -> dict:
    """What the plugin of the instance says about itself now; nothing without a plugin."""
    assert app.plugins is not None
    plugin = app.plugins.facts.plugin(instance)
    return dict(plugin.describe()) if plugin is not None else {}


class _Held:
    """What the probe has to release at its end."""

    def __init__(self) -> None:
        self.host_task: asyncio.Task[None] | None = None
        self.events: Subscription[PluginStateChanged] | None = None


def _config_refusal(app: App, result: ConfigResult, instance: str) -> bool:
    """True (and logged) when the configuration does not allow to probe the instance."""
    if not result.ok:
        for issue in result.issues:
            log.error("configuration: %s", issue.render(app.translator, "en"))
        return True
    entry = next((e for e in result.config["integrations"] if e["id"] == instance), None)
    if entry is None or not entry["enabled"]:
        log.error("instance %s is unknown or disabled", instance)
        return True
    return False


async def _prepare_probe(
    app: App, result: ConfigResult, instance: str, series_dir: Path
) -> int | None:
    """Prepare plugins and host; an exit code when the instance cannot be probed."""
    try:
        await app.start_probe(result, series_dir)
    except Exception as error:  # noqa: BLE001 - plugin discovery and imports
        log.error("cannot prepare the probe: %s", type(error).__name__)
        return EXIT_CONFIG
    assert app.plugins is not None and app.scheduler is not None
    status = next(s for s in app.plugins.facts.status() if s.instance_id == instance)
    if status.state.value in ("rejected", "config_invalid"):
        log.error("instance %s cannot start: %s", instance, status.state.value)
        return EXIT_CONFIG
    return None


async def _read_jobs(app: App, instance: str, probe_seconds: float, body: dict) -> tuple[int, dict]:
    """Read every group of the running instance once (or listen to a stream)."""
    assert app.plugins is not None and app.scheduler is not None
    jobs = app.scheduler.jobs(instance)
    plugin = app.plugins.facts.plugin(instance)
    waited_from = app.clock.monotonic()
    if not jobs and getattr(type(plugin), "learns_devices", False):
        jobs = await _learned_jobs(app, instance, probe_seconds)
    body["device"] = dict(plugin.describe()) if plugin is not None else {}
    report = app.plugins.facts.identity(instance)
    if report is not None:
        body["identity"] = identity_json(report)
    if not jobs:
        left = max(0.0, probe_seconds - (app.clock.monotonic() - waited_from))
        return await _probe_stream(app, instance, left, body)
    code = EXIT_OK
    body["read_points"] = sorted({point for job in jobs for point in job.group.points})
    for job in jobs:
        run = await run_once(job, priority=Priority.MANUAL, clock=app.clock)
        body["items"].append(diagnostics_json(GroupDiagnostics(run=run, stats=_stats(run))))
        if run.error is not None:
            code = EXIT_COMMUNICATION
    return code, body


async def _probe_running(
    app: App, instance: str, probe_seconds: float, body: dict, held: _Held
) -> tuple[int, dict]:
    """Start the plugin host, wait until the instance settles and read it."""
    assert app.plugins is not None
    held.events = app.bus.subscribe(PluginStateChanged, name="probe")
    held.host_task = asyncio.create_task(app.plugins.run(), name="probe-host")
    state = await _settled(app, instance, held.events)
    if state != "running":
        log.error("instance %s did not start (%s)", instance, state)
        problem = next(s for s in app.plugins.facts.status() if s.instance_id == instance).problem
        if problem is not None and problem.code in CONFIGURATION_CODES:
            body["device"] = {"last_error": problem.code}  # a code, never a setting value
        return EXIT_COMMUNICATION, body
    if app.plugins.facts.kind(instance) is PluginKind.EXPORT:
        body["export"] = True  # an exporter reads nothing: running is the result
        return EXIT_OK, body
    code, body = await _read_jobs(app, instance, probe_seconds, body)
    _discovered(app, body)
    return code, body


async def probe_instance(
    platform: PlatformServices,
    config_file: Path,
    instance: str,
    *,
    clock: Clock | None = None,
    probe_seconds: float = DEFAULT_PROBE_SECONDS,
    lent: Mapping[str, Session] | None = None,
) -> tuple[int, dict]:
    """Read every effective group of `instance` once. Returns the exit code and the JSON object
    `{"instance": ..., "items": [...]}`. The plugin is stopped and the resource closed on every
    path; a resource in `lent` (id -> the session of a running platform's resource) is used as
    it is and never opened or closed."""
    body: dict = {"instance": instance, "items": []}
    held = _Held()
    app = App(
        platform,
        config_file=config_file,
        clock=clock,
        start_web=False,
        only_instance=instance,
        lent=lent,
    )
    result = app.read_config()
    if _config_refusal(app, result, instance):
        return EXIT_CONFIG, body
    # a service publishes its series during its round: into a throwaway store, never the data
    series_dir = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="confluxius-probe-"))
    try:
        refused = await _prepare_probe(app, result, instance, series_dir)
        if refused is not None:
            return refused, body
        return await _probe_running(app, instance, probe_seconds, body, held)
    finally:
        if held.events is not None:
            held.events.close()
        try:
            await app.stop_probe()
        finally:
            try:
                if held.host_task is not None:
                    held.host_task.cancel()
                    await asyncio.gather(held.host_task, return_exceptions=True)
            finally:
                await asyncio.to_thread(shutil.rmtree, series_dir, True)
