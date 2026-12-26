"""The master switch of control over the API: read it, and switch it while the platform runs."""

import asyncio
import sqlite3
from decimal import Decimal

import httpx
import pytest
from command_fixtures import all_rows, until
from control_fixtures import SimDevice, control_env, released_limit, version
from net import free_port, wait_until
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from test_app import RecordingPlatform, run_app
from test_app_auth import seed_operator
from test_app_commands_api import Client
from test_app_control import (
    ALLOWED,
    charge_limit,
    forget_writer_modules,
    plugins_with_writer,
    writes_of,
)
from test_config_versions import active as activate_version
from test_integration_service import (
    FakeHooks,
    content_of,
    integration,
    resource,
    scenario,
    service_of,
    with_one_device,
)
from test_outputs_api import as_principal, translator
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.config.loader import load_yaml
from confluxius.config_service import MasterDataService
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin
from confluxius.core.credentials import Principal, Role
from confluxius.core.draftload import DraftLoad
from confluxius.core.loadcheck import LoadFinding
from confluxius.core.outputs import ControlState
from confluxius.integration_service import LiveStartError
from confluxius.storage.commands import command_events
from confluxius.version_changes import ChangeResult
from confluxius.web.access import POLICY
from confluxius.web.api import create_app
from confluxius.web.control_routes import build_control_routes
from confluxius.web.serialize import error_body

PATH = "/api/v1/control"


def with_control(versions, **options):
    control = ControlState(**options)
    versions.add_activation_listener(control.apply_version)
    return control


def switch_of(service):
    """What the routes get: the releases of the real service, or a fake as it is."""
    return getattr(service, "releases", service)


def operator_app(service):
    return create_app(FakeProvider(), translator(), auth=FakeGate(), control=switch_of(service))


async def call(app, method="GET", token=OPERATOR, body=None, *, content=None):
    """`content`: a body as raw bytes instead of `body`."""
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    if content is None:
        return await request(app, PATH, method=method, headers=headers, json=body)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8470") as client:
        return await client.request(method, PATH, headers=headers, content=content)


async def switch(app, base, on, token=OPERATOR):
    return await call(app, "PUT", token, {"base_revision": base, "active": on})


def code_of(reply):
    return reply.status_code, reply.json()["error"]["code"]


async def one_device(versions, **control_options):
    """Revision 1 holds one device; the switch has never been saved."""
    control = with_control(versions, **control_options)
    hooks = FakeHooks()
    service = service_of(versions, hooks, control=control)
    await with_one_device(versions, hooks)  # through a service of its own
    return service, hooks, control


# --- switching --------------------------------------------------------------------------------


def test_switching_on_and_off_works_without_restart_required(tmp_path):
    async def body(versions):
        service, hooks, control = await one_device(versions)
        app = operator_app(service)

        on = await switch(app, 1, True)

        assert on.status_code == 200, on.text
        assert on.json() == {"ok": True, "state": None, "revision": 2, "restart_required": False}
        assert control.active is True
        assert (await content_of(versions, 2))["control"] == {"active": True}
        assert versions.loaded_revision == 2 and hooks.applied[-1] == 2
        calls = list(hooks.calls)

        off = await switch(app, 2, False)

        assert off.status_code == 200, off.text
        assert off.json() == {"ok": True, "state": None, "revision": 3, "restart_required": False}
        assert control.active is False
        assert (await content_of(versions, 3))["control"] == {"active": False}
        assert versions.restart_required is False
        assert hooks.calls == calls  # nothing is restarted

    scenario(tmp_path, body)


def test_switching_keeps_the_rest_of_the_version_and_of_its_section(tmp_path):
    async def body(versions):
        control = with_control(versions)
        await activate_version(versions, {"control": {"active": False, "keep_days": 100}})
        service = service_of(versions, FakeHooks(), control=control)

        result = await service.releases.set_control_active(1, True)

        assert result.ok, result
        assert await content_of(versions, 2) == {"control": {"active": True, "keep_days": 100}}

    scenario(tmp_path, body)


def test_the_first_version_can_be_the_one_that_switches_on(tmp_path):
    async def body(versions):
        control = with_control(versions)
        app = operator_app(service_of(versions, FakeHooks(), control=control))

        reply = await switch(app, None, True)

        assert reply.status_code == 200, reply.text
        assert (reply.json()["revision"], reply.json()["restart_required"]) == (1, False)
        assert control.active is True

    scenario(tmp_path, body)


