"""An output that vanished from its device loses its release, and does not get it back."""

import asyncio
import logging
import threading
from dataclasses import replace
from decimal import Decimal

import pytest
from test_app import RecordingPlatform, run_app
from test_app_control import forget_writer_modules, plugins_with_writer
from test_host_identity import Setup, profile  # noqa: F401 - `profile` is a fixture
from test_host_scheduling import PROFILE, Device, FakeScheduler, build, run_host
from test_host_use_profile import Learner, discovery
from test_integration_service import (
    content_of,
    integration,
    resource,
    scenario,
    service_of,
    with_one_device,
)
from test_outputs_api import OutputHooks, outputs_of

from confluxius.app import App
from confluxius.core.outputs import ControlState, OutputSetting
from confluxius.plugin_api import OutputKind, WritePoint

# --- what the host reports ----------------------------------------------------------------------


def reports_of(cls, scheduler=None):
    """Run the host with plugin class `cls`; the reports it made."""
    seen = []
    host, clock = build(cls, scheduler or FakeScheduler())
    host.planning._on_outputs = lambda *report: seen.append(report)

    async def body():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await asyncio.sleep(0.01)
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(body())
    return seen


def writing(**outputs):
    """PROFILE in which exactly the named points are written, each as part of that output."""
    points = {}
    for name, point in PROFILE.points.items():
        write = None
        if name in outputs:
            write = WritePoint(
                point=name, minimum=Decimal(0), maximum=Decimal(1), output=outputs[name]
            )
        points[name] = replace(point, write=write)
    return replace(PROFILE, points=points)


def using(profile_in_use, *listed):
    """A learner that hands over `profile_in_use`; its discovery lists the points `listed`
    as writable and says nothing about outputs."""

    class Uses(Learner):
        async def run(self):
            claims = tuple(
                WritePoint(point=name, minimum=Decimal(0), maximum=Decimal(1)) for name in listed
            )
            found = replace(discovery(self.context), write_points=claims)
            self.context.use_profile(found, profile_in_use, "modbus")
            await asyncio.Event().wait()

    return Uses


def test_the_first_discovery_reports_the_outputs_of_the_device():
    assert reports_of(Device) == [("inst", "SN1", frozenset({"charge_limit"}))]


def test_the_report_does_not_need_a_scheduler():
    seen = []
    host, clock = build(Device, None)
    host.planning._on_outputs = lambda *report: seen.append(report)
    run_host(host, clock)

    assert seen == [("inst", "SN1", frozenset({"charge_limit"}))]


def test_every_use_of_a_profile_reports_once():
    class Twice(Learner):
        async def run(self):
            self.context.use_profile(
                discovery_listing(self.context, "charge_limit"),
                writing(charge_limit="battery"),
                "modbus",
            )
            self.context.use_profile(discovery_listing(self.context), writing(), "modbus")
            await asyncio.Event().wait()

    assert reports_of(Twice) == [
        ("inst", "SN1", frozenset({"battery"})),
        ("inst", "SN1", frozenset()),
    ]


def discovery_listing(context, *listed):
    claims = tuple(
        WritePoint(point=name, minimum=Decimal(0), maximum=Decimal(1)) for name in listed
    )
    return replace(discovery(context), write_points=claims)


def test_an_output_named_only_by_the_profile_is_not_withdrawn():
    cls = using(writing(charge_limit="battery"), "charge_limit")

    assert reports_of(cls) == [("inst", "SN1", frozenset({"battery"}))]


def test_an_output_that_only_lost_one_value_stays_allowed():
    both = writing(charge_limit="roller_0", ac_power="roller_0")

    assert reports_of(using(both, "charge_limit")) == [("inst", "SN1", frozenset({"roller_0"}))]


