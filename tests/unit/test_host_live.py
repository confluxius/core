"""Instances handed to a running plugin host (the device wizard)."""

import asyncio
from typing import ClassVar

import pytest
from test_plugin_host import (
    Quiet,
    candidate,
    drain,
    instance,
    make_host,
    state_of,
    status_of,
)

from confluxius.core.events import PluginStateChanged
from confluxius.plugin_api import PluginError, ServiceIntegration, SiteLocation
from confluxius.plugins.instances import InstanceState


def test_add_instance_starts_while_running(monkeypatch):
    monkeypatch.setattr(Quiet, "stopped", 0)
    host, clock, bus, _registry = make_host([candidate(Quiet)], [instance("q1", "quiet")])
    events = bus.subscribe(PluginStateChanged, name="t", maxsize=100)

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        status = await host.add_instance(instance("q2", "quiet"))
        await clock.advance(0)
        assert status.instance_id == "q2"
        assert state_of(host, "q2") is InstanceState.RUNNING
        seen = [(e.instance, e.state) for e in await drain(events)]
        assert ("q2", "running") in seen
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_add_instance_with_unknown_plugin_is_rejected_not_raised():
    host, clock, *_ = make_host([candidate(Quiet)], [])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        status = await host.add_instance(instance("u1", "missing"))
        assert status.state is InstanceState.REJECTED
        assert status.problem is not None and status.problem.code == "unknown_plugin"
        task.cancel()

    asyncio.run(scenario())


def test_add_instance_with_invalid_settings_reports_config_invalid():
    host, clock, *_ = make_host([candidate(Quiet)], [])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        status = await host.add_instance(instance("c1", "quiet", settings={"interval": "fast"}))
        assert status.state is InstanceState.CONFIG_INVALID and status.issues
        task.cancel()

    asyncio.run(scenario())


def test_add_instance_duplicate_id_raises():
    host, *_ = make_host([candidate(Quiet)], [instance("q1", "quiet")])

    async def scenario():
        with pytest.raises(ValueError):
            await host.add_instance(instance("q1", "quiet"))

    asyncio.run(scenario())