async def a_change_that_waits(versions, base):
    """A new version (it names the plant) that the platform has not taken over."""
    content = {**await content_of(versions, base), "name": "Haus"}
    saved = await versions.save_draft(content, base, origin="ui")
    assert (await versions.activate(saved.revision, base)).ok


def test_a_waiting_change_stays_waiting(tmp_path):
    async def body(versions):
        service, hooks, control = await one_device(versions)
        await a_change_that_waits(versions, 1)  # revision 2 waits for a restart
        applied = list(hooks.applied)

        result = await service.releases.set_control_active(2, True)

        assert (result.ok, result.revision, result.restart_required) == (True, 3, True)
        assert control.active is True  # the switch applies at once all the same
        assert versions.loaded_revision == 1 and versions.restart_required is True
        assert hooks.applied == applied

    scenario(tmp_path, body)


def test_master_data_written_later_keeps_the_switch(tmp_path):
    async def body(versions):
        service, _hooks, control = await one_device(versions)
        assert (await service.releases.set_control_active(1, True)).ok
        master = MasterDataService(
            versions,
            settings=lambda: {"language": "en"},
            yaml_sections=frozenset,
            translator=translator(),
            apply=lambda values: None,
        )

        written = await master.write(2, {"name": "Haus"})

        assert written.ok, written
        assert (await content_of(versions, 3))["control"] == {"active": True}
        assert control.active is True

    scenario(tmp_path, body)


def test_a_stale_revision_is_409(tmp_path):
    """For switching on; an off is saved whatever its base is."""

    async def body(versions):
        service, _hooks, control = await one_device(versions)
        app = operator_app(service)

        for base in (0, 2, None):
            reply = await switch(app, base, True)
            assert code_of(reply) == (409, "stale_revision"), base
            assert reply.json()["error"]["params"] == {"active": 1}

        assert versions.active_revision == 1 and control.active is False

    scenario(tmp_path, body)


def test_of_two_ons_on_the_same_base_only_one_counts(tmp_path):
    async def body(versions):
        service, _hooks, _control = await one_device(versions)

        first, second = await asyncio.gather(
            service.releases.set_control_active(1, True),
            service.releases.set_control_active(1, True),
        )

        assert (first.ok, second.ok, second.code) == (True, False, "stale_revision")
        assert versions.active_revision == 2

    scenario(tmp_path, body)


def test_an_off_arriving_while_an_on_is_saved_ends_off(tmp_path):
    async def body(versions):
        service, _hooks, control = await one_device(versions)
        seen = []
        versions.add_activation_listener(lambda content: seen.append(control.active))

        # the on holds the lock until the off has queued up: without the gate it can be done
        # before the test has looked (where one poll of `until` takes longer than the save)
        gate = asyncio.Event()
        save = service.releases._save_switch

        async def held(base_revision, active):
            await gate.wait()
            return await save(base_revision, active)

        service.releases._save_switch = held
        on = asyncio.ensure_future(service.releases.set_control_active(1, True))
        await until(service._lock.locked)
        off = asyncio.ensure_future(service.releases.set_control_active(1, False))
        await until(lambda: len(service._lock._waiters or ()) == 1)
        gate.set()
        first, second = await asyncio.gather(on, off)

        assert first.ok and second.ok, (first, second)
        assert seen == [False, False]  # not even between the two versions
        assert control.active is False and control.blocked_off is False
        assert (await content_of(versions, 3))["control"] == {"active": False}

    scenario(tmp_path, body)


def test_an_off_that_fails_behind_a_running_on_keeps_control_off(tmp_path):
    async def body(versions):
        service, _hooks, control = await one_device(versions)
        # the on holds the lock until the test lets it go: without the gate it can be done
        # before the off has queued up (on a fast machine it is, within one poll of `until`)
        gate = asyncio.Event()
        save = service.releases._save_switch

        async def held(base_revision, active):
            await gate.wait()
            return await save(base_revision, active)

        service.releases._save_switch = held
        on = asyncio.ensure_future(service.releases.set_control_active(1, True))
        await until(service._lock.locked)
        off = asyncio.ensure_future(service.releases.set_control_active(1, False))
        await until(lambda: len(service._lock._waiters or ()) == 1)
        off.cancel()  # while it waits for the lock
        gate.set()
        await asyncio.gather(on, off, return_exceptions=True)

        assert on.result().ok
        assert (await content_of(versions, 2))["control"] == {"active": True}
        assert control.active is False
        assert (await service.releases.control_info())["unsaved_off"] is True

    scenario(tmp_path, body)