def test_a_pending_identification_withdraws_nothing(profile):  # noqa: F811
    battery = replace(
        profile.points["battery_power"],
        write=WritePoint(point="battery_power", minimum=Decimal(0), maximum=Decimal(1)),
    )
    written = replace(profile, points={**profile.points, "battery_power": battery})
    seen = []

    async def body():
        s = Setup(written, firmware="1.5")  # too old for battery_power
        s.host.planning._on_outputs = lambda *report: seen.append(report)
        await s.start()
        assert s.entity_points() == ["ac_power"]
        assert dict(s.host.facts.write_points(s.uid)) == {}  # left out for now
        s.reader.firmware = "2.1"
        await s.clock.advance(86_400 + 1)
        assert "battery_power" in s.points()  # planned again, without a new discovery
        s.reader.firmware = "1.9"
        await s.clock.advance(86_400 + 1)
        assert "battery_power" not in s.points()
        await s.finish()

    asyncio.run(body())
    assert seen == [("inst", "SN1", frozenset({"battery_power"}))]


def test_a_failed_discovery_withdraws_nothing():
    class Fails(Device):
        async def discover(self):
            raise RuntimeError("no answer")

    class NeverLearns(Learner):
        async def run(self):
            await asyncio.Event().wait()

    class WrongVariant(Learner):
        async def run(self):
            self.context.use_profile(discovery(self.context), PROFILE, "nope")

    assert reports_of(Fails) == []
    assert reports_of(NeverLearns) == []
    assert reports_of(WrongVariant) == []


def test_a_failing_report_does_not_fail_the_instance(caplog):
    host, clock = build(Device, FakeScheduler())

    def broken(*report):
        raise RuntimeError("secret text")

    host.planning._on_outputs = broken

    assert run_host(host, clock).value == "running"
    assert "RuntimeError" in caplog.text and "secret text" not in caplog.text


# --- what the app and the service do with it ----------------------------------------------------

ALL = ("relay_0", "relay_1", "roller_0")
LIGHT = {"allowed": True, "attached": "light", "confirm": False, "layout": 2}  # as it is stored
R0, R1 = ("netz", "SN1", "relay_0"), ("netz", "SN1", "relay_1")


class Reporting(OutputHooks):
    """The hooks of the test, with the app's memory of the reports."""

    def __init__(self, app):
        super().__init__()
        self.app = app

    def present_outputs(self, integration_id, device_key):
        return self.app.present_outputs(integration_id, device_key)


class World:
    def __init__(self, tmp_path, versions, listener):
        (tmp_path / "platform").mkdir(parents=True)
        self.versions = versions
        self.app = App(RecordingPlatform(tmp_path / "platform"), start_web=False)
        self.control = self.app.control
        self.hooks = Reporting(self.app)
        self.service = service_of(versions, self.hooks, control=self.control)
        self.app.config_versions = versions
        self.app._integrations = self.service
        versions.add_activation_listener(
            self.app._apply_releases if listener == "app" else self.control.apply_version
        )

    def report(self, *present, instance="netz"):
        """What a discovery that shows only `present` leads to."""
        self.hooks.known_outputs[(instance, "SN1")] = {
            key: OutputKind.ROLLER if key == "roller_0" else OutputKind.SWITCH for key in present
        }
        self.app._on_outputs(instance, "SN1", frozenset(present))

    async def settle(self):
        while self.service.releases._withdrawals:
            await asyncio.wait(set(self.service.releases._withdrawals))

    async def stored(self, output="relay_0"):
        content = await content_of(self.versions, self.versions.active_revision)
        return content["integrations"][0]["devices"]["SN1"]["outputs"][output]

    async def allow(self, base, **entries):
        return await self.service.update(base, "netz", outputs_of(**entries))

    def allows(self, output=R0):
        return self.control.allows(output, OutputKind.SWITCH)


def world(tmp_path, body, *, listener="app"):
    """A device `netz` whose two relays are allowed: revision 2."""

    async def run(versions):
        w = World(tmp_path, versions, listener)
        await with_one_device(versions, w.hooks)
        w.report(*ALL)
        assert (await w.allow(1, relay_0=LIGHT, relay_1=LIGHT)).ok
        await w.settle()
        assert versions.active_revision == 2 and w.allows() and w.allows(R1)
        await body(w)
        await w.settle()

    scenario(tmp_path, run)


