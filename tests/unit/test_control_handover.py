"""The releases follow the active configuration: every activation hands its content over in
one place, undoing a change revives no release, and all callers share one service."""

import asyncio
import copy
import logging
import threading
from datetime import UTC, datetime

import pytest
from test_app_versions import opened, platform_with
from test_config_versions import active
from test_config_versions import scenario as versions_scenario
from test_integration_exports import DEVICE, ExportHooks, two_targets
from test_integration_service import (
    METER_SCHEMA,
    FakeHooks,
    content_of,
    integration,
    resource,
    scenario,
    service_of,
)

from confluxius.app import App
from confluxius.config import versions as versions_module
from confluxius.config.secret_store import SecretStore
from confluxius.config.versions import ConfigVersions
from confluxius.config_service import MasterDataService
from confluxius.core.clock import FakeClock
from confluxius.core.outputs import ControlState
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import IntegrationService
from confluxius.storage import config_versions as store
from confluxius.storage.config_backup import newest_backup
from confluxius.storage.config_versions import CONFIG_DB, CONFIG_MIGRATIONS
from confluxius.storage.database import Database

OUTPUT = ("netz", "sn1", "relay")


def with_release(identifier, *, allowed):
    outputs = {"relay": {"allowed": allowed, "attached": "other", "layout": 2}}
    return {"id": identifier, "plugin": "y", "devices": {"sn1": {"outputs": outputs}}}


def release_text(identifier, *, allowed):
    flag = "true" if allowed else "false"
    return (
        f"{{id: {identifier}, plugin: x, devices:"
        f" {{sn1: {{outputs: {{relay: {{allowed: {flag}, attached: other}}}}}}}}}}"
    )


def translator_of_core():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return translator


def master_of(versions):
    return MasterDataService(
        versions,
        settings=lambda: {"language": "en"},
        yaml_sections=frozenset,
        translator=translator_of_core(),
        apply=lambda values: None,
    )


# --- one place ---------------------------------------------------------------------------


def test_every_way_to_activate_hands_the_content_over(tmp_path):
    async def body(versions):
        handed = []
        versions.add_activation_listener(handed.append)
        hooks = ExportHooks()

        async def handed_over(activations=1):
            assert len(handed) == activations
            assert handed[-1] == await content_of(versions, versions.active_revision)
            handed.clear()

        # add, and the helper's `activate` for the two targets
        service = await two_targets(versions, hooks)
        await handed_over(3)

        content = await content_of(versions, versions.active_revision)
        await active(versions, {**content, "name": "activate"}, versions.active_revision)
        await handed_over()

        assert (await versions.revert(1, versions.active_revision)).ok
        await handed_over()
        assert (await versions.revert(4, versions.active_revision)).ok
        await handed_over()

        master = master_of(versions)
        assert (await master.write(versions.active_revision, {"name": "Home"})).ok
        await handed_over()

        refused = await service.add(
            versions.active_revision,
            {**integration("more", "r9"), "enabled": "yes"},
            resource("r9", "/dev/ttyUSB9"),
        )
        assert (refused.ok, refused.code) == (False, "invalid"), refused
        assert handed == []  # nothing was activated

        good = {**integration("more", "r9"), "settings": {"serial": "C3"}}
        assert (
            await service.add(versions.active_revision, good, resource("r9", "/dev/ttyUSB9"))
        ).ok
        await handed_over()

        hooks.fail = "start_failed"
        other = {**integration("fails", "r8"), "settings": {"serial": "D4"}}
        undone = await service.add(versions.active_revision, other, resource("r8", "/dev/ttyUSB8"))
        assert (undone.ok, undone.rolled_back) == (False, True), undone
        await handed_over(2)

        hooks.fail = None
        assert (await service.update(versions.active_revision, "more", {"title": "More"})).ok
        await handed_over()

        hooks.fail, hooks.fail_times = "start_failed", 1  # the restart of the undo works
        undone = await service.update(versions.active_revision, "more", {"title": "Other"})
        assert (undone.ok, undone.rolled_back) == (False, True), undone
        await handed_over(2)
        hooks.fail = None

        hooks.stop_fail = True
        undone = await service.remove(versions.active_revision, "more")
        assert (undone.ok, undone.code, undone.rolled_back) == (False, "stop_failed", True)
        await handed_over(2)
        hooks.stop_fail = False

        assert (await service.remove(versions.active_revision, "more")).ok
        await handed_over()

        result = await service.set_exports(
            versions.active_revision, {"ziel1": {"devices": {DEVICE: ["power"]}}}
        )
        assert result.ok, result
        await handed_over()

    scenario(tmp_path, body)