def test_the_switch_waits_for_the_lock_of_the_other_changes(tmp_path):
    async def body(versions):
        service, _hooks, _control = await one_device(versions)

        async with service._lock:
            task = asyncio.ensure_future(service.releases.set_control_active(1, True))
            await until(lambda: len(service._lock._waiters or ()) == 1)
            assert not task.done() and versions.active_revision == 1
        assert (await task).ok

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("yaml", "at_start", "wanted"),
    [
        ("control: {active: true}\n", True, False),
        ("control: {active: true}\n", True, True),
        ("control: {active: false}\n", False, True),
        ("control: {keep_days: 400}\n", False, True),  # without `active`
        ("control: {keep_days: 400}\n", False, False),
    ],
)
def test_a_yaml_control_section_is_read_only_both_ways(tmp_path, yaml, at_start, wanted):
    async def body(versions):
        raw = load_yaml(base / "confluxius.yaml").data
        control = ControlState.at_start({"control": {"active": at_start}}, raw)
        versions.add_activation_listener(control.apply_version)
        service = service_of(versions, FakeHooks(), control=control)
        app = operator_app(service)

        reply = await switch(app, None, wanted)

        assert code_of(reply) == (409, "section_owned_by_yaml")
        assert "control_off_unsaved" not in reply.json()
        assert await versions.list() == [] and control.active is at_start
        assert control.blocked_off is False
        assert (await call(app)).json() == {
            "active": at_start,
            "source": "yaml",
            "editable": False,
            "revision": None,
            "unsaved_off": False,
        }

    base = tmp_path / "yaml"
    base.mkdir()
    (base / "confluxius.yaml").write_text(yaml, encoding="utf-8")
    scenario(base, body)


def test_a_service_without_the_state_switches_nothing(tmp_path):
    async def body(versions):
        service = service_of(versions, FakeHooks())

        result = await service.releases.set_control_active(None, True)

        assert (result.ok, result.code) == (False, "control_not_available")
        assert await versions.list() == []

    scenario(tmp_path, body)


def test_a_refused_off_is_answered_and_control_is_off_all_the_same(tmp_path):
    async def body(versions):
        service, _hooks, control = await one_device(versions)
        assert (await service.releases.set_control_active(1, True)).ok
        # the file got a section of its own after the start: it now clashes with the version
        (tmp_path / "confluxius.yaml").write_text("control: {keep_days: 400}\n", encoding="utf-8")

        reply = await switch(operator_app(service), 2, False)

        assert code_of(reply) == (422, "invalid")
        assert [issue["code"] for issue in reply.json()["issues"]] == ["section_owned_by_yaml"]
        assert reply.json()["control_off_unsaved"] is True
        assert versions.active_revision == 2 and control.active is False
        assert (await service.releases.control_info())["unsaved_off"] is True
        assert [v.state for v in await versions.list() if v.state == "draft"] == []

    scenario(tmp_path, body)


# --- off always takes effect -------------------------------------------------------------------


async def switched_on(versions):
    service, hooks, control = await one_device(versions)
    assert (await service.releases.set_control_active(1, True)).ok  # revision 2
    return service, hooks, control


def master_of(versions):
    return MasterDataService(
        versions,
        settings=lambda: {"language": "en"},
        yaml_sections=frozenset,
        translator=translator(),
        apply=lambda values: None,
    )


@pytest.mark.parametrize("fail", [None, "start_failed"])
def test_off_takes_effect_during_a_running_add_and_is_stored_afterwards(tmp_path, fail):
    async def body(versions):
        service, _hooks, control = await switched_on(versions)
        entered, gate = asyncio.Event(), asyncio.Event()

        class Slow(FakeHooks):
            async def start(self, resource_id, integration_id):
                entered.set()
                await gate.wait()
                if fail:
                    raise LiveStartError(fail)
                return "running"

        service._hooks = Slow()
        entry = {**integration("two", "r2"), "settings": {"format": "sml", "serial": "B2"}}
        adding = asyncio.ensure_future(service.add(2, entry, resource("r2", "/dev/ttyUSB1")))
        await entered.wait()
        app = operator_app(service)

        off = asyncio.ensure_future(switch(app, 2, False))  # the revision seen before the add
        await until(lambda: not control.active)

        assert not adding.done() and not off.done()
        shown = (await call(app)).json()
        assert (shown["active"], shown["unsaved_off"]) == (False, True)

        gate.set()
        added, reply = await adding, await off

        assert added.ok is (fail is None)
        assert reply.status_code == 200, reply.text
        last = reply.json()["revision"]
        assert last == versions.active_revision
        assert (await content_of(versions, last))["control"] == {"active": False}
        assert control.active is False and control.blocked_off is False
        assert (await service.releases.control_info())["unsaved_off"] is False

    scenario(tmp_path, body)