WITHDRAWN = {**LIGHT, "allowed": False, "withdrawn": True}


def test_a_vanished_output_loses_its_release_in_a_new_version(tmp_path, caplog):
    caplog.set_level(logging.WARNING)

    async def body(w):
        w.report("relay_1", "roller_0")
        await w.settle()

        assert w.versions.active_revision == 3
        assert await w.stored() == WITHDRAWN
        assert await w.stored("relay_1") == LIGHT
        assert w.control.setting(R0) == OutputSetting(attached="light", withdrawn=True)
        assert w.allows(R1)

    world(tmp_path, body)
    warned = [r.getMessage() for r in caplog.records if "output_withdrawn" in r.getMessage()]
    assert warned == ["output_withdrawn: instance netz device SN1 output relay_0"]


def test_a_withdrawal_does_not_ask_for_a_restart(tmp_path):
    async def body(w):
        w.report("relay_1")
        await w.settle()

        assert w.versions.restart_required is False
        assert w.versions.loaded_revision == 3 and w.hooks.applied[-1] == 3

    world(tmp_path, body)


def test_a_withdrawal_leaves_a_waiting_restart_waiting(tmp_path):
    async def body(w):
        w.versions.loaded_revision = 1  # something older waits for a restart

        w.report("relay_1")
        await w.settle()

        assert w.versions.active_revision == 3
        assert w.versions.loaded_revision == 1 and w.versions.restart_required
        assert 3 not in w.hooks.applied

    world(tmp_path, body)


def test_nothing_missing_makes_no_version(tmp_path):
    async def body(w):
        w.report("relay_0", "relay_1")  # what vanished was never allowed
        await w.settle()

        assert w.versions.active_revision == 2

    world(tmp_path, body)


def test_coming_back_does_not_allow_it_again(tmp_path):
    async def body(w):
        w.report("relay_1")
        await w.settle()
        w.report(*ALL)
        await w.settle()

        assert not w.allows()
        assert await w.stored() == WITHDRAWN
        assert w.versions.active_revision == 3

    world(tmp_path, body)


def test_gone_and_back_before_it_is_written_is_still_stored(tmp_path):
    async def body(w):
        w.report("relay_1")
        w.report(*ALL)
        await w.settle()

        assert not w.allows()
        assert await w.stored() == WITHDRAWN  # or a restart would allow it again

    world(tmp_path, body)


def test_it_is_blocked_before_the_version_is_written(tmp_path):
    async def body(w):
        w.report("relay_1")

        assert not w.allows()  # nothing was awaited
        assert w.versions.active_revision == 2
        assert w.allows(R1)

    world(tmp_path, body)


def during_the_next_save(w, what):
    """Run `what` once, after the next draft is saved and before it is activated."""
    save = w.versions.save_draft

    async def saving(*args, **kwargs):
        w.versions.save_draft = save
        result = await save(*args, **kwargs)
        what()
        return result

    w.versions.save_draft = saving


def at_the_next_commit(w, what):
    """Run `what` once, as soon as the next version is committed: after the listener of the
    app, and before the service goes on."""
    due = [what]

    def listener(content):
        if due:
            due.pop()()

    w.versions.add_activation_listener(listener)


@pytest.mark.parametrize("listener", ["app", "plain"])
def test_withdrawing_while_the_user_saves_ends_not_allowed(tmp_path, listener):
    """Review Focus 5, the report first: it comes before the user's version is committed,
    when the output may not be allowed yet."""

    async def body(w):
        assert (await w.allow(2, relay_0=None)).ok
        during_the_next_save(w, lambda: w.report("relay_1"))

        assert (await w.allow(3, relay_0=LIGHT)).ok

        assert not w.allows()  # as soon as the call returns
        await w.settle()
        assert await w.stored() == WITHDRAWN
        assert not w.allows() and w.allows(R1)

    world(tmp_path, body, listener=listener)