def test_the_listener_runs_before_the_backup_is_written(tmp_path):
    seen = []

    async def body(versions):
        data_dir = tmp_path / "data"

        def listener(content):
            backup = newest_backup(data_dir)
            seen.append(
                (content, versions.active_revision, None if backup is None else backup.revision)
            )

        versions.add_activation_listener(listener)
        await active(versions, {"name": "one"})
        await active(versions, {"name": "two"}, 1)
        saved = await versions.save_draft({"name": "three"}, 2, origin="test")
        assert (await versions.activate(saved.revision, 1)).code == "stale_revision"

    versions_scenario(tmp_path, body)
    # called before the store was read again and before the backup of that version existed;
    # a refused activation hands nothing over
    assert seen == [({"name": "one"}, None, None), ({"name": "two"}, 1, 1)]


# --- the running app ---------------------------------------------------------------------


def test_a_failing_listener_closes_control_and_the_activation_stands(tmp_path, caplog):
    platform = platform_with(
        tmp_path,
        yaml="control: {active: true}\nintegrations:\n  - "
        + release_text("netz", allowed=True)
        + "\n",
    )
    app = App(platform, start_web=False)

    async def body(app):
        assert app.control.active and app.control.summary()["allowed_outputs"] == 1

        def broken(content):
            raise RuntimeError("the secret text of the failure")

        app.control.apply_version = broken
        caplog.set_level(logging.INFO)
        await active(app.config_versions, {"name": "x"})
        assert app.config_versions.active_revision == 1
        assert app.control.summary() == {
            "active": False,
            "allowed_outputs": 0,
            "locked_outputs": 0,
        }

    opened(app, body)
    assert "RuntimeError" in caplog.text
    assert "secret text" not in caplog.text


def test_a_yaml_file_edited_after_start_changes_nothing_live(tmp_path):
    def text(*, switch, allowed):
        return (
            f"control: {{active: {switch}}}\nintegrations:\n  - "
            + release_text("netz", allowed=allowed)
            + "\n"
        )

    platform = platform_with(tmp_path, yaml=text(switch="false", allowed=False))
    app = App(platform, start_web=False)

    async def body(app):
        config_file = platform.config_dir / "confluxius.yaml"
        config_file.write_text(text(switch="true", allowed=True), encoding="utf-8")
        await active(app.config_versions, {"integrations": [with_release("ui", allowed=True)]})
        # the version applies ...
        assert app.control.setting(("ui", "sn1", "relay")).allowed
        # ... what the file holds stays as it was read at start
        assert app.control.active is False
        assert app.control.setting(OUTPUT).allowed is False

    opened(app, body)


def test_the_editor_and_the_web_share_one_service(tmp_path):
    app = App(platform_with(tmp_path), start_web=False)

    async def body(app):
        service = app._integration_service()  # without a web server
        assert service is not None
        assert app._integration_service() is service  # what the web gets
        assert app._editor_service()._saved.__self__ is service
        first = app.config_versions
        await app._close_config_versions()
        assert app._integration_service() is None
        await app._open_config_versions()
        again = app._integration_service()
        assert app.config_versions is not first
        assert again is not service and again is app._integration_service()

    opened(app, body)


# --- going back ---------------------------------------------------------------------------


@pytest.mark.parametrize("way", ["undo_change", "roll_back"])
def test_undoing_a_change_does_not_revive_a_release_the_failed_version_revoked(tmp_path, way):
    # no public way builds such a pair: a change of outputs alone restarts nothing
    previous = {
        "control": {"active": True},
        "integrations": [with_release("netz", allowed=True)],
    }
    failed = copy.deepcopy(previous)
    failed["control"]["active"] = False
    failed["integrations"] = [with_release("netz", allowed=False)]

    async def body(versions):
        state = ControlState()
        versions.add_activation_listener(state.apply_version)
        service = service_of(versions, FakeHooks())
        await active(versions, previous)
        assert state.active and state.setting(OUTPUT).allowed
        await active(versions, failed, 1)

        before = copy.deepcopy(previous)
        if way == "undo_change":
            result = await service._undo_change(1, 2, before, True, None, "netz", "stop_failed")
        else:
            result = await service._roll_back(1, 2, before, True, None, "netz", "start_failed")
        assert (result.rolled_back, result.revision) == (True, 3), result

        content = await content_of(versions, 3)
        assert content["control"] == {"active": False}
        assert content["integrations"] == [with_release("netz", allowed=False)]
        assert state.active is False and state.setting(OUTPUT).allowed is False

    scenario(tmp_path, body)


