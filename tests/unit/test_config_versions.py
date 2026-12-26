import asyncio
import json
import logging
from datetime import UTC, datetime

import pytest

from confluxius.config.versions import ConfigVersions
from confluxius.core.clock import FakeClock
from confluxius.core.draftload import DraftLoad
from confluxius.core.loadcheck import LoadFinding
from confluxius.storage.config_backup import BACKUP_DIR, Backup, newest_backup
from confluxius.storage.config_versions import CONFIG_DB, CONFIG_MIGRATIONS
from confluxius.storage.database import Database

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
YAML = "integrations:\n  - {id: a, plugin: x}\n"


def integration(identifier, **extra):
    return {"integrations": [{"id": identifier, "plugin": "y", **extra}]}


class FixedEstimator:
    def __init__(self, load=None):
        self.load = load or DraftLoad((), ())

    def estimate(self, config):
        return self.load


class LoadByName:
    """The load of a configuration follows from its `name`; without one there is none."""

    def __init__(self, **loads):
        self.loads = loads

    def estimate(self, config):
        return self.loads.get(config.get("name"), DraftLoad((), ()))


def booked(value, *unknown, code="bus_overbooked", group=None):
    return DraftLoad((LoadFinding(code, "bus1", group, value),), unknown)


def scenario(tmp_path, body, *, loaded_revision=None, estimator=None, yaml=YAML, restore=None):
    """Open a config store, hand a ConfigVersions to body, close the store."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    config_file = tmp_path / "confluxius.yaml"
    if not config_file.exists():
        config_file.write_text(yaml, encoding="utf-8")
    data_dir = tmp_path / "data"

    async def run():
        db = Database(data_dir / CONFIG_DB, migrations=CONFIG_MIGRATIONS)
        await db.open(NOW)
        try:
            versions = ConfigVersions(
                db,
                FakeClock(NOW),
                config_file=config_file,
                data_dir=data_dir,
                loaded_revision=loaded_revision,
                estimator=estimator,
            )
            await versions.start(restore=restore)
            return await body(versions)
        finally:
            await db.close()

    return asyncio.run(run())


async def active(versions, content, base=None):
    """Save and activate; returns the new revision."""
    saved = await versions.save_draft(content, base, origin="test")
    assert saved.ok, saved
    done = await versions.activate(saved.revision, base)
    assert done.ok, done
    return saved.revision


def test_first_draft_has_no_base(tmp_path):
    async def body(versions):
        result = await versions.save_draft(integration("b"), None, origin="test")
        assert (result.ok, result.code, result.revision) == (True, None, 1)
        assert versions.active_revision is None
        assert versions.drafts == 1

    scenario(tmp_path, body)


def test_stale_base_is_rejected_on_save(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        before = await versions.list()
        result = await versions.save_draft(integration("c"), None, origin="test")
        assert (result.ok, result.code, result.active_revision) == (False, "stale_revision", 1)
        assert await versions.list() == before

    scenario(tmp_path, body)


def test_stale_expected_active_is_rejected_on_activate(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        saved = await versions.save_draft(integration("c"), 1, origin="test")
        result = await versions.activate(saved.revision, None)
        assert (result.ok, result.code, result.active_revision) == (False, "stale_revision", 1)

    scenario(tmp_path, body)


def test_draft_on_an_outdated_base_is_rejected(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        two = await versions.save_draft(integration("c"), 1, origin="test")
        three = await versions.save_draft(integration("d"), 1, origin="test")
        assert (await versions.activate(two.revision, 1)).ok
        result = await versions.activate(three.revision, 2)
        assert result.code == "stale_revision"
        assert versions.active_revision == 2

    scenario(tmp_path, body)


def test_two_activations_on_the_same_base_one_wins(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        two = await versions.save_draft(integration("c"), 1, origin="test")
        three = await versions.save_draft(integration("d"), 1, origin="test")
        results = await asyncio.gather(
            versions.activate(two.revision, 1), versions.activate(three.revision, 1)
        )
        assert sorted((r.ok, r.code) for r in results) == [(False, "stale_revision"), (True, None)]
        states = [v.state for v in await versions.list()]
        assert states.count("active") == 1

    scenario(tmp_path, body)


def test_invalid_draft_is_stored_but_not_activated(tmp_path):
    async def body(versions):
        saved = await versions.save_draft(integration("b", enabled="ja"), None, origin="test")
        assert saved.ok
        assert saved.issues
        assert {(i.file, i.path) for i in saved.issues} == {
            ("version 1", ("integrations", 0, "enabled"))
        }
        info, _ = await versions.get(saved.revision)
        assert info.has_findings
        result = await versions.activate(saved.revision, None)
        assert (result.ok, result.code) == (False, "invalid")
        assert versions.active_revision is None

    scenario(tmp_path, body)


def test_issues_name_the_revision_of_the_draft(tmp_path):
    async def body(versions):
        await versions.save_draft(integration("b"), None, origin="test")
        saved = await versions.save_draft(integration("c", enabled="ja"), None, origin="test")
        assert saved.revision == 2
        assert {i.file for i in saved.issues} == {"version 2"}
        info, _ = await versions.get(2)
        stored = await versions.findings(2)
        assert stored["issues"][0]["file"] == "version 2"
        assert info.has_findings

    scenario(tmp_path, body)


def test_overbooked_draft_stays_draft(tmp_path):
    estimator = LoadByName(voll=booked(1.2))

    async def body(versions):
        full = {"name": "voll", **integration("b")}
        saved = await versions.save_draft(full, None, origin="test")
        result = await versions.activate(saved.revision, None)
        assert (result.ok, result.code) == (False, "load_not_feasible")
        assert result.load == (LoadFinding("bus_overbooked", "bus1", None, 1.2),)
        info, _ = await versions.get(saved.revision)
        assert (info.state, info.has_findings) == ("draft", True)

        second = await versions.save_draft(integration("b", enabled=True), None, origin="test")
        assert (await versions.activate(second.revision, None)).ok

    scenario(tmp_path, body, estimator=estimator)


def test_interval_shorter_than_run_blocks_too(tmp_path):
    estimator = LoadByName(voll=booked(12.0, code="interval_shorter_than_run", group="a/main"))

    async def body(versions):
        full = {"name": "voll", **integration("b")}
        saved = await versions.save_draft(full, None, origin="test")
        assert (await versions.activate(saved.revision, None)).code == "load_not_feasible"

    scenario(tmp_path, body, estimator=estimator)


@pytest.mark.parametrize(
    ("before", "after", "accepted"),
    [
        (booked(0.9), booked(0.9), True),  # the change has nothing to do with the bus
        (booked(1.5), booked(0.9), True),  # still too much, but less
        (booked(0.9), booked(1.0), False),
        (booked(0.9), booked(0.9, "neu"), False),  # a new device comes on top, unmeasured
        (booked(0.9, "neu"), booked(0.9, "neu"), True),  # it was there before
    ],
)
def test_an_overbooked_bus_refuses_only_what_adds_to_it(tmp_path, before, after, accepted):
    entry = {"id": "neu", "plugin": "y", "connection": {"resource": "bus1"}}
    bus = {"id": "bus1", "kind": "tcp", "host": "192.0.2.1", "port": 502, "adapter": "modbus_tcp"}
    estimator = LoadByName(vorher=DraftLoad((), ()), nachher=after)

    async def body(versions):
        content = {"resources": [bus], "integrations": [entry]}
        first = await active(versions, {"name": "vorher", **content})
        estimator.loads["vorher"] = before  # the bus became slow while the platform runs
        saved = await versions.save_draft({"name": "nachher", **content}, first, origin="test")
        result = await versions.activate(saved.revision, first)
        assert (result.ok, result.code) == (accepted, None if accepted else "load_not_feasible")

    scenario(tmp_path, body, estimator=estimator)


def test_a_bus_overbooked_by_the_file_does_not_refuse_the_first_version(tmp_path):
    async def body(versions):
        saved = await versions.save_draft(integration("b"), None, origin="test")
        assert (await versions.activate(saved.revision, None)).ok

    scenario(tmp_path, body, estimator=FixedEstimator(booked(0.9)))


def test_unknown_load_does_not_block(tmp_path):
    async def with_estimator(versions):
        saved = await versions.save_draft(integration("b"), None, origin="test")
        result = await versions.activate(saved.revision, None)
        assert result.ok
        assert result.load_unknown == ("neu",)

    scenario(tmp_path / "one", with_estimator, estimator=FixedEstimator(DraftLoad((), ("neu",))))

    async def without_estimator(versions):
        saved = await versions.save_draft(integration("b"), None, origin="test")
        result = await versions.activate(saved.revision, None)
        assert result.ok
        assert result.load_unknown == ("*",)

    scenario(tmp_path / "two", without_estimator)


def test_activate_rechecks_against_the_current_yaml(tmp_path):
    async def body(versions):
        saved = await versions.save_draft(integration("b"), None, origin="test")
        assert saved.ok and not saved.issues
        (tmp_path / "confluxius.yaml").write_text(
            YAML + "  - {id: b, plugin: x}\n", encoding="utf-8"
        )
        result = await versions.activate(saved.revision, None)
        assert result.code == "invalid"
        assert [i.code for i in result.issues] == ["id_in_yaml_and_version"]

    scenario(tmp_path, body)


def test_revert_creates_a_new_revision(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        await active(versions, integration("c"), base=1)
        result = await versions.revert(1, 2)
        assert (result.ok, result.revision) == (True, 3)
        assert versions.active_revision == 3
        info, content = await versions.get(3)
        assert content == integration("b")
        assert (info.comment, info.origin, info.base_revision) == ("revert to 1", "revert", 2)

    scenario(tmp_path, body)


def test_revert_to_a_state_that_is_no_longer_valid(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        await active(versions, integration("c"), base=1)
        (tmp_path / "confluxius.yaml").write_text(
            YAML + "  - {id: b, plugin: x}\n", encoding="utf-8"
        )
        result = await versions.revert(1, 2)
        assert (result.ok, result.code, result.revision) == (False, "invalid", 3)
        assert versions.active_revision == 2

    scenario(tmp_path, body)


def test_revert_to_a_pruned_revision(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        result = await versions.revert(999, 1)
        assert (result.ok, result.code) == (False, "unknown_revision")

    scenario(tmp_path, body)


def test_content_that_is_not_json(tmp_path):
    async def body(versions):
        for content in (
            {"when": NOW},
            {"location": {"latitude": float("nan")}},
            {1: "x"},
            {"integrations": ({"id": "b", "plugin": "y"},)},
        ):
            result = await versions.save_draft(content, None, origin="test")
            assert (result.ok, result.code) == (False, "content_not_json"), content
        assert await versions.list() == []

    scenario(tmp_path, body)


def test_clear_text_secret_is_never_stored(tmp_path):
    content = {
        "resources": [
            {
                "id": "plug",
                "kind": "http",
                "adapter": "http",
                "host": "192.0.2.1",
                "username": "admin",
                "password": "geheim",
            }
        ]
    }

    async def body(versions):
        result = await versions.save_draft(content, None, origin="test")
        assert (result.ok, result.code) == (False, "invalid")
        assert [i.code for i in result.issues] == ["secret_in_clear"]
        assert await versions.list() == []

    scenario(tmp_path, body, yaml="integrations: []\n")
    assert b"geheim" not in (tmp_path / "data" / CONFIG_DB).read_bytes()


def test_restart_required_follows_loaded_revision(tmp_path):
    async def first(versions):
        await active(versions, integration("b"))
        assert versions.restart_required

    scenario(tmp_path, first)

    async def second(versions):
        assert versions.active_revision == 1
        assert not versions.restart_required

    scenario(tmp_path, second, loaded_revision=1)


def test_activation_reports_restart(tmp_path, caplog):
    caplog.set_level(logging.INFO)

    async def body(versions):
        saved = await versions.save_draft(integration("b"), None, origin="test")
        result = await versions.activate(saved.revision, None)
        assert result.restart_required
        assert versions.activated_at == "2026-11-21T12:00:00Z"

    scenario(tmp_path, body)
    assert "configuration version 1 active; releases apply at once" in caplog.text


def test_discard(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        saved = await versions.save_draft(integration("c"), 1, origin="test")
        assert versions.drafts == 1
        assert (await versions.discard(saved.revision)).ok
        assert versions.drafts == 0
        assert (await versions.discard(1)).code == "not_a_draft"
        assert (await versions.discard(77)).code == "unknown_revision"

    scenario(tmp_path, body)


def test_activate_unknown_and_not_a_draft(tmp_path):
    async def body(versions):
        await active(versions, integration("b"))
        assert (await versions.activate(77, 1)).code == "unknown_revision"
        assert (await versions.activate(1, 1)).code == "not_a_draft"

    scenario(tmp_path, body)


def test_activation_writes_a_backup(tmp_path):
    async def body(versions):
        saved = await versions.save_draft(integration("b"), None, origin="test")
        result = await versions.activate(saved.revision, None)
        assert result.backup_written is True
        assert saved.backup_written is None
        return saved.revision

    revision = scenario(tmp_path, body)
    backup = newest_backup(tmp_path / "data")
    assert backup.revision == revision
    assert json.loads(backup.content) == integration("b")


def test_failing_backup_keeps_the_activation(tmp_path, caplog):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / BACKUP_DIR).write_text("in the way", encoding="utf-8")

    async def body(versions):
        saved = await versions.save_draft(integration("b"), None, origin="test")
        result = await versions.activate(saved.revision, None)
        assert (result.ok, result.backup_written) == (True, False)
        assert versions.active_revision == saved.revision

    scenario(tmp_path, body)
    assert "config_backup_failed" in caplog.text


def test_start_restores_a_backup_into_an_empty_store(tmp_path, caplog):
    restore = Backup(7, "2026-11-20T10:00:00Z", json.dumps(integration("b")))

    async def body(versions):
        assert versions.active_revision == 7
        assert versions.activated_at == "2026-11-20T10:00:00Z"
        saved = await versions.save_draft(integration("c"), 7, origin="test")
        assert saved.revision == 8

    scenario(tmp_path, body, restore=restore)
    assert "config_versions_restored" in caplog.text

    async def again(versions):
        assert versions.active_revision == 7  # the store is not empty: restore is ignored
        assert [v.revision for v in await versions.list()] == [8, 7]

    scenario(tmp_path, again, restore=Backup(9, "x", "{}"))


def test_secret_references_come_back_unresolved(tmp_path):
    (tmp_path / "secrets.yaml").write_text("plug: geheim\n", encoding="utf-8")
    content = {
        "resources": [
            {
                "id": "plug",
                "kind": "http",
                "adapter": "http",
                "host": "192.0.2.1",
                "username": "admin",
                "password": {"$secret": "plug"},
            }
        ]
    }

    async def body(versions):
        saved = await versions.save_draft(content, None, origin="test")
        assert saved.ok and not saved.issues, saved
        _, stored = await versions.get(saved.revision)
        assert stored["resources"][0]["password"] == {"$secret": "plug"}

    scenario(tmp_path, body, yaml="integrations: []\n")


def test_clear_text_secret_with_another_issue_is_never_stored(tmp_path):
    content = {
        "resources": [
            {
                "id": "plug",
                "kind": "http",
                "adapter": "http",
                "host": "192.0.2.1",
                "username": "admin",
                "password": "geheim",
            }
        ]
    }

    async def body(versions):
        result = await versions.save_draft(content, None, origin="test")
        assert (result.ok, result.code) == (False, "invalid")
        assert "secret_in_clear" in [i.code for i in result.issues]
        assert await versions.list() == []

    scenario(tmp_path, body, yaml="resources: []\nintegrations: []\n")
    assert b"geheim" not in (tmp_path / "data" / CONFIG_DB).read_bytes()


def test_findings_of_a_version_are_read_from_the_written_keys():
    from confluxius.config.versions import _has_findings

    assert _has_findings('{"load_unknown": ["x"]}') is True
    assert _has_findings('{"issues": [1]}') is True
    assert _has_findings('{"pending": 1}') is False
    assert _has_findings("{}") is False
    assert _has_findings("[]") is True
    assert _has_findings('"x"') is True
    assert _has_findings("not json") is True