def test_a_save_after_the_withdrawal_cannot_allow_it(tmp_path):
    """Review Focus 5, the withdrawal first."""

    async def body(w):
        w.report("relay_1")
        await w.settle()

        stale = await w.allow(2, relay_0=LIGHT)
        new = await w.allow(3, relay_0=LIGHT)

        assert (stale.code, new.code) == ("stale_revision", "invalid_parameter")
        assert not w.allows()

    world(tmp_path, body)


@pytest.mark.parametrize("listener", ["app", "plain"])
def test_a_report_between_the_commit_and_the_end_of_the_save_is_not_forgotten(tmp_path, listener):
    async def body(w):
        at_the_next_commit(w, lambda: w.report("relay_1"))

        assert (await w.allow(2, relay_0=LIGHT)).ok

        assert not w.allows()
        await w.settle()
        assert await w.stored() == WITHDRAWN

    world(tmp_path, body, listener=listener)


def test_a_version_never_allows_what_is_known_to_be_gone_not_even_for_a_moment(tmp_path):
    """The activation goes on after the commit (the backup is written), and commands are
    taken in meanwhile."""

    async def body(w):
        assert (await w.allow(2, relay_0=None)).ok
        during_the_next_save(w, lambda: w.report("relay_1"))
        seen = []
        at_the_next_commit(w, lambda: seen.append(w.allows()))

        assert (await w.allow(3, relay_0=LIGHT)).ok

        assert seen == [False]

    world(tmp_path, body)


@pytest.mark.parametrize("while_gone", [True, False])
def test_a_cancel_after_the_commit_does_not_skip_the_end_of_the_save(tmp_path, while_gone):
    async def body(w):
        saving = None

        def cancel():
            if while_gone:
                w.report("relay_1")
            saving.cancel()

        at_the_next_commit(w, cancel)
        if not while_gone:
            w.control.withdraw(R0)  # the user's saving ends this one
        saving = asyncio.ensure_future(w.allow(2, relay_0=LIGHT))
        with pytest.raises(asyncio.CancelledError):
            await saving

        assert w.versions.loaded_revision == 3 and w.hooks.applied[-1] == 3
        assert w.allows() is not while_gone
        await w.settle()
        assert (await w.stored() == WITHDRAWN) is while_gone

    world(tmp_path, body, listener="plain")


def gone_and_back(w):
    w.report("relay_1")
    w.report(*ALL)


async def vanishing_while_saving(w, when, base):
    """The user saves relay_0 as allowed, sent while it is there; it vanishes and comes
    back at the moment `when` of that request. Returns what `allows` said at the commit."""
    seen = []
    entry = {**LIGHT, "name": "x"}
    if when == "waiting_for_the_lock":
        await w.service._lock.acquire()
        saving = asyncio.ensure_future(w.allow(base, relay_0=entry))
        await asyncio.sleep(0)
        gone_and_back(w)
        w.service._lock.release()
    else:
        if when == "before_the_commit":
            during_the_next_save(w, lambda: gone_and_back(w))
        else:  # gone before the commit, back after it
            during_the_next_save(w, lambda: w.report("relay_1"))
            at_the_next_commit(w, lambda: w.report(*ALL))
        saving = asyncio.ensure_future(w.allow(base, relay_0=entry))
    at_the_next_commit(w, lambda: seen.append(w.allows()))
    assert (await saving).ok
    return seen


WHEN = ["before_the_commit", "back_after_the_commit", "waiting_for_the_lock"]