def test_an_off_with_a_stale_base_is_saved(tmp_path):
    async def body(versions):
        service, hooks, control = await switched_on(versions)
        await a_change_that_waits(versions, 2)
        applied = list(hooks.applied)

        for base in (1, None, 99):
            reply = await switch(operator_app(service), base, False)
            assert reply.status_code == 200, reply.text
            assert reply.json()["restart_required"] is True

        content = await content_of(versions, versions.active_revision)
        assert content["control"] == {"active": False} and content["name"] == "Haus"
        assert control.active is False and control.blocked_off is False
        assert hooks.applied == applied

    scenario(tmp_path, body)


@pytest.mark.parametrize("times", [1, 2, 3])
def test_an_off_tries_three_times_against_writes_in_between(tmp_path, times):
    async def body(versions):
        service, _hooks, control = await switched_on(versions)
        master, activate, left = master_of(versions), versions.activate, [times]

        async def overtaken(revision, expected_active):
            if left[0]:
                left[0] -= 1
                versions.activate = activate
                assert (await master.write(expected_active, {"name": f"n{left[0]}"})).ok
                versions.activate = overtaken
            return await activate(revision, expected_active)

        versions.activate = overtaken

        reply = await switch(operator_app(service), 2, False)

        versions.activate = activate
        assert control.active is False
        content = await content_of(versions, versions.active_revision)
        assert content["name"] == "n0"  # what came in between is kept
        if times < 3:
            assert reply.status_code == 200, reply.text
            assert content["control"] == {"active": False} and control.blocked_off is False
        else:
            assert code_of(reply) == (409, "stale_revision")
            assert reply.json()["control_off_unsaved"] is True
            assert content["control"] == {"active": True} and control.blocked_off is True
        assert [v.state for v in await versions.list() if v.state == "draft"] == []

    scenario(tmp_path, body)


class Overbooked:
    """Every look finds a run longer than before: a change always seems to add to the load."""

    seconds = 9.0

    def estimate(self, config):
        self.seconds -= 1.0  # the draft is looked at first, then what is active
        finding = LoadFinding("interval_shorter_than_run", "ir", "netz/a", self.seconds)
        return DraftLoad((finding,), ())


def broken_yaml(versions, monkeypatch, tmp_path):
    path = tmp_path / "confluxius.yaml"
    good = path.read_text(encoding="utf-8")
    path.write_text("web: {\n", encoding="utf-8")
    return lambda: path.write_text(good, encoding="utf-8")


def overbooked_bus(versions, monkeypatch, tmp_path):
    versions.set_estimator(Overbooked())
    return lambda: versions.set_estimator(None)


def broken_database(versions, monkeypatch, tmp_path):
    real = versions._db.call

    async def fail(work):
        raise sqlite3.OperationalError("disk I/O error at a secret place")

    versions._db.call = fail
    return lambda: setattr(versions._db, "call", real)


def a_bug(versions, monkeypatch, tmp_path):
    real = versions.save_draft

    async def fail(*args, **kwargs):
        raise KeyError("secret")

    versions.save_draft = fail
    return lambda: setattr(versions, "save_draft", real)


@pytest.mark.parametrize(
    ("cause", "answer"),
    [
        (broken_yaml, (422, "invalid")),
        (overbooked_bus, (422, "load_not_feasible")),
        (broken_database, (500, "internal_error")),
        (a_bug, (500, "internal_error")),
    ],
)
def test_a_failed_off_keeps_control_off(tmp_path, monkeypatch, caplog, cause, answer):
    async def body(versions):
        service, _hooks, control = await switched_on(versions)
        repair = cause(versions, monkeypatch, tmp_path)

        reply = await switch(operator_app(service), 2, False)

        assert code_of(reply) == answer
        assert reply.json()["control_off_unsaved"] is True
        assert control.active is False and control.summary()["active"] is False
        repair()
        # a later activation of a version that still says on does not switch on again
        assert (await master_of(versions).write(2, {"name": "Haus"})).ok
        assert (await content_of(versions, versions.active_revision))["control"] == {"active": True}
        assert control.active is False
        shown = (await call(operator_app(service))).json()
        assert (shown["active"], shown["unsaved_off"]) == (False, True)
        assert "secret" not in caplog.text

    scenario(tmp_path, body)


