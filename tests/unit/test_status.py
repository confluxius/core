import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from confluxius.app import App, Mode
from confluxius.config import ConfigIssue, ConfigVersions
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry
from confluxius.core.scheduler import JobStats
from confluxius.core.supervisor import GroupState, SupervisedGroup
from confluxius.platform import GenericPlatform
from confluxius.plugin_api.schema import Issue
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.plugins.instances import InstanceState, InstanceStatus
from confluxius.plugins.problems import PluginProblem
from confluxius.status import AppStatus
from confluxius.storage.config_versions import CONFIG_DB, CONFIG_MIGRATIONS
from confluxius.storage.database import Database
from confluxius.web.provider import ConfigVersionStatus, Problem


def make_app(tmp_path):
    platform = GenericPlatform(tmp_path / "config", tmp_path / "data")
    app = App(platform, start_web=False)
    app.mode = Mode.NORMAL
    return app


def instance(state, **kwargs):
    values = {
        "instance_id": "i1",
        "plugin_id": "p",
        "state": state,
        "attempts": 0,
        "problem": None,
        "issues": (),
        "next_retry_in": None,
    }
    values.update(kwargs)
    return InstanceStatus(**values)


def host(statuses=(), candidates=()):
    facts = SimpleNamespace(
        status=lambda: list(statuses),
        profile_check_state=lambda instance: "not_required",
        profile_file=lambda instance: ("", False),
        profile_check_record=lambda instance: None,
        profile_in_use=lambda instance: None,
        feedback_kind=lambda instance: None,
        resource=lambda instance: None,
    )
    return SimpleNamespace(facts=facts, candidates=lambda: list(candidates))


def test_status_reads_the_current_registry_of_the_app(tmp_path):
    app = make_app(tmp_path)
    status = AppStatus(app)
    assert status.devices() == []

    app.registry = Registry(app.catalog)  # what _open_storage does
    app.registry.add_device("sim", "1", name="Sim")

    assert [d.name for d in status.devices()] == ["Sim"]
    assert status.device("nope") is None
    assert status.entity("nope") is None
    assert status.entity_by_uid("nope") is None


def test_health_is_ok_and_starting_and_diagnose(tmp_path):
    app = make_app(tmp_path)
    status = AppStatus(app)
    assert status.health().status == "ok"
    app.mode = None
    assert status.health().status == "starting"
    app.mode = Mode.DIAGNOSE
    assert status.health().status == "diagnose"


def test_health_is_degraded_when_an_instance_failed(tmp_path):
    app = make_app(tmp_path)
    app.plugins = host([instance(InstanceState.RUNNING)])
    assert AppStatus(app).health().status == "ok"
    for state in (
        InstanceState.FAILED,
        InstanceState.REJECTED,
        InstanceState.CONFIG_INVALID,
        InstanceState.RETRYING,
    ):
        app.plugins = host([instance(state)])
        assert AppStatus(app).health().status == "degraded", state


def test_health_is_degraded_when_a_group_failed_and_lists_all_groups(tmp_path):
    app = make_app(tmp_path)
    state_group = SupervisedGroup("state", app.bus)
    web = SupervisedGroup("web", app.bus)
    app.core_groups["state"] = state_group
    app.groups["web"] = web
    assert AppStatus(app).health().groups == {"state": "idle", "web": "idle"}

    web.state = GroupState.FAILED
    health = AppStatus(app).health()
    assert health.status == "degraded"
    assert health.groups == {"state": "idle", "web": "failed"}


def test_config_problems_carry_file_line_and_path(tmp_path):
    app = make_app(tmp_path)
    app.issues = [ConfigIssue("confluxius.yaml", ("web", "host"), 2, "web_host_not_local")]

    assert AppStatus(app).health().config_problems == (
        Problem(
            code="web_host_not_local",
            params={},
            path=("web", "host"),
            file="confluxius.yaml",
            line=2,
            message_key="core.config.error.web_host_not_local",
        ),
    )


def test_integrations_carry_problem_and_settings_issues(tmp_path):
    app = make_app(tmp_path)
    app.plugins = host(
        [
            instance(
                InstanceState.RETRYING,
                attempts=2,
                problem=PluginProblem("p", "setup_timeout", {"seconds": 3}),
                issues=(Issue(("host",), "required"),),
                next_retry_in=1.5,
            )
        ]
    )

    (info,) = AppStatus(app).integrations()

    assert (info.id, info.plugin, info.state, info.attempts, info.next_retry_in) == (
        "i1",
        "p",
        "retrying",
        2,
        1.5,
    )
    assert info.problem == Problem(
        code="setup_timeout",
        params={"seconds": 3},
        message_key="core.plugin.error.setup_timeout",
    )
    assert info.issues == (
        Problem(
            code="required",
            params={},
            message_key="core.config.error.required",
            path=("host",),
        ),
    )
    assert AppStatus(make_app(tmp_path)).integrations() == []


def test_plugins_list_candidates_with_and_without_manifest(tmp_path):
    app = make_app(tmp_path)
    manifest = SimpleNamespace(
        id="demo", version="1.2.0", kind=SimpleNamespace(value="device"), name_key="name"
    )
    good = SimpleNamespace(
        directory=tmp_path / "demo",
        manifest=manifest,
        problems=[],
        warnings=[PluginProblem("demo", "cpu_intensive")],
        accepted=True,
    )
    broken = SimpleNamespace(
        directory=tmp_path / "broken",
        manifest=None,
        problems=[PluginProblem("broken", "manifest_invalid")],
        warnings=[],
        accepted=False,
    )
    app.plugins = host(candidates=[good, broken])

    demo, other = AppStatus(app).plugins()

    assert (demo.id, demo.version, demo.kind, demo.name_key, demo.accepted) == (
        "demo",
        "1.2.0",
        "device",
        "plugin.demo.name",
        True,
    )
    assert [w.code for w in demo.warnings] == ["cpu_intensive"]
    assert (other.id, other.version, other.kind, other.accepted) == ("broken", "", "", False)
    assert other.name_key is None
    assert [p.message_key for p in other.problems] == ["core.plugin.error.manifest_invalid"]
    assert AppStatus(make_app(tmp_path)).plugins() == []