@pytest.mark.parametrize("listener", ["app", "plain"])
@pytest.mark.parametrize("when", WHEN)
@pytest.mark.parametrize("allowed_before", [True, False])
def test_what_vanished_after_a_request_arrived_is_not_allowed_by_it(
    tmp_path, allowed_before, when, listener
):
    async def body(w):
        base = 2
        if not allowed_before:
            assert (await w.allow(2, relay_0=None)).ok
            base = 3

        seen = await vanishing_while_saving(w, when, base)

        assert seen == [False]  # not even while the activation goes on
        assert not w.allows() and w.allows(R1)
        await w.settle()
        assert await w.stored() == {**WITHDRAWN, "name": "x"}
        assert not w.allows()
        assert w.versions.restart_required is False

    world(tmp_path, body, listener=listener)


def test_a_save_sent_after_it_came_back_allows_it_again(tmp_path):
    """A withdrawal that is not saved yet ends with a request that arrives after it."""

    async def body(w):
        async def broken(*args, **kwargs):
            raise OSError

        save, w.versions.save_draft = w.versions.save_draft, broken
        gone_and_back(w)
        await w.settle()
        w.versions.save_draft = save

        assert (await w.allow(2, relay_0=LIGHT)).ok
        await w.settle()

        assert w.allows() and await w.stored() == LIGHT

    world(tmp_path, body)


def test_vanishing_again_after_a_failed_save_counts_anew(tmp_path):
    async def body(w):
        async def broken(*args, **kwargs):
            raise OSError

        save, w.versions.save_draft = w.versions.save_draft, broken
        w.report("relay_1")  # stays locked, and not saved
        await w.settle()
        w.report(*ALL)
        await w.settle()
        w.versions.save_draft = save

        await vanishing_while_saving(w, "before_the_commit", 2)

        assert not w.allows()
        await w.settle()
        assert (await w.stored())["withdrawn"] is True

    world(tmp_path, body)


def test_a_save_that_fails_does_not_count_as_vanishing_again(tmp_path):
    """The request arrives while the withdrawal is being written, after the output came
    back: the failure of that write must not count against it."""

    async def body(w):
        save = w.versions.save_draft
        sent = []

        async def broken(*args, **kwargs):
            w.versions.save_draft = save
            sent.append(asyncio.ensure_future(w.allow(2, relay_0=LIGHT)))
            await asyncio.sleep(0)  # it waits for the lock now
            w.report(*ALL)
            raise OSError

        w.versions.save_draft = broken
        w.report("relay_1")
        while not sent:
            await asyncio.sleep(0.001)

        assert (await sent[0]).ok
        await w.settle()
        assert w.allows() and await w.stored() == LIGHT

    world(tmp_path, body)


def test_what_was_never_allowed_does_not_show_as_withdrawn(tmp_path):
    async def body(w):
        assert (await w.allow(2, relay_0={**LIGHT, "allowed": False})).ok

        w.report("relay_1")

        assert w.control.setting(R0) == OutputSetting(attached="light")
        await w.settle()
        assert w.versions.active_revision == 3

    world(tmp_path, body)


def test_a_failed_write_keeps_it_blocked(tmp_path, caplog):
    async def body(w):
        async def broken(*args, **kwargs):
            raise OSError("secret text")

        w.versions.save_draft = broken
        w.report("relay_1")
        await w.settle()

        assert await w.service.releases.withdraw_outputs("netz", "SN1") is False
        assert not w.allows() and w.allows(R1)
        assert w.versions.active_revision == 2

    world(tmp_path, body)
    assert "output_withdraw_not_saved: instance netz device SN1 (OSError)" in caplog.text
    assert "secret text" not in caplog.text


def writing_master_data(w, times):
    """Before each of the next `times` drafts of the service, another change gets in."""
    save, activate = w.versions.save_draft, w.versions.activate
    calls = []

    async def saving(content, base, **kwargs):
        calls.append(base)
        if len(calls) <= times:
            current = await content_of(w.versions, base)
            current["integrations"][0]["title"] = f"renamed {len(calls)}"
            other = await save(current, base, origin="ui")
            assert (await activate(other.revision, base)).ok
        return await save(content, base, **kwargs)

    w.versions.save_draft = saving
    return calls