# --- an activation that is cancelled or fails after the commit ------------------------------


def released(*, allowed):
    return {"control": {"active": True}, "integrations": [with_release("netz", allowed=allowed)]}


async def live_state(versions):
    """Version 1 allows the output; the state, and what is handed over from here on."""
    state, handed = ControlState(), []
    versions.add_activation_listener(state.apply_version)
    await active(versions, released(allowed=True))
    versions.add_activation_listener(handed.append)
    return state, handed


class HeldCommit:
    """Holds the database thread inside the transaction that activates."""

    def __init__(self, monkeypatch, *, then=None):
        self.entered, self.release = threading.Event(), threading.Event()
        real = then or store.make_active

        def held(*args):
            self.entered.set()
            self.release.wait(10)
            real(*args)

        monkeypatch.setattr(store, "make_active", held)


@pytest.mark.parametrize("phase", ["queued", "running", "answered"])
def test_a_cancelled_activation_that_commits_is_handed_over(tmp_path, monkeypatch, phase):
    async def body(versions):
        state, handed = await live_state(versions)
        saved = await versions.save_draft(released(allowed=False), 1, origin="test")
        submitted = asyncio.Event()
        release, answered = threading.Event(), threading.Event()
        real = versions_module.transaction

        def watched(work):
            run = real(work)
            if phase == "queued":  # the thread is busy: the commit waits in its queue
                versions._db.submit(lambda conn: release.wait(10))
            submitted.set()

            def held(conn):
                if phase == "running":
                    release.wait(10)
                return run(conn)

            return held

        monkeypatch.setattr(versions_module, "transaction", watched)
        task = asyncio.ensure_future(versions.activate(saved.revision, 1))
        await submitted.wait()
        if phase == "answered":  # committed, but the loop has not heard of it yet
            # queued behind the commit, so it runs once the commit has been answered;
            # waiting for it blocks the loop on purpose
            versions._db.submit(lambda conn: answered.set())
            assert answered.wait(10)
        task.cancel()
        asyncio.get_running_loop().call_later(0.05, release.set)
        with pytest.raises(asyncio.CancelledError):
            await task
        # at once: the clean-up of the caller must see what the commit left
        assert versions.active_revision == 2 and versions.activated_at is not None
        assert handed == [released(allowed=False)]
        assert state.setting(OUTPUT).allowed is False
        assert await versions._db.call(store.active_revision) == 2

    versions_scenario(tmp_path, body)


def test_a_cancelled_activation_that_is_stale_changes_nothing(tmp_path, monkeypatch, caplog):
    def stale(*args):
        raise versions_module._Stale(1)

    async def body(versions):
        state, handed = await live_state(versions)
        saved = await versions.save_draft(released(allowed=False), 1, origin="test")
        held = HeldCommit(monkeypatch, then=stale)
        task = asyncio.ensure_future(versions.activate(saved.revision, 1))
        assert await asyncio.to_thread(held.entered.wait, 10)
        task.cancel()
        asyncio.get_running_loop().call_later(0.05, held.release.set)
        with pytest.raises(asyncio.CancelledError):
            await task
        assert versions.active_revision == 1 and handed == []
        assert state.setting(OUTPUT).allowed

    versions_scenario(tmp_path, body)
    assert "never retrieved" not in caplog.text