def test_add_before_run_is_started_by_run():
    host, clock, *_ = make_host([candidate(Quiet)], [])

    async def scenario():
        status = await host.add_instance(instance("q2", "quiet"))
        assert status.state is InstanceState.STOPPED  # startable, run() starts it
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "q2") is InstanceState.RUNNING
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_running_instance_is_not_touched(monkeypatch):
    monkeypatch.setattr(Quiet, "stopped", 0)
    host, clock, *_ = make_host([candidate(Quiet)], [instance("q1", "quiet")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        before = status_of(host, "q1")
        await host.add_instance(instance("q2", "quiet"))
        await host.add_instance(instance("u1", "missing"))
        await clock.advance(5)
        after = status_of(host, "q1")
        assert (after.state, after.attempts) == (before.state, before.attempts)
        assert Quiet.stopped == 0
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_remove_instance_stops_and_forgets(monkeypatch):
    monkeypatch.setattr(Quiet, "stopped", 0)
    host, clock, *_ = make_host([candidate(Quiet)], [instance("q1", "quiet")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await host.add_instance(instance("q2", "quiet"))
        await clock.advance(0)
        await host.remove_instance("q2", clock.monotonic() + 5)
        assert [s.instance_id for s in host.facts.status()] == ["q1"]
        assert Quiet.stopped == 1
        assert state_of(host, "q1") is InstanceState.RUNNING
        await host.remove_instance("nope", clock.monotonic() + 5)  # unknown: no error
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_stop_stops_added_instances_too(monkeypatch):
    monkeypatch.setattr(Quiet, "stopped", 0)
    host, clock, *_ = make_host([candidate(Quiet)], [instance("q1", "quiet")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await host.add_instance(instance("q2", "quiet"))
        await clock.advance(0)
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        assert state_of(host, "q2") is InstanceState.STOPPED
        assert Quiet.stopped == 2

    asyncio.run(scenario())


def test_devices_of_names_the_devices_an_instance_registered():
    host, clock, *_ = make_host([candidate(Quiet)], [instance("q1", "quiet")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert host.facts.devices_of("q1") == ()  # Quiet registers no device
        host._instances["q1"].context._device_uids.add("quiet:k1")  # what register_device does
        assert host.facts.devices_of("q1") == ("quiet:k1",)
        assert host.facts.devices_of("nope") == ()
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


class UsesPlace(ServiceIntegration):
    seen: ClassVar[list] = []
    release: ClassVar[asyncio.Event | None] = None  # while set, stop() waits for it

    async def setup(self, context):
        UsesPlace.seen.append(context.location)

    async def stop(self):
        if UsesPlace.release is not None:
            await UsesPlace.release.wait()


class NeedsPlace(ServiceIntegration):
    async def setup(self, context):
        if context.location is None:
            raise PluginError("location_required")


HERE = SiteLocation(52.5, 13.4)


def test_only_instances_that_read_the_location_start_again(monkeypatch):
    monkeypatch.setattr(UsesPlace, "seen", [])
    monkeypatch.setattr(Quiet, "stopped", 0)
    host, clock, *_ = make_host(
        [candidate(Quiet), candidate(UsesPlace)],
        [instance("q1", "quiet"), instance("p1", "usesplace")],
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        restarted = await host.set_location(HERE)
        await clock.advance(0)
        same = await host.set_location(HERE)
        assert (restarted, same) == (("p1",), ())
        assert UsesPlace.seen == [None, HERE]
        assert Quiet.stopped == 0
        assert state_of(host, "p1") is InstanceState.RUNNING
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_an_instance_that_failed_without_a_location_starts_with_one():
    host, clock, *_ = make_host([candidate(NeedsPlace)], [instance("n1", "needsplace")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "n1") is not InstanceState.RUNNING
        await host.set_location(HERE)
        await clock.advance(0)
        status = status_of(host, "n1")
        assert (status.state, status.attempts) == (InstanceState.RUNNING, 0)
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_an_instance_removed_during_the_restart_stays_removed(monkeypatch):
    monkeypatch.setattr(UsesPlace, "seen", [])
    host, clock, *_ = make_host([candidate(UsesPlace)], [instance("p1", "usesplace")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        monkeypatch.setattr(UsesPlace, "release", asyncio.Event())
        restart = asyncio.create_task(host.set_location(HERE))
        await clock.advance(0)
        removal = asyncio.create_task(host.remove_instance("p1", clock.monotonic() + 5))
        await clock.advance(0)
        UsesPlace.release.set()
        await clock.advance(0)
        await asyncio.gather(restart, removal)
        await clock.advance(0)
        assert [s.instance_id for s in host.facts.status()] == []
        assert UsesPlace.seen == [None]
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_a_move_while_an_instance_is_being_removed_does_not_bring_it_back(monkeypatch):
    monkeypatch.setattr(UsesPlace, "seen", [])
    host, clock, *_ = make_host([candidate(UsesPlace)], [instance("p1", "usesplace")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        monkeypatch.setattr(UsesPlace, "release", asyncio.Event())
        removal = asyncio.create_task(host.remove_instance("p1", clock.monotonic() + 5))
        await clock.advance(0)
        move = asyncio.create_task(host.set_location(HERE))
        await clock.advance(0)
        UsesPlace.release.set()
        await clock.advance(0)
        restarted = (await asyncio.gather(removal, move))[1]
        await clock.advance(0)
        left = [t for t in asyncio.all_tasks() if t.get_name() == "plugin-instance:p1"]
        assert (restarted, UsesPlace.seen, left) == ((), [None], [])
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_two_moves_in_quick_succession_leave_the_instance_running(monkeypatch):
    monkeypatch.setattr(UsesPlace, "seen", [])
    host, clock, *_ = make_host([candidate(UsesPlace)], [instance("p1", "usesplace")])
    there = SiteLocation(48.1, 11.6)

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        monkeypatch.setattr(UsesPlace, "release", asyncio.Event())
        first = asyncio.create_task(host.set_location(HERE))
        await clock.advance(0)
        second = asyncio.create_task(host.set_location(there))
        await clock.advance(0)
        UsesPlace.release.set()
        await clock.advance(0)
        await asyncio.gather(first, second)
        await clock.advance(0)
        status = status_of(host, "p1")
        assert (status.state, status.attempts) == (InstanceState.RUNNING, 0)
        assert UsesPlace.seen[-1] == there
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


class ReadsLater(ServiceIntegration):
    context = None

    async def setup(self, context):
        ReadsLater.context = context


def test_a_first_read_after_a_change_gets_the_new_location(monkeypatch):
    monkeypatch.setattr(ReadsLater, "context", None)
    host, clock, *_ = make_host([candidate(ReadsLater)], [instance("l1", "readslater")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert await host.set_location(HERE) == ()  # it had not asked: nothing to start again
        assert ReadsLater.context.location == HERE
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_stop_waits_for_a_restart_under_way(monkeypatch):
    monkeypatch.setattr(UsesPlace, "seen", [])
    host, clock, *_ = make_host([candidate(UsesPlace)], [instance("p1", "usesplace")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        monkeypatch.setattr(UsesPlace, "release", asyncio.Event())
        move = asyncio.create_task(host.set_location(HERE))
        await clock.advance(0)
        stopping = asyncio.create_task(host.stop(clock.monotonic() + 5))
        await clock.advance(0)
        early = stopping.done()
        UsesPlace.release.set()
        await clock.advance(0)
        await asyncio.gather(stopping, move)
        task.cancel()
        return early

    assert asyncio.run(scenario()) is False


def test_stop_does_not_wait_past_its_deadline_for_a_restart(monkeypatch):
    monkeypatch.setattr(UsesPlace, "seen", [])
    host, clock, *_ = make_host([candidate(UsesPlace)], [instance("p1", "usesplace")])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        monkeypatch.setattr(UsesPlace, "release", asyncio.Event())  # never set
        move = asyncio.create_task(host.set_location(HERE))
        await clock.advance(0)
        stopping = asyncio.create_task(host.stop(clock.monotonic() + 5))
        await clock.advance(6)
        done = stopping.done()
        await clock.advance(30)
        move.cancel()
        task.cancel()
        await asyncio.gather(move, task, stopping, return_exceptions=True)
        return done

    assert asyncio.run(scenario()) is True
