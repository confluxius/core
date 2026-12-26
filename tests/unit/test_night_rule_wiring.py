import asyncio
import json
from datetime import UTC, datetime

from net import free_port, wait_until
from test_app import RecordingPlatform, example_plugins, run_app

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock, SystemClock
from confluxius.core.loadcheck import ResourceInfo
from confluxius.core.resources import ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.schedule import SunUp
from confluxius.core.scheduler import JobStats, NightMode
from confluxius.core.session import DeviceTiming, SessionLimits
from confluxius.plugins.connections import ManagedConnection
from confluxius.transports.memory import MemoryTransport

LIMITS = SessionLimits(
    response_timeout=0.5, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)
NIGHT = datetime(2026, 11, 20, 23, 0, tzinfo=UTC)  # Berlin, 00:00 local: dark
NOON = datetime(2026, 11, 20, 11, 0, tzinfo=UTC)

LOCATION = "location: {latitude: 52.52, longitude: 13.405, timezone: Europe/Berlin}\n"


def config(platform, resources, instances):
    (platform.config_dir / "confluxius.yaml").write_text(
        LOCATION
        + f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        + resources
        + "integrations:\n"
        + instances,
        encoding="utf-8",
    )


def instance(name, address, night):
    availability = "availability: {offline_at_night: true}, " if night else ""
    return (
        f"  - {{id: {name}, plugin: bus_load, {availability}"
        f"connection: {{resource: gw, address: {address}}}}}\n"
    )


GATEWAY = (
    "resources:\n"
    f"  - {{id: gw, kind: tcp, host: 127.0.0.1, port: {free_port()}, adapter: modbus_rtu}}\n"
)


def test_app_registers_night_rule(tmp_path):
    platform = RecordingPlatform(tmp_path)
    config(platform, GATEWAY, instance("a", 1, True) + instance("b", 2, False))
    seen = {}

    async def during(app):
        health = app.resources.health("gw")
        seen["night"] = (health.offline_expected("1"), health.offline_expected("2"))

    run_app(platform, during, clock=FakeClock(NIGHT))
    assert seen["night"] == (True, False)


def test_rule_ends_with_the_night(tmp_path):
    platform = RecordingPlatform(tmp_path)
    config(platform, GATEWAY, instance("a", 1, True))
    seen = {}

    async def during(app):
        seen["day"] = app.resources.health("gw").offline_expected("1")

    run_app(platform, during, clock=FakeClock(NOON))
    assert seen["day"] is False


def test_night_rule_on_rejected_resource_does_not_fail(tmp_path):
    platform = RecordingPlatform(tmp_path)
    resources = "resources:\n  - {id: gw, kind: mqtt, host: 127.0.0.1, adapter: modbus_rtu}\n"
    config(platform, resources, instance("a", 1, True))
    _app, code, _, records = run_app(platform, clock=FakeClock(NIGHT))
    warnings = [r["message"] for r in records if r["level"] == "WARNING"]
    assert any("night rule not registered" in message for message in warnings)
    assert "127.0.0.1" not in " ".join(r["message"] for r in records)
    assert code == 0


def test_managed_connection_delegates_to_the_health_of_its_resource():
    async def scenario():
        clock = SystemClock()
        manager = ResourceManager(clock, EventBus())
        ours, _ = MemoryTransport.pair(clock)
        manager.register(
            ResourceSpec(id="bus1", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=LIMITS),
            ours,
        )
        manager.health("bus1").expect_offline("4", lambda utc: True)

        def connection(resource, address):
            return ManagedConnection(manager, resource, address, "modbus_rtu", None, DeviceTiming())

        assert connection("bus1", "4").offline_expected() is True
        assert connection("bus1", "5").offline_expected() is False
        # a resource the manager does not know is no error
        assert connection("nope", "4").offline_expected() is False

    asyncio.run(scenario())


