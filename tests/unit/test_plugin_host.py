import asyncio
import logging
from pathlib import Path

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock, SystemClock
from confluxius.core.events import PluginStateChanged
from confluxius.core.registry import Registry, device_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import (
    DeviceIntegration,
    Discovery,
    ExportIntegration,
    Field,
    ServiceIntegration,
)
from confluxius.plugin_api.manifest import PLATFORMS, Manifest
from confluxius.plugin_api.schema import Issue
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.plugins.context import HostContext
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.host import PluginHost
from confluxius.plugins.instances import HostSettings, InstanceConfig, InstanceState
from confluxius.plugins.problems import PluginProblem
from confluxius.plugins.profiles import load_profile


class Quiet(ServiceIntegration):
    settings_schema = Field(kind="object", fields={"interval": Field(kind="number")})
    stopped = 0

    async def setup(self, context):
        pass

    async def stop(self):
        Quiet.stopped += 1


class Failing(ServiceIntegration):
    attempts = 0

    async def setup(self, context):
        Failing.attempts += 1
        raise RuntimeError("no")


class Hanging(ServiceIntegration):
    attempts = 0

    async def setup(self, context):
        Hanging.attempts += 1
        await asyncio.Event().wait()


class Crashing(ServiceIntegration):
    starts = 0
    run_seconds = 1

    async def setup(self, context):
        self.ctx = context
        Crashing.starts += 1

    async def run(self):
        await self.ctx.sleep(Crashing.run_seconds)
        raise RuntimeError("crash")


class StopHangs(ServiceIntegration):
    async def setup(self, context):
        pass

    async def stop(self):
        await asyncio.Event().wait()


class Leaky(ServiceIntegration):
    async def setup(self, context):
        raise ValueError("password=hunter2")


class Meter(DeviceIntegration):
    async def setup(self, context):
        pass

    async def discover(self):
        return Discovery(
            device_key="SN1",
            name="Meter",
            entities=(
                EntityDescription(
                    point="power",
                    name="Power",
                    entity_type=EntityType.SENSOR,
                    measurement_class="power",
                    unit="W",
                ),
            ),
        )


def candidate(cls, plugin_id=None):
    plugin_id = plugin_id or cls.__name__.lower()
    manifest = Manifest(
        id=plugin_id,
        version="1.0.0",
        kind=cls.kind.value,
        entry="plugin:X",
        api=">=0.33,<0.34",
        platforms=PLATFORMS,
    )
    return Candidate(
        directory=Path("."), manifest=manifest, problems=[], warnings=[], plugin_class=cls
    )


def instance(instance_id, plugin, enabled=True, settings=None):
    return InstanceConfig(
        id=instance_id,
        plugin=plugin,
        enabled=enabled,
        settings=settings or {},
        path=("integrations", 0),
    )


def make_host(candidates, instances, clock=None, settings=None):
    clock = clock or FakeClock()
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
        settings=settings or HostSettings(),
    )
    host.prepare(candidates, instances)
    return host, clock, bus, registry


def status_of(host, instance_id):
    return next(s for s in host.facts.status() if s.instance_id == instance_id)


def state_of(host, instance_id):
    return status_of(host, instance_id).state


async def drain(subscription):
    events = []
    while subscription.pending:
        events.append(await subscription.get())
    return events


