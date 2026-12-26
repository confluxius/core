"""Saving and activating a changed configuration, and the releases built on it, without the
service that changes devices."""

import asyncio

from test_integration_service import content_of, scenario
from test_outputs_api import translator

from confluxius.core.outputs import ControlState
from confluxius.output_releases import OutputReleases
from confluxius.version_changes import VersionChanges


def changes_of(versions, applied):
    return VersionChanges(
        versions,
        mark_applied=applied.append,
        settings=lambda: {"language": "en"},
        translator=translator(),
    )


def test_a_change_becomes_the_running_version(tmp_path):
    async def body(versions):
        applied = []
        changes = changes_of(versions, applied)
        before = changes.active_revision

        result = await changes.apply({"control": {"active": False}}, before)

        assert result.ok and result.revision == changes.active_revision != before
        assert applied == [result.revision] == [versions.loaded_revision]
        assert await changes.content(result.revision) == {"control": {"active": False}}

    scenario(tmp_path, body)


def test_a_change_waiting_for_a_restart_keeps_waiting(tmp_path):
    async def body(versions):
        applied = []
        changes = changes_of(versions, applied)
        first = await changes.activate({"control": {"active": False}}, changes.active_revision)
        loaded = versions.loaded_revision
        assert loaded != first  # activated, but the platform does not run with it

        result = await changes.apply({"control": {"active": True}}, first)

        assert result.ok and result.restart_required
        assert applied == [] and versions.loaded_revision == loaded

    scenario(tmp_path, body)


def test_a_stale_base_is_refused_and_changes_nothing(tmp_path):
    async def body(versions):
        applied = []
        changes = changes_of(versions, applied)
        base = changes.active_revision
        first = await changes.apply({"control": {"active": False}}, base)

        result = await changes.apply({"control": {"active": True}}, base)

        assert (result.ok, result.code, result.active) == (False, "stale_revision", first.revision)
        assert changes.active_revision == first.revision and applied == [first.revision]

    scenario(tmp_path, body)


def test_no_version_and_an_unknown_one_have_no_content(tmp_path):
    async def body(versions):
        changes = changes_of(versions, [])
        assert await changes.content(None) == {}
        assert await changes.content(999) == {}

    scenario(tmp_path, body)


def test_what_ran_when_the_change_began_decides_not_what_runs_later(tmp_path):
    async def body(versions):
        applied = []
        changes = changes_of(versions, applied)
        before = changes.active_revision
        clean = changes.runs(before)
        added = await changes.activate({"control": {"active": False}}, before)
        versions.loaded_revision = 999  # something else was taken over in between

        changes.take_over(added, clean)
        assert clean and versions.loaded_revision == added and applied == [added]
        changes.take_over(1000, False)
        assert versions.loaded_revision == added and applied == [added]

    scenario(tmp_path, body)


def test_a_failed_activation_leaves_no_draft(tmp_path, monkeypatch):
    async def body(versions):
        activate = versions.activate

        async def stale(revision, _expected):
            return await activate(revision, 999)

        monkeypatch.setattr(versions, "activate", stale)
        changes = changes_of(versions, [])

        done = await changes.save_and_activate({"control": {"active": False}}, None)

        assert (done.ok, done.code) == (False, "stale_revision")
        assert await versions.list() == []

    scenario(tmp_path, body)


class NoOutputs:
    def present_outputs(self, integration_id, device_key):
        return None


def test_the_master_switch_works_without_the_device_service(tmp_path):
    async def body(versions):
        control = ControlState()
        versions.add_activation_listener(control.apply_version)
        changes = changes_of(versions, [])
        releases = OutputReleases(control, changes, NoOutputs(), asyncio.Lock())

        on = await releases.set_control_active(changes.active_revision, True)
        assert on.ok and control.active
        off = await releases.set_control_active(None, False)  # an off ignores the base

        assert off.ok and not control.active
        stored = await content_of(versions, versions.active_revision)
        assert stored["control"] == {"active": False}

    scenario(tmp_path, body)


def test_without_a_control_state_the_switch_is_not_available(tmp_path):
    async def body(versions):
        releases = OutputReleases(None, changes_of(versions, []), NoOutputs(), asyncio.Lock())

        result = await releases.set_control_active(versions.active_revision, True)

        assert (result.ok, result.code) == (False, "control_not_available")
        assert releases.stamp == 0

    scenario(tmp_path, body)