def test_metrics_carry_expected_offline_failures(tmp_path, monkeypatch):
    monkeypatch.setattr("confluxius.runtime_metrics.METRICS_INTERVAL", 0.1)
    platform = RecordingPlatform(tmp_path)
    config(platform, GATEWAY, instance("a", 1, False))
    seen = []

    def metrics():
        try:
            return json.loads((platform.data_dir / "metrics.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    async def during(app):
        stats = JobStats(5, 0, 1, 0, 0.1, None, expected_offline_failures=4)
        app.scheduler.all_stats = lambda: {"wr": {"main": stats}}
        await wait_until(lambda: "wr" in metrics().get("scheduler", {}))
        seen.append(metrics()["scheduler"])

    run_app(platform, during)
    assert seen[0]["wr"]["main"]["expected_offline_failures"] == 4
    assert seen[0]["wr"]["main"]["errors"] == 1


def test_night_rule_is_skipped_without_a_complete_location(tmp_path, caplog):
    from confluxius.app import App

    app = App(RecordingPlatform(tmp_path))
    entry = {
        "id": "a",
        "availability": {
            "offline_at_night": True,
            "after_sunset_minutes": 0,
            "before_sunrise_minutes": 0,
        },
    }
    app._connections.manager = ResourceManager(SystemClock(), EventBus())
    app._location = {"latitude": None, "longitude": None, "elevation": 0, "timezone": None}
    app._connections._register_night_rule(entry, "gw", "1")
    app._location = {"latitude": 1.0, "longitude": 1.0, "elevation": 0, "timezone": "Europe"}
    app._connections._register_night_rule(entry, "gw", "1")
    assert "night rule not registered (no_location)" in caplog.text
    assert "night rule not registered (timezone_unknown)" in caplog.text


def test_app_hands_the_night_mode_to_the_instance(tmp_path):
    platform = RecordingPlatform(tmp_path)
    entry = (
        "  - {id: a, plugin: bus_load, availability: {offline_at_night: true, "
        "before_sunrise_minutes: -20, after_sunset_minutes: 15, night_interval_seconds: 600}, "
        "connection: {resource: gw, address: 1}}\n"
    )
    config(platform, GATEWAY, entry + instance("b", 2, False))
    seen = {}

    async def during(app):
        seen.update({key: inst.config.night for key, inst in app.plugins._instances.items()})

    run_app(platform, during, clock=FakeClock(NOON))
    assert seen["b"] is None
    assert seen["a"] == NightMode(
        night=SunUp(False, 20, -15), day=SunUp(True, 20, -15), interval=600
    )


def test_app_runs_a_time_watch_for_the_scheduler(tmp_path):
    platform = RecordingPlatform(tmp_path)
    config(
        platform, "scheduler: {time_sync_grace_seconds: 120}\n" + GATEWAY, instance("a", 1, True)
    )
    seen = {}

    async def during(app):
        seen["watch"] = app.time_watch
        seen["source"] = app.scheduler._time
        for _ in range(5):
            await asyncio.sleep(0)  # the scheduler group starts its tasks on its first step
        seen["running"] = any(
            getattr(task.get_coro(), "__qualname__", "") == "TimeWatch.run"
            for task in asyncio.all_tasks()
        )

    run_app(platform, during, clock=FakeClock(NOON))
    assert seen["watch"] is not None and seen["source"] is seen["watch"]
    assert seen["watch"]._grace == 120
    assert seen["running"]


def test_app_knows_its_resources_for_the_load_check(tmp_path):
    platform = RecordingPlatform(tmp_path)
    resources = (
        GATEWAY
        + "  - {id: net, kind: tcp, host: 127.0.0.1, port: 1, adapter: modbus_tcp}\n"
        + "  - {id: rs, kind: serial, device: /dev/null, baudrate: 19200, adapter: modbus_rtu}\n"
    )
    config(platform, resources, instance("a", 1, False))
    seen = {}

    async def during(app):
        seen.update({r: app.load_monitor.info(r) for r in ("gw", "net", "rs", "nope")})

    run_app(platform, during, clock=FakeClock(NOON))
    assert seen["gw"] == ResourceInfo("tcp", 9600)  # modbus_rtu behind a gateway: a serial bus
    assert seen["net"] == ResourceInfo("tcp", None)
    assert seen["rs"] == ResourceInfo("serial", 19200)
    assert seen["nope"] is None


def test_switching_the_night_rule_off_removes_it(tmp_path):
    from confluxius.app import App

    app = App(RecordingPlatform(tmp_path), clock=FakeClock(NIGHT))
    app._connections.manager = ResourceManager(app.clock, EventBus())
    ours, _ = MemoryTransport.pair(app.clock)
    app.resources.register(
        ResourceSpec(id="gw", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=LIMITS), ours
    )
    app._move({"latitude": 52.52, "longitude": 13.405, "elevation": 0, "timezone": "Europe/Berlin"})
    times = {"after_sunset_minutes": 0, "before_sunrise_minutes": 0}
    health = app.resources.health("gw")
    for night in (True, False):  # the instance is restarted with the other setting
        entry = {"id": "a", "availability": {"offline_at_night": night, **times}}
        app._connections._register_night_rule(entry, "gw", "1")
        assert health.offline_expected("1") is night