@pytest.mark.parametrize("times", [1, 2])
def test_master_data_written_in_between_is_kept(tmp_path, times):
    async def body(w):
        calls = writing_master_data(w, times)

        w.report("relay_1")
        await w.settle()

        assert len(calls) == times + 1
        assert await w.stored() == WITHDRAWN
        content = await content_of(w.versions, w.versions.active_revision)
        assert content["integrations"][0]["title"] == f"renamed {times}"

    world(tmp_path, body)


def test_it_gives_up_after_three_attempts_and_stays_blocked(tmp_path, caplog):
    async def body(w):
        calls = writing_master_data(w, 99)

        w.report("relay_1")
        await w.settle()

        assert len(calls) == 3
        assert not w.allows()
        assert (await w.stored())["allowed"] is True

    world(tmp_path, body)
    assert "output_withdraw_not_saved: instance netz device SN1 (stale_revision)" in caplog.text


def test_a_failed_write_locks_what_a_version_had_unlocked_meanwhile(tmp_path):
    async def body(w):
        async def broken(*args, **kwargs):
            w.control.forget_withdrawn(R0)
            raise OSError

        w.versions.save_draft = broken
        w.report("relay_1")
        await w.settle()

        assert not w.allows()

    world(tmp_path, body)


def test_the_user_can_allow_it_again_by_saving(tmp_path):
    async def body(w):
        w.report("relay_1")
        await w.settle()
        w.report(*ALL)
        await w.settle()

        assert (await w.allow(3, relay_0=LIGHT)).ok
        await w.settle()

        assert w.allows()
        assert await w.stored() == LIGHT
        assert w.versions.active_revision == 4

    world(tmp_path, body)


@pytest.mark.parametrize("listener", ["app", "plain"])
def test_going_back_after_a_failed_removal_does_not_revive_it(tmp_path, listener):
    """The version without the instance ends the withdrawal in memory, and going back
    brings the release of before, which was not yet stored as withdrawn."""

    async def body(w):
        w.hooks.stop_fail = True
        w.report("relay_1")
        # the removal takes the lock before the withdrawal runs
        result = await w.service.remove(2, "netz")

        assert result.code == "stop_failed"
        assert not w.allows() and w.allows(R1)
        await w.settle()
        assert await w.stored() == WITHDRAWN

    world(tmp_path, body, listener=listener)


async def failing_removal(w, when):
    """relay_0 vanishes at the moment `when` of a removal that then ends stop_failed."""
    w.hooks.stop_fail = True
    if when == "back_before_the_commit":
        during_the_next_save(w, lambda: gone_and_back(w))
    elif when == "back_during_the_stop":
        during_the_next_save(w, lambda: w.report("relay_1"))
        stop = w.hooks.stop

        async def stopping(*args):
            w.report(*ALL)
            await stop(*args)

        w.hooks.stop = stopping
    elif when == "withdrawn_earlier_and_not_saved":

        async def broken(*args, **kwargs):
            raise OSError

        save, w.versions.save_draft = w.versions.save_draft, broken
        gone_and_back(w)
        await w.settle()
        w.versions.save_draft = save
    if when != "while_it_waits_for_the_lock":
        return await w.service.remove(2, "netz")
    await w.service._lock.acquire()
    removing = asyncio.ensure_future(w.service.remove(2, "netz"))
    await asyncio.sleep(0)
    gone_and_back(w)
    w.service._lock.release()
    return await removing


@pytest.mark.parametrize(
    "when",
    [
        "back_before_the_commit",
        "back_during_the_stop",
        "while_it_waits_for_the_lock",
        "withdrawn_earlier_and_not_saved",
    ],
)
def test_a_failing_removal_does_not_revive_what_came_back(tmp_path, when):
    async def body(w):
        result = await failing_removal(w, when)

        assert result.code == "stop_failed"
        assert not w.allows() and w.allows(R1)
        await w.settle()
        assert await w.stored() == WITHDRAWN  # or a restart would allow it again
        assert not w.allows()

    world(tmp_path, body)