def test_a_cancelled_off_keeps_control_off(tmp_path):
    async def body(versions):
        service, _hooks, control = await switched_on(versions)
        async with service._lock:
            off = asyncio.ensure_future(service.releases.set_control_active(2, False))
            await until(lambda: len(service._lock._waiters or ()) == 1)
            off.cancel()
            await asyncio.gather(off, return_exceptions=True)

        assert off.cancelled() and versions.active_revision == 2
        assert (await master_of(versions).write(2, {"name": "Haus"})).ok
        assert control.active is False
        assert (await service.releases.control_info())["unsaved_off"] is True

    scenario(tmp_path, body)


def test_the_stored_content_that_cannot_be_read_counts_as_not_saying_off(tmp_path):
    async def body(versions):
        service, _hooks, control = await switched_on(versions)
        repair = broken_database(versions, None, tmp_path)
        assert (await switch(operator_app(service), 2, False)).status_code == 500

        shown = await service.releases.control_info()

        assert shown == {
            "active": False,
            "source": "version",
            "editable": True,
            "revision": 2,
            "unsaved_off": True,
        }
        control.lift_block(control.off_ticket)
        with pytest.raises(sqlite3.OperationalError):
            await service.releases.control_info()  # without a block there is nothing safe to say
        repair()

    scenario(tmp_path, body)


@pytest.mark.parametrize("stored_says_on", [True, False])
def test_a_successful_on_lifts_the_block(tmp_path, stored_says_on):
    async def body(versions):
        service, _hooks, control = await one_device(versions)
        base = 1
        if stored_says_on:
            assert (await service.releases.set_control_active(1, True)).ok
            base = 2
        control.block_off()  # what a failed off leaves behind
        app = operator_app(service)

        refused = await switch(app, base - 1, True)

        assert code_of(refused) == (409, "stale_revision")
        assert "control_off_unsaved" not in refused.json()
        assert control.active is False and control.blocked_off is True

        reply = await switch(app, base, True)

        assert reply.status_code == 200, reply.text
        assert control.active is True and control.blocked_off is False
        assert (await call(app)).json()["unsaved_off"] is False

    scenario(tmp_path, body)


# --- without a service ----------------------------------------------------------------------


def app_without_service(state, gate=None):
    return create_app(FakeProvider(), translator(), auth=gate or FakeGate(), control_state=state)


def test_an_off_without_a_service_blocks_and_says_that_nothing_is_saved():
    state = ControlState(active=True)

    reply = asyncio.run(switch(app_without_service(state), 7, False))

    assert code_of(reply) == (503, "config_unavailable")
    assert reply.json()["control_off_unsaved"] is True
    assert state.active is False and state.blocked_off is True


def test_an_on_without_a_service_lifts_nothing():
    state = ControlState(active=True)
    state.block_off()

    reply = asyncio.run(switch(app_without_service(state), 7, True))

    assert code_of(reply) == (503, "config_unavailable")
    assert "control_off_unsaved" not in reply.json()
    assert state.active is False


def test_without_a_service_a_yaml_switch_stays_as_it_is():
    state = ControlState(active=True, yaml_owns_switch=True)

    reply = asyncio.run(switch(app_without_service(state), None, False))

    assert code_of(reply) == (409, "section_owned_by_yaml")
    assert "control_off_unsaved" not in reply.json()
    assert state.active is True and state.blocked_off is False


@pytest.mark.parametrize(
    ("gate", "token", "sent", "status"),
    [
        (FakeGate(enforcing=False), None, False, 401),
        (FakeGate(), None, False, 401),
        (FakeGate(), VIEWER, False, 403),
        (FakeGate(), OPERATOR, "false", 422),
    ],
)
def test_without_a_service_only_an_operators_well_formed_off_blocks(gate, token, sent, status):
    state = ControlState(active=True)

    reply = asyncio.run(switch(app_without_service(state, gate), 1, sent, token))

    assert reply.status_code == status
    assert state.active is True and state.blocked_off is False