def test_running_instance_and_clean_stop(monkeypatch):
    monkeypatch.setattr(Quiet, "stopped", 0)
    host, clock, _bus, _registry = make_host([candidate(Quiet)], [instance("q1", "quiet")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "q1") is InstanceState.RUNNING
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        assert state_of(host, "q1") is InstanceState.STOPPED
        assert Quiet.stopped == 1

    asyncio.run(scenario())


def test_failing_setup_retries_with_growing_delay_then_fails(monkeypatch):
    monkeypatch.setattr(Failing, "attempts", 0)
    host, clock, _bus, _registry = make_host([candidate(Failing)], [instance("f1", "failing")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert Failing.attempts == 1
        assert state_of(host, "f1") is InstanceState.RETRYING
        assert status_of(host, "f1").problem.code == "setup_failed"
        assert status_of(host, "f1").next_retry_in == 5
        await clock.advance(4.9)
        assert Failing.attempts == 1
        await clock.advance(0.2)
        assert Failing.attempts == 2
        await clock.advance(10)
        assert Failing.attempts == 3
        await clock.advance(20)
        assert Failing.attempts == 4
        await clock.advance(40)
        assert Failing.attempts == 5
        assert state_of(host, "f1") is InstanceState.FAILED
        assert status_of(host, "f1").problem.code == "retries_exhausted"
        await clock.advance(1000)
        assert Failing.attempts == 5
        task.cancel()

    asyncio.run(scenario())


def test_setup_that_hangs_times_out_and_retries(monkeypatch):
    monkeypatch.setattr(Hanging, "attempts", 0)
    host, clock, _bus, _registry = make_host([candidate(Hanging)], [instance("h1", "hanging")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(29.9)
        assert state_of(host, "h1") is InstanceState.STARTING
        await clock.advance(0.2)
        assert state_of(host, "h1") is InstanceState.RETRYING
        problem = status_of(host, "h1").problem
        assert problem.code == "setup_timeout"
        assert problem.params == {"seconds": "30"}
        await clock.advance(5)
        assert Hanging.attempts == 2
        task.cancel()

    asyncio.run(scenario())


def test_crash_while_running_counts_as_attempt_and_restarts(monkeypatch):
    monkeypatch.setattr(Crashing, "starts", 0)
    monkeypatch.setattr(Crashing, "run_seconds", 1)
    host, clock, _bus, _registry = make_host(
        [candidate(Crashing), candidate(Quiet)],
        [instance("c1", "crashing"), instance("q1", "quiet")],
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "c1") is InstanceState.RUNNING
        await clock.advance(1)
        assert state_of(host, "c1") is InstanceState.RETRYING
        assert status_of(host, "c1").problem.code == "crashed"
        assert status_of(host, "c1").problem.params == {"error": "RuntimeError"}
        assert status_of(host, "c1").attempts == 1
        assert state_of(host, "q1") is InstanceState.RUNNING
        await clock.advance(5)
        assert Crashing.starts == 2
        assert state_of(host, "c1") is InstanceState.RUNNING
        assert state_of(host, "q1") is InstanceState.RUNNING
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_stable_run_resets_attempts(monkeypatch):
    monkeypatch.setattr(Crashing, "starts", 0)
    monkeypatch.setattr(Crashing, "run_seconds", 700)
    host, clock, _bus, _registry = make_host([candidate(Crashing)], [instance("c1", "crashing")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(700)  # crash after a stable run
        assert status_of(host, "c1").attempts == 1
        assert status_of(host, "c1").next_retry_in == 5
        await clock.advance(5)
        assert state_of(host, "c1") is InstanceState.RUNNING
        await clock.advance(700)  # stable again: reset, so still the initial delay
        assert status_of(host, "c1").attempts == 1
        assert status_of(host, "c1").next_retry_in == 5
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_quick_crashes_do_not_reset_attempts(monkeypatch):
    monkeypatch.setattr(Crashing, "starts", 0)
    monkeypatch.setattr(Crashing, "run_seconds", 1)
    host, clock, _bus, _registry = make_host([candidate(Crashing)], [instance("c1", "crashing")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(1)
        await clock.advance(5)
        await clock.advance(1)
        assert status_of(host, "c1").attempts == 2
        assert status_of(host, "c1").next_retry_in == 10
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_stop_that_hangs_does_not_block_platform_stop(monkeypatch):
    monkeypatch.setattr(Quiet, "stopped", 0)
    clock = SystemClock()
    host, _clock, _bus, _registry = make_host(
        [candidate(StopHangs), candidate(Quiet)],
        [instance("s1", "stophangs"), instance("q1", "quiet")],
        clock=clock,
        settings=HostSettings(stop_timeout=0.2),
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await asyncio.sleep(0.1)
        assert state_of(host, "s1") is InstanceState.RUNNING
        started = clock.monotonic()
        await host.stop(started + 2)
        assert clock.monotonic() - started < 1.5
        assert state_of(host, "s1") is InstanceState.STOPPED
        assert state_of(host, "q1") is InstanceState.STOPPED
        assert Quiet.stopped == 1  # reverse order: q1 stops first, the hanging one times out
        task.cancel()

    asyncio.run(scenario())


def test_plugin_exception_text_never_reaches_log_or_status(caplog):
    caplog.set_level(logging.DEBUG)
    host, clock, bus, _registry = make_host([candidate(Leaky)], [instance("l1", "leaky")])
    events = []

    async def scenario():
        subscription = bus.subscribe(PluginStateChanged, name="test")
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        events.extend(await drain(subscription))
        task.cancel()

    asyncio.run(scenario())
    assert events
    assert "ValueError" in caplog.text
    assert "hunter2" not in caplog.text
    assert all("hunter2" not in repr(s) for s in host.facts.status())
    assert all("hunter2" not in repr(e) for e in events)


def test_unknown_plugin_disabled_instance_and_invalid_settings():
    host, *_ = make_host(
        [candidate(Quiet)],
        [
            instance("u1", "missing"),
            instance("d1", "quiet", enabled=False),
            instance("c1", "quiet", settings={"interval": "fast"}),
        ],
    )
    states = {s.instance_id: (s.state, s.problem and s.problem.code) for s in host.facts.status()}
    assert states == {
        "c1": (InstanceState.CONFIG_INVALID, None),
        "d1": (InstanceState.STOPPED, None),
        "u1": (InstanceState.REJECTED, "unknown_plugin"),
    }
    assert status_of(host, "c1").issues


def test_rejected_candidate_reports_its_first_problem():
    bad = candidate(Quiet)
    bad.problems.append(PluginProblem("quiet", "api_incompatible"))
    host, *_ = make_host([bad], [instance("q1", "quiet")])
    assert state_of(host, "q1") is InstanceState.REJECTED
    assert status_of(host, "q1").problem.code == "api_incompatible"


def test_device_integration_is_discovered_and_registered():
    host, clock, _bus, registry = make_host([candidate(Meter)], [instance("m1", "meter")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "m1") is InstanceState.RUNNING
        assert registry.device(device_uid("meter", "SN1")) is not None
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


class Waiting(DeviceIntegration):
    """Learns its device from received data: nothing to discover at setup."""

    learns_devices = True

    async def setup(self, context):
        pass

    async def discover(self):
        raise AssertionError("the host must not call discover()")


def test_device_without_discovery_runs_and_registers_nothing():
    host, clock, _bus, registry = make_host([candidate(Waiting)], [instance("w1", "waiting")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "w1") is InstanceState.RUNNING
        assert registry.devices() == []
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_events_announce_every_state_change():
    host, clock, bus, _registry = make_host([candidate(Quiet)], [instance("q1", "quiet")])
    seen = []

    async def scenario():
        subscription = bus.subscribe(PluginStateChanged, name="test")
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        seen.extend(e.state for e in await drain(subscription))

    asyncio.run(scenario())
    assert seen == ["starting", "running", "stopped"]


class Stubborn(ServiceIntegration):
    """setup() swallows cancellation until the gate is opened."""

    gate = None
    attempts = 0

    async def setup(self, context):
        Stubborn.attempts += 1
        while True:
            try:
                await Stubborn.gate.wait()
                return
            except asyncio.CancelledError:
                if Stubborn.gate.is_set():
                    raise


class RaisingInit(ServiceIntegration):
    attempts = 0

    def __init__(self):
        RaisingInit.attempts += 1
        raise ValueError("secret=hunter2")

    async def setup(self, context):
        pass


class CrashThenHangOnStop(ServiceIntegration):
    async def setup(self, context):
        self.ctx = context

    async def run(self):
        await self.ctx.sleep(1)
        raise RuntimeError("crash")

    async def stop(self):
        await asyncio.Event().wait()


class DeafRun(ServiceIntegration):
    """run() ignores cancellation, so its group cannot be stopped."""

    release = None

    async def setup(self, context):
        pass

    async def run(self):
        while True:
            try:
                await DeafRun.release.wait()
                return
            except asyncio.CancelledError:
                if DeafRun.release.is_set():
                    raise


def test_setup_that_swallows_cancellation_still_times_out(monkeypatch):
    monkeypatch.setattr(Stubborn, "attempts", 0)
    host, clock, _bus, _registry = make_host([candidate(Stubborn)], [instance("s1", "stubborn")])

    async def scenario():
        Stubborn.gate = asyncio.Event()
        task = asyncio.create_task(host.run())
        await clock.advance(30)
        assert state_of(host, "s1") is InstanceState.STARTING  # grace period still running
        await clock.advance(1)
        assert state_of(host, "s1") is InstanceState.RETRYING
        assert status_of(host, "s1").problem.code == "setup_timeout"
        await host.stop(clock.monotonic() + 1)
        Stubborn.gate.set()
        task.cancel()
        await clock.advance(0)

    asyncio.run(scenario())


def test_stop_while_setup_hangs_or_retry_waits_returns_and_stops_instances(monkeypatch):
    monkeypatch.setattr(Hanging, "attempts", 0)
    monkeypatch.setattr(Failing, "attempts", 0)
    host, clock, _bus, _registry = make_host(
        [candidate(Hanging), candidate(Failing)],
        [instance("h1", "hanging"), instance("f1", "failing")],
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(1)
        assert state_of(host, "h1") is InstanceState.STARTING
        assert state_of(host, "f1") is InstanceState.RETRYING
        await asyncio.wait_for(host.stop(clock.monotonic() + 5), 2)
        assert state_of(host, "h1") is InstanceState.STOPPED
        assert state_of(host, "f1") is InstanceState.STOPPED
        task.cancel()

    asyncio.run(scenario())


def test_stop_returns_by_deadline_when_setup_ignores_cancellation():
    host, clock, _bus, _registry = make_host([candidate(Stubborn)], [instance("s1", "stubborn")])

    async def scenario():
        Stubborn.gate = asyncio.Event()
        task = asyncio.create_task(host.run())
        await clock.advance(1)
        stopping = asyncio.create_task(host.stop(clock.monotonic() + 0.5))
        await clock.advance(0.5)
        assert stopping.done()
        await stopping
        assert state_of(host, "s1") is InstanceState.STOPPED
        Stubborn.gate.set()
        await clock.advance(0)
        task.cancel()

    asyncio.run(scenario())


def test_plugin_constructor_failure_is_a_counted_failed_attempt(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(RaisingInit, "attempts", 0)
    host, clock, _bus, _registry = make_host(
        [candidate(RaisingInit)], [instance("r1", "raisinginit")]
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "r1") is InstanceState.RETRYING
        assert status_of(host, "r1").problem.code == "setup_failed"
        assert status_of(host, "r1").problem.params == {"error": "ValueError"}
        await clock.advance(5 + 10 + 20 + 40)
        assert RaisingInit.attempts == 5
        assert state_of(host, "r1") is InstanceState.FAILED
        task.cancel()

    asyncio.run(scenario())
    assert "hunter2" not in caplog.text
    assert all("hunter2" not in repr(s) for s in host.facts.status())


def test_stop_during_release_still_closes_the_context(monkeypatch):
    closed = []
    original = HostContext.close
    monkeypatch.setattr(
        HostContext, "close", lambda self: (closed.append(self.instance_id), original(self))
    )
    host, clock, _bus, _registry = make_host(
        [candidate(CrashThenHangOnStop)], [instance("c1", "crashthenhangonstop")]
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(2)  # crashed; the instance now waits in plugin.stop()
        assert state_of(host, "c1") is InstanceState.RUNNING
        assert closed == []
        await host.stop(clock.monotonic() + 5)
        assert closed == ["c1"]
        assert state_of(host, "c1") is InstanceState.STOPPED
        task.cancel()

    asyncio.run(scenario())


def test_platform_stop_budget_is_recomputed_and_respects_the_deadline():
    host, clock, _bus, _registry = make_host([candidate(StopHangs)], [instance("s1", "stophangs")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        stopping = asyncio.create_task(host.stop(clock.monotonic() + 1))
        await clock.advance(1)
        assert stopping.done()  # plugin.stop() hangs, but the deadline wins, not stop_timeout
        await stopping
        assert state_of(host, "s1") is InstanceState.STOPPED
        task.cancel()

    asyncio.run(scenario())


def test_group_that_will_not_stop_does_not_exceed_the_deadline():
    clock = SystemClock()
    host, _clock, _bus, _registry = make_host(
        [candidate(DeafRun)],
        [instance("d1", "deafrun")],
        clock=clock,
        settings=HostSettings(stop_timeout=0.2),
    )

    async def scenario():
        DeafRun.release = asyncio.Event()
        task = asyncio.create_task(host.run())
        await asyncio.sleep(0.1)
        assert state_of(host, "d1") is InstanceState.RUNNING
        started = clock.monotonic()
        await host.stop(started + 0.5)
        assert clock.monotonic() - started < 1.0
        assert state_of(host, "d1") is InstanceState.STOPPED
        DeafRun.release.set()
        task.cancel()
        await asyncio.sleep(0.05)

    asyncio.run(scenario())


class SetupExits(ServiceIntegration):
    async def setup(self, context):
        raise SystemExit(1)


class RunExits(ServiceIntegration):
    async def setup(self, context):
        pass

    async def run(self):
        raise SystemExit(2)


class StopExits(ServiceIntegration):
    async def setup(self, context):
        pass

    async def stop(self):
        raise SystemExit(3)


def test_sys_exit_in_setup_fails_the_instance_not_the_platform():
    host, clock, _bus, _registry = make_host(
        [candidate(SetupExits)], [instance("e1", "setupexits")]
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "e1") is InstanceState.RETRYING
        problem = status_of(host, "e1").problem
        assert (problem.code, problem.params) == ("setup_failed", {"error": "SystemExit"})
        task.cancel()

    asyncio.run(scenario())


def test_sys_exit_in_run_marks_the_instance_crashed():
    host, clock, _bus, _registry = make_host([candidate(RunExits)], [instance("e1", "runexits")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "e1") is InstanceState.RETRYING
        assert status_of(host, "e1").problem.code == "crashed"
        task.cancel()

    asyncio.run(scenario())


def test_sys_exit_in_stop_does_not_end_the_platform_stop():
    host, clock, _bus, _registry = make_host([candidate(StopExits)], [instance("e1", "stopexits")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "e1") is InstanceState.RUNNING
        await host.stop(clock.monotonic() + 5)
        assert state_of(host, "e1") is InstanceState.STOPPED
        task.cancel()

    asyncio.run(scenario())


def test_rejected_duplicate_does_not_hide_the_accepted_plugin():
    accepted = candidate(Quiet, "same")
    duplicate = candidate(Quiet, "same")
    duplicate.problems.append(PluginProblem("same", "duplicate_plugin"))
    host, _clock, _bus, _registry = make_host([accepted, duplicate], [instance("q1", "same")])
    assert state_of(host, "q1") is InstanceState.STOPPED  # startable, not rejected
    assert status_of(host, "q1").problem is None


def test_failed_keeps_last_cause(monkeypatch):
    monkeypatch.setattr(Failing, "attempts", 0)
    host, clock, *_ = make_host(
        [candidate(Failing)],
        [instance("f1", "failing")],
        settings=HostSettings(retry_attempts=2, retry_initial=5.0),
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "f1") is InstanceState.RETRYING
        await clock.advance(5.1)
        assert state_of(host, "f1") is InstanceState.FAILED
        problem = status_of(host, "f1").problem
        assert problem.code == "retries_exhausted"
        assert problem.params == {"attempts": 2, "cause": "setup_failed"}
        task.cancel()

    asyncio.run(scenario())


def test_prepare_resets_stopping(monkeypatch):
    monkeypatch.setattr(Crashing, "starts", 0)
    monkeypatch.setattr(Crashing, "run_seconds", 1)
    host, clock, *_ = make_host([candidate(Crashing)], [instance("c1", "crashing")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        host.prepare([candidate(Crashing)], [instance("c1", "crashing")])
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "c1") is InstanceState.RUNNING
        await clock.advance(1.1)  # the crash must lead to a retry, not end the supervisor
        assert state_of(host, "c1") is InstanceState.RETRYING
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_entry_issues_set_only_this_instance_to_config_invalid():
    issue = Issue(("integrations", 0, "profile"), "profile_unknown")
    bad = InstanceConfig(
        id="b1", plugin="quiet", enabled=True, settings={}, path=("integrations", 0),
        entry_issues=(issue,),
    )  # fmt: skip
    host, _clock, _bus, _registry = make_host([candidate(Quiet)], [bad, instance("q1", "quiet")])
    assert state_of(host, "b1") is InstanceState.CONFIG_INVALID
    assert status_of(host, "b1").entry_issues == (issue,)
    assert state_of(host, "q1") is InstanceState.STOPPED  # startable


class Probe(ServiceIntegration):
    seen = None

    async def setup(self, context):
        Probe.seen = (context.profile, context.variant)


def _example_profile():
    from test_readplan import EXAMPLE

    profile, _ = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    return profile


def _run_probe(**names):
    profile = _example_profile()
    cand = candidate(Probe)
    cand.profiles = [profile]
    config = InstanceConfig(
        id="p1", plugin="probe", enabled=True, settings={}, path=("integrations", 0), **names
    )
    host, clock, _bus, _registry = make_host([cand], [config])
    Probe.seen = None

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())
    return profile, Probe.seen


def test_context_carries_profile_and_variant():
    profile, seen = _run_probe(profile="ex_1000", variant="http")
    assert seen == (profile, profile.variants["http"])


def test_context_without_profile_has_none():
    _profile, seen = _run_probe()
    assert seen == (None, None)


def test_context_without_variant_of_a_multi_variant_profile_has_no_variant():
    profile, seen = _run_probe(profile="ex_1000")
    assert seen == (profile, None)


class Collector(ExportIntegration):
    context = None

    async def setup(self, context):
        Collector.context = context

    def counters(self):
        return {"sent": 3}


class BrokenCounters(ServiceIntegration):
    async def setup(self, context):
        pass

    def counters(self):
        raise RuntimeError("secret detail")


def test_export_sees_the_owner_of_a_device_and_counters_reach_the_status(caplog):
    from decimal import Decimal

    host, clock, _bus, _registry = make_host(
        [candidate(Meter), candidate(Collector)],
        [instance("m1", "meter"), instance("x1", "collector")],
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        uid = device_uid("meter", "SN1")
        assert host.facts.device_owner(uid) == "m1"
        assert host.facts.device_owner("nobody") is None
        host._instances["m1"].context.publish("SN1", "power", Decimal(5))
        [view] = Collector.context.snapshot_states()
        assert (view.integration, view.device_key, view.unit) == ("m1", "SN1", "W")
        assert status_of(host, "x1").counters == {"sent": 3}
        assert status_of(host, "m1").counters == {}
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_failing_counters_are_empty_and_logged_by_type(caplog):
    host, clock, _bus, _registry = make_host(
        [candidate(BrokenCounters)], [instance("b1", "brokencounters")]
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        with caplog.at_level(logging.WARNING):
            assert status_of(host, "b1").counters == {}
        assert "RuntimeError" in caplog.text and "secret detail" not in caplog.text
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


class NeedsStatus(ServiceIntegration):
    async def setup(self, context):
        from confluxius.plugin_api import PluginError

        raise PluginError("status_topic_required", expected="x/status")


def test_configuration_error_in_setup_fails_at_once_and_keeps_its_hint():
    host, clock, _bus, _registry = make_host(
        [candidate(NeedsStatus)], [instance("n1", "needsstatus")]
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await clock.advance(1000)  # no retries
        status = status_of(host, "n1")
        assert status.state is InstanceState.FAILED
        assert status.attempts == 1
        problem = status.problem
        assert (problem.code, dict(problem.params)) == (
            "status_topic_required",
            {"expected": "x/status"},
        )
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


class OtherPluginError(ServiceIntegration):
    async def setup(self, context):
        from confluxius.plugin_api import PluginError

        raise PluginError("no_connection")


def test_other_plugin_error_in_setup_stays_setup_failed():
    host, clock, _bus, _registry = make_host(
        [candidate(OtherPluginError)], [instance("o1", "otherpluginerror")]
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        status = status_of(host, "o1")
        assert status.state is InstanceState.RETRYING
        assert (status.problem.code, dict(status.problem.params)) == (
            "setup_failed",
            {"error": "PluginError"},
        )
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_status_topic_required_is_a_known_problem_code():
    from confluxius.plugins.problems import CONFIGURATION_CODES, PROBLEM_CODES

    assert "status_topic_required" in CONFIGURATION_CODES
    assert set(CONFIGURATION_CODES) <= set(PROBLEM_CODES)


def test_status_topic_required_has_texts():
    import json

    import confluxius.i18n

    locales = Path(confluxius.i18n.__file__).parent / "locales"
    for lang in ("en", "de"):
        texts = json.loads((locales / f"{lang}.json").read_text(encoding="utf-8"))
        assert "{expected}" in texts["plugin.error.status_topic_required"]
        assert "{expected}" in texts["plugin.hint.status_topic_required"]


class Mute(ServiceIntegration):
    """Fails to say anything about itself while `broken`."""

    broken = True

    async def setup(self, context):
        pass

    def describe(self):
        if Mute.broken:
            raise RuntimeError("secret detail")
        return {"state": "ok"}

    def counters(self):
        if Mute.broken:
            raise RuntimeError("secret detail")
        return {"sent": 1}


@pytest.mark.parametrize(
    ("ask", "found", "message"),
    [
        (lambda host: host.facts.describe("m1"), {"state": "ok"}, "cannot describe itself"),
        (lambda host: status_of(host, "m1").counters, {"sent": 1}, "counters failed"),
    ],
)
def test_a_plugin_that_cannot_tell_is_warned_about_once(caplog, monkeypatch, ask, found, message):
    monkeypatch.setattr(Mute, "broken", True)
    caplog.set_level(logging.DEBUG)
    host, clock, _bus, _registry = make_host([candidate(Mute)], [instance("m1", "mute")])

    def logged(level):
        return [r for r in caplog.records if r.levelno == level and message in r.getMessage()]

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        for _ in range(3):
            assert not ask(host)
        assert (len(logged(logging.WARNING)), len(logged(logging.DEBUG))) == (1, 2)
        assert "secret detail" not in caplog.text
        # it told again: the next failure is news
        Mute.broken = False
        assert ask(host) == found
        Mute.broken = True
        ask(host)
        assert len(logged(logging.WARNING)) == 2
        # and so is the first one of a new instance of the same id
        await host.remove_instance("m1", clock.monotonic() + 5)
        await host.add_instance(instance("m1", "mute"))
        await clock.advance(0)
        ask(host)
        assert len(logged(logging.WARNING)) == 3
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())