@pytest.mark.parametrize("saved", [True, False])
def test_an_instance_added_again_can_be_allowed_by_saving(tmp_path, saved):
    async def body(w):
        save = w.versions.save_draft
        if not saved:

            async def broken(*args, **kwargs):
                raise OSError

            w.versions.save_draft = broken
        w.report("relay_1")
        await w.settle()
        w.versions.save_draft = save
        assert (await w.service.remove(w.versions.active_revision, "netz")).ok
        entry = {**integration(), "settings": {"format": "sml", "serial": "A1"}}
        added = await w.service.add(w.versions.active_revision, entry, resource())
        assert added.ok
        w.report(*ALL)

        assert (await w.allow(added.revision, relay_0=LIGHT)).ok
        await w.settle()

        assert w.allows() and await w.stored() == LIGHT

    world(tmp_path, body)


def test_a_release_that_a_removed_instance_brings_back_stays_locked(tmp_path):
    async def body(w):
        async def broken(*args, **kwargs):
            raise OSError

        save, w.versions.save_draft = w.versions.save_draft, broken
        gone_and_back(w)
        await w.settle()
        w.versions.save_draft = save
        assert (await w.service.remove(2, "netz")).ok

        assert (await w.versions.revert(2, w.versions.active_revision)).ok

        assert not w.allows() and w.allows(R1)

    world(tmp_path, body)


def test_a_rolled_back_add_checks_the_outputs_again(tmp_path):
    async def body(w):
        # the report is known, and nothing locked the output yet
        w.app._reported_outputs[("netz", "SN1")] = frozenset({"relay_1"})
        w.hooks.fail = "start_failed"
        entry = {"id": "zwei", "plugin": "meter", "settings": {"serial": "B2"}}
        entry["connection"] = {"resource": "ir", "address": "2"}

        result = await w.service.add(2, entry, None)

        assert result.rolled_back
        assert not w.allows() and w.allows(R1)
        await w.settle()
        assert await w.stored() == WITHDRAWN

    world(tmp_path, body, listener="plain")


def test_closing_waits_for_a_withdrawal(tmp_path):
    async def body(w):
        w.report("relay_1")

        await w.service.releases.close(5)

        assert await w.stored() == WITHDRAWN
        w.service.releases.start_withdrawal("netz", "SN1")
        assert not w.service.releases._withdrawals

    world(tmp_path, body)


def test_closing_cancels_a_withdrawal_that_does_not_end(tmp_path, caplog):
    async def body(w):
        await w.service._lock.acquire()
        w.report("relay_1")

        await w.service.releases.close(0.01)

        assert not w.service.releases._withdrawals and not w.allows()
        w.service._lock.release()

    world(tmp_path, body)
    assert "output_withdraw_not_saved: instance netz device SN1 (stopped)" in caplog.text


def test_a_yaml_instance_only_gets_a_warning(tmp_path, caplog):
    async def run(versions):
        (tmp_path / "platform").mkdir(parents=True)
        app = App(RecordingPlatform(tmp_path / "platform"), start_web=False)
        entry = {"id": "netz", "devices": {"SN1": {"outputs": {"relay_0": LIGHT}}}}
        app.control = ControlState(
            releases={R0: OutputSetting.from_entry(LIGHT)}, yaml_instances=frozenset({"netz"})
        )
        app.config_versions = versions
        service = app._integration_service()

        app._on_outputs("netz", "SN1", frozenset())

        assert app.control.allows(R0, OutputKind.SWITCH)
        assert not service.releases._withdrawals and versions.active_revision is None
        assert entry["devices"]["SN1"]["outputs"]["relay_0"] == LIGHT

    scenario(tmp_path, run)
    assert "output_gone_yaml: instance netz device SN1 output relay_0" in caplog.text