@pytest.mark.parametrize(("token", "status"), [(None, 401), (VIEWER, 403)])
def test_a_refused_login_blocks_nothing(tmp_path, token, status):
    async def body(versions):
        service, _hooks, control = await switched_on(versions)
        app = create_app(
            FakeProvider(),
            translator(),
            auth=FakeGate(),
            control=switch_of(service),
            control_state=control,
        )

        assert (await switch(app, 2, False, token)).status_code == status
        assert control.active is True and control.blocked_off is False

    scenario(tmp_path, body)


def test_switching_off_stops_commands_even_while_saving_fails(tmp_path):
    async def body(versions):
        async with control_env(tmp_path / "env", ("SN1", "hang"), button=True) as env:
            versions.add_activation_listener(
                lambda content: env.control.apply_version(as_the_host_names_it(content))
            )
            await activate_version(versions, switched_version())
            service = service_of(versions, FakeHooks(), control=env.control)
            limit, pulse = env.entity_ids["SN1"], env.button_ids["SN1"]

            async def send(entity_id, value):
                return await env.manager.submit(
                    entity_id=entity_id, setpoint=Decimal(value), origin=Origin.USER
                )

            running = await send(limit, 1000)
            await until(lambda: len(SimDevice.calls) == 1)
            waiting = await send(pulse, 1)
            assert waiting.state is S.QUEUED, waiting
            broken_database(versions, None, tmp_path)

            reply = await switch(operator_app(service), 1, False)
            assert reply.status_code == 500, reply.text

            late = [await send(limit, 2000), await send(pulse, 1)]
            # checked first: a command that got in would never end on the fake clock
            assert [(s.state, s.reason) for s in late] == [(S.REJECTED, "control_off")] * 2
            await env.clock.advance(env.settings.execute_timeout_seconds + 1)
            ended = await env.manager.wait(waiting.id, 5)
            await env.manager.wait(running.id, 5)
            rows = {row.id: row for row in await all_rows(env.db)}

            assert (ended.state, ended.reason) == (S.FAILED, "control_off")
            assert all(rows[sub.id].sent_at is None for sub in [waiting, *late])
            assert SimDevice.calls == [("SN1", "charge_limit", Decimal(1000))]

    scenario(tmp_path / "versions", body)


# --- reading ----------------------------------------------------------------------------------


def test_the_switch_tells_where_it_comes_from(tmp_path):
    async def body(versions):
        service, _hooks, _control = await one_device(versions)
        app = operator_app(service)

        before = (await call(app)).json()
        await service.releases.set_control_active(1, True)
        after = (await call(app)).json()

        shown = {"editable": True, "unsaved_off": False}
        assert before == {"active": False, "source": "default", "revision": 1, **shown}
        assert after == {"active": True, "source": "version", "revision": 2, **shown}

    scenario(tmp_path, body)


def test_the_shown_state_is_the_one_that_applies_now(tmp_path):
    """Not what the version says: a state that closed itself is off."""

    async def body(versions):
        service, _hooks, control = await one_device(versions)
        await service.releases.set_control_active(1, True)
        control.close()

        shown = await service.releases.control_info()

        assert (shown["active"], shown["source"], shown["revision"]) == (False, "version", 2)

    scenario(tmp_path, body)


# --- the routes -------------------------------------------------------------------------------


class SpySwitch:
    def __init__(self):
        self.calls = []

    async def control_info(self):
        return {"active": False, "source": "default", "editable": True, "revision": None}

    async def set_control_active(self, base_revision, active):
        self.calls.append((base_revision, active))
        return ChangeResult(True, None, revision=(base_revision or 0) + 1)


def test_the_routes_exist_without_a_service_and_are_in_the_policy():
    assert POLICY[("GET", PATH)] == "viewer"
    assert POLICY[("PUT", PATH)] == "operator"
    app = create_app(FakeProvider(), translator(), auth=FakeGate())

    read = asyncio.run(call(app))
    written = asyncio.run(switch(app, 1, True))

    assert code_of(read) == (503, "config_unavailable")
    assert code_of(written) == (503, "config_unavailable")


@pytest.mark.parametrize("gate", [None, FakeGate(enforcing=False), FakeGate()])
@pytest.mark.parametrize("on", [True, False])
def test_switching_always_needs_a_login(gate, on):
    spy = SpySwitch()
    app = create_app(FakeProvider(), translator(), auth=gate, control=spy)

    reply = asyncio.run(switch(app, 1, on, token=None))

    assert code_of(reply) == (401, "unauthorized")
    assert spy.calls == []