def test_logs_come_from_the_ring_buffer_or_are_empty(tmp_path):
    app = make_app(tmp_path)
    assert AppStatus(app).logs() == []
    app.log_ring = SimpleNamespace(records=lambda after=0: [{"seq": after + 1}])
    assert AppStatus(app).logs(4) == [{"seq": 5}]


def test_plugin_without_manifest_has_no_name_key(tmp_path):
    app = make_app(tmp_path)
    broken = SimpleNamespace(
        directory=tmp_path / "broken",
        manifest=None,
        problems=[PluginProblem("broken", "manifest_invalid")],
        warnings=[],
        accepted=False,
    )
    app.plugins = host(candidates=[broken])
    assert [p.name_key for p in AppStatus(app).plugins()] == [None]


def test_health_uses_public_uptime(tmp_path):
    app = make_app(tmp_path)
    app.uptime = lambda: 12.5
    assert AppStatus(app).health().uptime_seconds == 12.5


def test_uptime_is_zero_before_start_and_counts_after(tmp_path):
    app = make_app(tmp_path)
    assert app.uptime() == 0.0
    app._started = app.clock.monotonic() - 5.0
    assert app.uptime() >= 5.0


class CountingDatabase(Database):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = 0

    async def call(self, work):
        self.calls += 1
        return await super().call(work)


def test_health_reads_no_database_for_the_version(tmp_path):
    app = make_app(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "confluxius.yaml").write_text(
        "integrations: []" + chr(10), encoding="utf-8"
    )
    now = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    status = AppStatus(app)
    assert status.health().config_version is None  # no version store: diagnose or before start

    async def scenario():
        db = CountingDatabase(tmp_path / "data" / CONFIG_DB, migrations=CONFIG_MIGRATIONS)
        await db.open(now)
        try:
            versions = ConfigVersions(
                db,
                FakeClock(now),
                config_file=tmp_path / "config" / "confluxius.yaml",
                data_dir=tmp_path / "data",
                loaded_revision=None,
            )
            await versions.start()
            saved = await versions.save_draft({"integrations": []}, None, origin="test")
            await versions.activate(saved.revision, None)
            await versions.save_draft({"integrations": []}, saved.revision, origin="test")
            app.config_versions = versions
            app.loaded_revision = None
            before = db.calls
            seen = [status.health().config_version for _ in range(10)]
            return before, db.calls, seen
        finally:
            await db.close()

    before, after, seen = asyncio.run(scenario())
    assert after == before
    assert seen[0] == ConfigVersionStatus(1, "2026-11-21T12:00:00Z", None, 1, True)


def test_raw_values_of_a_device(tmp_path):
    from confluxius.core.scheduler import LastRun, ProfileRuns
    from confluxius.plugin_api.profile import Verification

    app = make_app(tmp_path)
    app.registry = Registry(app.catalog)
    app.registry.add_device("sim", "1", name="Sim")
    status = AppStatus(app)

    assert status.raw_values("sim:nope") is None
    assert status.raw_values("sim:1") == {"kind": "none"}

    variant = SimpleNamespace(name="v", points={}, addressing="register", options={})
    profile = SimpleNamespace(
        key="p", points={}, identify=None, defaults={}, verification=Verification.UNVERIFIED
    )
    run = LastRun("main", datetime(2026, 1, 1, tzinfo=UTC), 0.1, None, {})
    stats = JobStats(
        runs=1, skipped=0, errors=0, postprocess_errors=0, last_duration=0.1, last_error=None
    )
    runs = ProfileRuns("i1", profile, variant, ((run, stats),), ("daily",))
    app.scheduler = SimpleNamespace(profile_runs_for_device=lambda uid: [runs])

    answer = status.raw_values("sim:1")

    assert answer["kind"] == "profile"
    (block,) = answer["blocks"]
    assert [group["group"] for group in block["groups"]] == ["main", "daily"]


@pytest.mark.parametrize("message", [{"format": "sml"}, None])
def test_raw_values_of_a_meter(tmp_path, message):
    app = make_app(tmp_path)
    app.registry = Registry(app.catalog)
    app.registry.add_device("sim", "1", name="Sim")
    app.plugins = SimpleNamespace(
        facts=SimpleNamespace(
            status=lambda: [instance(InstanceState.RUNNING)],
            devices_of=lambda instance_id: ("sim:1",),
            feedback_kind=lambda instance_id: "message",
            feedback_message=lambda instance_id: message,
        )
    )

    assert AppStatus(app).raw_values("sim:1") == {"kind": "message", "message": message}


def test_set_entity_name_goes_to_the_registry(tmp_path):
    app = make_app(tmp_path)
    app.registry = Registry(app.catalog)
    device = app.registry.add_device("sim", "1", name="Sim")
    record = app.registry.add_entity(
        device.uid,
        EntityDescription(
            point="p",
            name="Power",
            entity_type=EntityType.SENSOR,
            measurement_class="power",
            unit="W",
        ),
    )
    status = AppStatus(app)
    assert status.set_entity_name(record.entity_id, "Roof").display_name == "Roof"
    assert app.registry.entity(record.uid).overrides.name == "Roof"
    assert status.set_entity_name("sensor.nope", "x") is None