def test_without_versions_it_stays_blocked_and_says_so(tmp_path, caplog):
    app = App(RecordingPlatform(tmp_path), start_web=False)
    app.control = ControlState(releases={R0: OutputSetting.from_entry(LIGHT)})

    app._on_outputs("netz", "SN1", frozenset())

    assert not app.control.allows(R0, OutputKind.SWITCH)
    assert "output_withdraw_not_saved: instance netz device SN1 (no_versions)" in caplog.text


def test_the_running_app_withdraws_what_a_discovery_no_longer_shows(tmp_path):
    """The wiring from the host over the app to the stored version: the output is allowed
    while the platform runs, and after a restart the profile does not write it any more."""
    forget_writer_modules()
    platform = RecordingPlatform(tmp_path)
    plugins = plugins_with_writer(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        "resources:\n"
        "  - {id: bus1, kind: tcp, host: 127.0.0.1, port: 59999, adapter: modbus_tcp}\n",
        encoding="utf-8",
    )
    entry = {
        "id": "dev",
        "plugin": "writer_device",
        "settings": {"serial": "sn1"},
        "connection": {"resource": "bus1", "address": "1"},
        "profile": "ex_1000",
        "variant": "modbus",
    }
    release = {"sn1": {"charge_limit": {"allowed": True, "attached": "other"}}}
    key = ("dev", "sn1", "charge_limit")
    out = {}

    async def until(predicate):
        for _ in range(500):
            if predicate():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("never happened")

    async def allow(app):
        service = app._integration_service()
        added = await service.add(None, entry, None)
        assert added.ok, added
        await until(lambda: app.live_hooks().present_outputs("dev", "sn1") is not None)
        allowed = await service.update(added.revision, "dev", {"outputs": release})
        assert allowed.ok, allowed
        out["allowed"] = app.control.allows(key, OutputKind.VALUE)

    async def look(app):
        await until(lambda: app.config_versions.active_revision == 3)
        await until(lambda: not app._integration_service().releases._withdrawals)
        _, saved = await app._integration_service().saved("dev")
        out["saved"] = saved["devices"]["sn1"]["outputs"]["charge_limit"]
        out["restart"] = app.config_versions.restart_required

    try:
        run_app(platform, allow)
        written = plugins / "writer_device" / "profiles" / "ex_1000.yaml"
        text = written.read_text(encoding="utf-8")
        line = next(x for x in text.splitlines(keepends=True) if x.strip().startswith("write:"))
        written.write_text(text.replace(line, ""), encoding="utf-8")
        forget_writer_modules()
        _app, code, _events, _logs = run_app(platform, look)
    finally:
        forget_writer_modules()

    assert code == 0 and out["allowed"]
    assert out["saved"] == {
        "allowed": False,
        "attached": "other",
        "confirm": False,
        "layout": 2,
        "withdrawn": True,
    }
    assert out["restart"] is False


def test_a_report_after_closing_says_that_nothing_is_saved(tmp_path, caplog):
    async def body(w):
        await w.service.releases.close(1)

        w.report("relay_1")

        assert not w.allows() and not w.service.releases._withdrawals

    world(tmp_path, body)
    assert "output_withdraw_not_saved: instance netz device SN1 (closed)" in caplog.text


def test_closing_does_not_wait_for_a_database_that_hangs(tmp_path):
    """The commit is seen through even when cancelled, so only a bound ends the wait."""

    async def body(w):
        release = threading.Event()
        check = w.versions._check
        calls = []

        def checking(content, revision):
            calls.append(revision)
            if len(calls) == 2:  # the check of activate, right before the commit
                w.versions._db.submit(lambda conn: release.wait(8))
            return check(content, revision)

        w.versions._check = checking
        w.report("relay_1")
        while len(calls) < 2:
            await asyncio.sleep(0.001)
        (task,) = w.service.releases._withdrawals
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            await w.service.releases.close(0.4)
            took = loop.time() - started
            assert not task.done()  # left behind
        finally:
            release.set()
            await asyncio.wait([task])

        assert took < 2

    world(tmp_path, body)