@pytest.mark.parametrize(
    "sent", [{"content": b"nonsense"}, {"body": {}}, {"body": {"active": "yes"}}]
)
def test_the_login_comes_before_the_look_at_the_body(sent):
    spy = SpySwitch()
    app = create_app(FakeProvider(), translator(), auth=FakeGate(enforcing=False), control=spy)

    reply = asyncio.run(call(app, "PUT", None, **sent))

    assert code_of(reply) == (401, "unauthorized")


def test_the_switch_without_any_user_needs_a_login(tmp_path):
    async def body(versions):
        service, _hooks, control = await one_device(versions)
        app = create_app(
            FakeProvider(), translator(), auth=FakeGate(enforcing=False), control=switch_of(service)
        )

        # without a user the gate looks at no token: even a good one logs nobody in
        for token in (None, OPERATOR):
            assert code_of(await switch(app, 1, True, token)) == (401, "unauthorized")
        reading = await call(app, token=None)

        assert versions.active_revision == 1 and control.active is False
        assert reading.status_code == 200  # reading stays open, as everything else then is

    scenario(tmp_path, body)


def test_a_viewer_reads_but_cannot_switch(tmp_path):
    async def body(versions):
        service, _hooks, control = await one_device(versions)
        app = operator_app(service)

        read = await call(app, token=VIEWER)
        written = await switch(app, 1, True, VIEWER)

        assert read.status_code == 200 and read.json()["active"] is False
        assert code_of(written) == (403, "role_forbidden")
        assert code_of(await call(app, token=None)) == (401, "unauthorized")
        assert versions.active_revision == 1 and control.active is False

    scenario(tmp_path, body)


@pytest.mark.parametrize(("role", "status"), [(Role.VIEWER, 403), (Role.OPERATOR, 200)])
def test_the_switch_handler_itself_asks_for_the_operator(role, status):
    spy = SpySwitch()

    def error(code, status_code, **params):
        return JSONResponse(error_body(code, translator(), **params), status_code=status_code)

    app = Starlette(routes=build_control_routes(None, spy, error))

    reply = asyncio.run(switch(as_principal(app, Principal(1, "x", role)), 1, True))

    assert reply.status_code == status
    assert spy.calls == ([(1, True)] if status == 200 else [])


@pytest.mark.parametrize(
    ("sent", "name"),
    [
        ({"content": b"{"}, "body"),
        ({"body": []}, "body"),
        ({"body": {"active": True}}, "body"),  # the base must be named, if only as null
        ({"body": {"base_revision": 1}}, "body"),
        ({"body": {"base_revision": 1, "active": True, "keep_days": 40}}, "body"),
        ({"body": {"base_revision": 1, "active": 1}}, "active"),
        ({"body": {"base_revision": 1, "active": "false"}}, "active"),
        ({"body": {"base_revision": 1, "active": None}}, "active"),
        ({"body": {"base_revision": "1", "active": True}}, "base_revision"),
        ({"body": {"base_revision": True, "active": True}}, "base_revision"),
        ({"body": {"base_revision": -1, "active": True}}, "base_revision"),
    ],
)
def test_a_wrong_body_switches_nothing(sent, name):
    spy = SpySwitch()
    app = create_app(FakeProvider(), translator(), auth=FakeGate(), control=spy)

    reply = asyncio.run(call(app, "PUT", **sent))

    assert code_of(reply) == (422, "invalid_parameter")
    assert reply.json()["error"]["params"] == {"name": name}
    assert spy.calls == []


# --- the effect on commands -------------------------------------------------------------------


def switched_version():
    """Control on, and both outputs of the device released, as a version that is valid: the
    id of an instance has no hyphen there (see `as_the_host_names_it`)."""
    releases = {**released_limit("SN1"), ("inst-SN1", "SN1", "pulse"): "other"}
    content = version(True, releases)
    for entry in content["integrations"]:
        entry.update(integration("inst_sn1"))
    content["resources"] = [resource()]
    return content


def as_the_host_names_it(content):
    entries = [{**e, "id": "inst-SN1"} for e in content.get("integrations", [])]
    return {**content, "integrations": entries}