def test_after_a_failed_refresh_no_write_revives_a_release(tmp_path):
    async def body(versions):
        state, handed = await live_state(versions)
        saved = await versions.save_draft(released(allowed=False), 1, origin="test")

        async def broken():
            raise RuntimeError("the store cannot be read")

        versions._refresh = broken
        with pytest.raises(RuntimeError):
            await versions.activate(saved.revision, 1)
        del versions._refresh
        assert versions.active_revision == 2 and len(handed) == 1

        written = await master_of(versions).write(2, {"name": "Home"})
        assert written.ok, written
        content = await content_of(versions, written.revision)
        assert content["integrations"] == [with_release("netz", allowed=False)]
        assert state.setting(OUTPUT).allowed is False

    versions_scenario(tmp_path, body)


def test_a_master_data_write_takes_the_content_of_its_base(tmp_path):
    async def body(versions):
        state, _ = await live_state(versions)
        await active(versions, released(allowed=False), 1)
        versions.active_revision = 1  # whatever left the memory behind the store
        written = await master_of(versions).write(2, {"name": "Home"})
        assert written.ok, written
        content = await content_of(versions, written.revision)
        assert content == {**released(allowed=False), "name": "Home"}
        assert state.setting(OUTPUT).allowed is False

    versions_scenario(tmp_path, body)


@pytest.mark.parametrize("base", [None, 1, 99, 2**64])
def test_a_master_data_write_with_another_base_is_stale(tmp_path, base):
    async def body(versions):
        await active(versions, {"name": "one"})
        await active(versions, {"name": "two"}, 1)
        result = await master_of(versions).write(base, {"name": "Home"})
        assert (result.ok, result.code, result.active) == (False, "stale_revision", 2)

    versions_scenario(tmp_path, body)


def test_a_cancelled_update_keeps_the_secret_the_committed_version_names(tmp_path, monkeypatch):
    secrets_file = tmp_path / "secrets.yaml"

    async def body(versions):
        service = IntegrationService(
            versions,
            hooks=FakeHooks(),
            settings=lambda: {"language": "en"},
            translator=translator_of_core(),
            secrets=SecretStore(secrets_file, lambda path: None),
            secret_settings=lambda plugin: ("token",),
            settings_schema=lambda plugin: METER_SCHEMA,
        )
        entry = {**integration(), "settings": {"serial": "A1"}}
        assert (await service.add(None, entry, resource())).ok
        held = HeldCommit(monkeypatch)
        changes = {"settings": {"token": "a-new-token"}}
        task = asyncio.ensure_future(service.update(1, "netz", changes))
        assert await asyncio.to_thread(held.entered.wait, 10)
        task.cancel()
        asyncio.get_running_loop().call_later(0.05, held.release.set)
        with pytest.raises(asyncio.CancelledError):
            await task
        revision = await versions._db.call(store.active_revision)
        assert revision == 2
        content = await content_of(versions, revision)
        name = content["integrations"][0]["settings"]["token"]["$secret"]
        assert f"{name}:" in secrets_file.read_text(encoding="utf-8")

    scenario(tmp_path, body)


def test_a_hanging_database_thread_does_not_hold_up_the_end(tmp_path, monkeypatch):
    """The stop cancels the caller, gives up on the thread after its deadline, and the loop
    ends: waiting for the commit must not outlive that."""
    config_file = tmp_path / "confluxius.yaml"
    config_file.write_text("web: {}\n", encoding="utf-8")
    held = HeldCommit(monkeypatch)
    now = datetime(2026, 11, 28, tzinfo=UTC)
    seen = {}

    async def stop_while_the_commit_hangs():
        db = Database(tmp_path / CONFIG_DB, migrations=CONFIG_MIGRATIONS)
        await db.open(now)
        versions = ConfigVersions(
            db, FakeClock(now), config_file=config_file, data_dir=tmp_path, loaded_revision=None
        )
        await versions.start()
        saved = await versions.save_draft({"name": "one"}, None, origin="test")
        task = asyncio.ensure_future(versions.activate(saved.revision, None))
        assert await asyncio.to_thread(held.entered.wait, 10)
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=0.1)  # as a group stop: bounded
        seen["caller_waits_for_the_commit"] = not done
        seen["closed"] = await db.close(0.2)

    runner = threading.Thread(
        target=lambda: asyncio.run(stop_while_the_commit_hangs()), daemon=True
    )
    runner.start()
    runner.join(8)  # well before the held thread gives up on its own
    ended = not runner.is_alive()
    held.release.set()
    runner.join(10)
    assert ended
    assert seen == {"caller_waits_for_the_commit": True, "closed": False}