def test_after_switching_off_no_command_reaches_sent(tmp_path):
    async def body(versions):
        async with control_env(tmp_path / "env", ("SN1", "hang"), button=True) as env:
            versions.add_activation_listener(
                lambda content: env.control.apply_version(as_the_host_names_it(content))
            )
            await activate_version(versions, switched_version())
            service = service_of(versions, FakeHooks(), control=env.control)
            limit, pulse = env.entity_ids["SN1"], env.button_ids["SN1"]

            async def send(entity_id, value):
                return await env.manager.submit(
                    entity_id=entity_id, setpoint=Decimal(value), origin=Origin.USER
                )

            running = await send(limit, 1000)
            await until(lambda: len(SimDevice.calls) == 1)  # the plugin holds the device
            waiting = await send(pulse, 1)
            assert waiting.state is S.QUEUED, waiting

            reply = await switch(operator_app(service), 1, False)
            assert reply.status_code == 200, reply.text

            late = [await send(limit, 2000), await send(pulse, 1)]
            await env.clock.advance(env.settings.execute_timeout_seconds + 1)
            ended = await env.manager.wait(waiting.id, 5)
            await env.manager.wait(running.id, 5)
            rows = {row.id: row for row in await all_rows(env.db)}
            events = await env.db.call(lambda conn: command_events(conn, waiting.id))

            assert [(s.state, s.reason) for s in late] == [(S.REJECTED, "control_off")] * 2
            assert (ended.state, ended.reason) == (S.FAILED, "control_off")
            assert rows[waiting.id].sent_at is None
            assert S.SENT.value not in [state for _at, state, _reason in events]
            assert all(rows[sub.id].sent_at is None for sub in late)
            assert SimDevice.calls == [("SN1", "charge_limit", Decimal(1000))]

    scenario(tmp_path / "versions", body)


def test_the_running_app_switches_without_a_restart(tmp_path):
    forget_writer_modules()
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    plugins = plugins_with_writer(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        f"web: {{port: {port}}}\n"
        "resources:\n"
        "  - {id: bus1, kind: tcp, host: 127.0.0.1, port: 59999, adapter: modbus_tcp}\n"
        "integrations:\n"
        "  - {id: dev, plugin: writer_device, settings: {serial: sn1},"
        " connection: {resource: bus1, address: 1}, profile: ex_1000, variant: modbus,"
        f" devices: {ALLOWED}}}\n",
        encoding="utf-8",
    )
    seed_operator(platform)
    out = {}

    async def during(app):
        entity = await charge_limit(app)
        await wait_until(lambda: app.web is not None and app.web.started)
        client = Client(port)
        try:
            token = await client.login()

            async def command(value):
                return await client.call(
                    "POST",
                    "/commands?wait=5",
                    token,
                    json={"entity_id": entity, "setpoint": value},
                )

            async def put(base, on):
                sent = {"base_revision": base, "active": on}
                return await client.call("PUT", "/control", token, json=sent)

            out["start"] = await client.call("GET", "/control", token)
            out["before"] = await command("1000")
            out["on"] = await put(out["start"].json()["revision"], True)
            out["allowed"] = await command("2000")
            out["off"] = await put(out["on"].json()["revision"], False)
            out["after"] = await command("3000")
            out["end"] = await client.call("GET", "/control", token)
        finally:
            await client.close()
        out["writes"] = list(writes_of(app))

    try:
        _app, code, _events, _logs = run_app(platform, during, start_web=True)
    finally:
        forget_writer_modules()

    assert code == 0
    assert out["start"].status_code == 200, out["start"].text
    assert out["start"].json() == {
        "active": False,
        "source": "default",
        "editable": True,
        "revision": None,
        "unsaved_off": False,
    }
    assert out["before"].json()["error"]["code"] == "control_off"
    assert out["on"].status_code == 200, out["on"].text
    assert out["on"].json()["restart_required"] is False
    assert out["allowed"].json()["state"] == "confirmed", out["allowed"].text
    assert out["off"].json()["restart_required"] is False
    assert out["after"].json()["error"]["code"] == "control_off"
    assert (out["end"].json()["active"], out["end"].json()["source"]) == (False, "version")
    assert out["writes"] == [("charge_limit", Decimal(2000))]


def test_a_service_without_the_state_is_503_with_a_text_about_control():
    class Without(SpySwitch):
        async def set_control_active(self, base_revision, active):
            return ChangeResult(False, "control_not_available")

    app = create_app(FakeProvider(), translator(), auth=FakeGate(), control=Without())

    reply = asyncio.run(switch(app, 1, True))

    assert code_of(reply) == (503, "control_not_available")
    assert "Device" not in reply.json()["error"]["message"]
    assert "{" not in reply.json()["error"]["message"]
