import asyncio
import json
import threading
import time
from decimal import Decimal

import pytest
from net import free_port, wait_until
from test_app import RecordingPlatform, example_plugins

from confluxius.app import App
from confluxius.core.bus import EventBus
from confluxius.core.clock import SystemClock
from confluxius.core.events import Event
from confluxius.core.registry import entity_uid
from confluxius.core.resources import ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.session import DeviceTiming, SessionLimits
from confluxius.integrations.modbus.plugin import ModbusAdapter
from confluxius.plugin_api import CommunicationError, Priority
from confluxius.plugins.connections import ManagedConnection
from confluxius.simulator.http import HttpDevice
from confluxius.simulator.rtu import RtuSimulator
from confluxius.simulator.slave import ModbusSlave
from confluxius.transports import resource_spec
from confluxius.transports.memory import MemoryTransport

LIMITS = SessionLimits(
    response_timeout=0.5, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


def test_connection_yields_the_adapter_client():
    async def scenario():
        clock = SystemClock()
        manager = ResourceManager(clock, EventBus())
        ours, theirs = MemoryTransport.pair(clock)
        manager.register(
            ResourceSpec(id="bus1", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=LIMITS),
            ours,
        )
        await manager.open_all()
        server = asyncio.create_task(
            RtuSimulator(clock, [ModbusSlave(4, holding={0: 77})]).serve(theirs)
        )
        connection = ManagedConnection(
            manager, "bus1", "4", "modbus_rtu", ModbusAdapter(), DeviceTiming()
        )
        async with connection.transaction(Priority.MANUAL) as modbus:
            assert await modbus.read_holding_registers(0, 1) == (77,)
        server.cancel()
        await asyncio.gather(server, return_exceptions=True)
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_resource_errors_become_communication_errors():
    async def scenario():
        clock = SystemClock()
        manager = ResourceManager(clock, EventBus())
        bus, _peer = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/a"}))
        meter, _source = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/m"}))
        manager.register(
            ResourceSpec(id="bus1", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=LIMITS),
            bus,
        )
        manager.register(
            ResourceSpec(id="meter", kind=ResourceKind.SERIAL_STREAM, adapter="", limits=LIMITS),
            meter,
        )

        def connection(resource):
            return ManagedConnection(manager, resource, "1", "", None, DeviceTiming())

        with pytest.raises(CommunicationError) as raised:
            connection("bus1").stream()
        assert raised.value.code == "not_a_stream"
        for resource, code in (("meter", "not_transactional"), ("nope", "resource_unavailable")):
            with pytest.raises(CommunicationError) as raised:
                async with connection(resource).transaction(Priority.MANUAL):
                    pass
            assert raised.value.code == code
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_resource_spec_derives_the_frame_gap():
    entry = {
        "id": "bus1",
        "kind": "serial",
        "adapter": "modbus_rtu",
        "device": "COM3",
        "hardware_id": "",
        "baudrate": 9600,
        "bytesize": 8,
        "parity": "E",
        "stopbits": 1,
        "host": "",
        "port": 502,
        "response_timeout_seconds": 1.0,
        "frame_gap_seconds": None,
        "max_requests": 8,
        "contiguous_max_requests": 64,
        "queue_timeout_seconds": 30,
        "failures_before_block": 3,
        "device_retry_initial_seconds": 10,
        "device_retry_max_seconds": 600,
        "reopen_initial_seconds": 5,
        "reopen_max_seconds": 300,
        "absence_seconds": 30,
    }
    spec = resource_spec(entry)
    assert spec.limits.frame_gap == pytest.approx(3.5 * 11 / 9600)
    assert spec.limits.max_requests == 8 and spec.queue_timeout == 30


def http_config(platform, port, interval=1):
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "resources:\n"
        f"  - {{id: dev1, kind: http, host: 127.0.0.1, port: {port}, adapter: http,"
        " username: admin, password: secret, response_timeout_seconds: 2.0}\n"
        "integrations:\n"
        f"  - {{id: hl, plugin: http_load, settings: {{interval_seconds: {interval}}},"
        " connection: {resource: dev1}}\n",
        encoding="utf-8",
    )


def run_http_app(platform, during, stop_wait=10.0):
    """Start an HTTP simulator and the app, run `during`, stop; return (app, code)."""

    async def scenario():
        device = HttpDevice(auth="digest")
        server = await device.serve("127.0.0.1", platform.http_port)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await during(app)
            app.request_stop()
            code = await asyncio.wait_for(task, stop_wait)
            return app, code
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    return asyncio.run(scenario())


def http_platform(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.http_port = free_port()
    http_config(platform, platform.http_port)
    return platform


def http_value(app):
    state = app.states.get(entity_uid("http_load", "http_load", "value"))
    return None if state is None else state.value


def test_http_load_publishes_the_simulator_value(tmp_path):
    platform = http_platform(tmp_path)

    async def during(app):
        await wait_until(lambda: (http_value(app) or 0) >= 1000)  # at most 5 s
        assert http_value(app) >= Decimal(1000)

    _, code = run_http_app(platform, during)
    assert code == 0


def test_stop_with_http_traffic_returns_zero_and_leaves_only_the_resolver_thread(tmp_path):
    platform = http_platform(tmp_path)

    async def during(app):
        await wait_until(lambda: http_value(app) is not None)

    _, code = run_http_app(platform, during)
    assert code == 0
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        extra = [
            t.name
            for t in threading.enumerate()
            if t is not threading.main_thread() and t.name != "confluxius-resolver"
        ]
        if not extra:
            break
        time.sleep(0.05)
    assert extra == []


def test_metrics_list_transactions_and_connections_per_resource(tmp_path):
    platform = http_platform(tmp_path)

    async def during(app):
        await wait_until(lambda: http_value(app) is not None)
        # the metrics file is rewritten every 5 s; wait for a version that has counted traffic
        target = platform.data_dir / "metrics.json"

        def counted():
            try:
                entries = json.loads(target.read_text(encoding="utf-8")).get("resources", [])
            except (OSError, ValueError):
                return False
            return bool(entries) and entries[0].get("transactions", 0) > 0

        await wait_until(counted, timeout=12)

    run_http_app(platform, during)
    (entry,) = json.loads((platform.data_dir / "metrics.json").read_text(encoding="utf-8"))[
        "resources"
    ]
    assert entry["id"] == "dev1" and entry["transactions"] > 0 and entry["connections"] == 1


# --- mqtt resources (plan 4c, task 5) ----------------------------------------------------------


def mqtt_connection(clock, kind=ResourceKind.MQTT):
    from broker_fakes import ScriptedProtocol

    manager = ResourceManager(clock, EventBus())
    ours, broker_end = MemoryTransport.pair(
        clock, keys=frozenset({"tcp:broker:1883"}), seconds_per_byte=0.0
    )
    if kind is ResourceKind.MQTT:
        manager.register(
            ResourceSpec(id="b", kind=kind, adapter="mqtt", limits=LIMITS),
            ours,
            broker=ScriptedProtocol,
        )
    else:
        manager.register(ResourceSpec(id="b", kind=kind, adapter="x", limits=LIMITS), ours)
    connection = ManagedConnection(manager, "b", "", "mqtt", None, DeviceTiming())
    return manager, connection, broker_end


def test_subscribe_and_publish_go_through_the_broker_session():
    from broker_fakes import settle

    from confluxius.core.clock import FakeClock

    async def scenario():
        clock = FakeClock()
        manager, connection, broker_end = mqtt_connection(clock)
        subscription = connection.subscribe("a/#")
        opening = asyncio.ensure_future(manager.open_all())
        await settle()
        wire = await broker_end.read_some(0.0)
        await broker_end.write(b"c;")
        await settle()
        wire += await broker_end.read_some(0.0)
        await broker_end.write(b"a1;")
        await opening
        await settle()
        runner = asyncio.create_task(manager.run())
        await connection.publish("a/b", b"1")
        wire += await broker_end.read_some(0.0)
        assert wire == b"C;Sa/#;Ma/b;"
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await subscription.aclose()
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_subscribe_on_a_tcp_resource_is_not_a_broker():
    from confluxius.core.clock import FakeClock

    async def scenario():
        _manager, connection, _ = mqtt_connection(FakeClock(), ResourceKind.TCP)
        with pytest.raises(CommunicationError) as caught:
            connection.subscribe("a/#")
        assert caught.value.code == "not_a_broker"
        with pytest.raises(CommunicationError) as caught:
            await connection.publish("a", b"")
        assert caught.value.code == "not_a_broker"

    asyncio.run(scenario())


def test_publish_with_qos2_is_a_value_error():
    from confluxius.core.clock import FakeClock

    async def scenario():
        _, connection, _ = mqtt_connection(FakeClock(), ResourceKind.TCP)
        with pytest.raises(ValueError):  # before the resource kind is looked at
            await connection.publish("a", b"", qos=2)

    asyncio.run(scenario())


def test_transaction_on_mqtt_is_not_transactional():
    from confluxius.core.clock import FakeClock

    async def scenario():
        _, connection, _ = mqtt_connection(FakeClock())
        with pytest.raises(CommunicationError) as caught:
            async with connection.transaction():
                pass
        assert caught.value.code == "not_transactional"

    asyncio.run(scenario())


# --- mqtt_load end to end (plan 4c, task 7) ----------------------------------------------------


def test_app_with_mqtt_load_counts_ticks_from_the_simulator(tmp_path):
    from confluxius.simulator.mqtt import MqttBroker

    platform = RecordingPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "resources:\n"
        f"  - {{id: broker1, kind: mqtt, host: 127.0.0.1, port: {port}, adapter: mqtt,"
        " username: admin, password: secret}\n"
        "integrations:\n"
        "  - {id: ml, plugin: mqtt_load, settings: {subscribe: 'load/#',"
        " publish_topic: load/out/m1, interval_seconds: 1},"
        " connection: {resource: broker1}}\n",
        encoding="utf-8",
    )
    broker = MqttBroker(username="admin", password="secret", tick=[("load/tick", 0.05)])

    def received(app):
        state = app.states.get(entity_uid("mqtt_load", "ml", "received"))
        return None if state is None else state.value

    async def scenario():
        await broker.start("127.0.0.1", port)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(lambda: (received(app) or 0) > 0)

            def counted():
                try:
                    entries = json.loads(
                        (platform.data_dir / "metrics.json").read_text(encoding="utf-8")
                    )["resources"]
                except (OSError, ValueError, KeyError):
                    return False
                return (
                    bool(entries) and entries[0]["status"] == "open" and entries[0]["messages"] > 0
                )

            await wait_until(counted, timeout=12)
            app.request_stop()
            return await asyncio.wait_for(task, 60)
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            await broker.close()

    assert asyncio.run(scenario()) == 0
    assert broker.stats["publishes_in"] >= 1  # the counter went out on load/out/m1
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        extra = [
            t.name
            for t in threading.enumerate()
            if t is not threading.main_thread() and t.name != "confluxius-resolver"
        ]
        if not extra:
            break
        time.sleep(0.05)
    assert extra == []


def _http_entry(**extra):
    entry = {
        "id": "h1",
        "kind": "http",
        "adapter": "http",
        "host": "127.0.0.1",
        "port": 80,
        "response_timeout_seconds": 1.0,
        "frame_gap_seconds": None,
        "max_requests": 1,
        "contiguous_max_requests": 64,
        "queue_timeout_seconds": 30,
        "failures_before_block": 3,
        "device_retry_initial_seconds": 10,
        "device_retry_max_seconds": 600,
        "reopen_initial_seconds": 5,
        "reopen_max_seconds": 300,
        "absence_seconds": 30,
    }
    entry.update(extra)
    return entry


def test_a_username_from_secrets_is_sent_as_text():
    from confluxius.plugin_api import Secret

    spec = resource_spec(_http_entry(username=Secret("admin"), password=Secret("pw")))
    assert spec.credentials is not None
    assert spec.credentials.username == "admin"
    assert type(spec.credentials.username) is str
    assert spec.credentials.password.reveal() == "pw"


def test_an_empty_secret_username_means_no_credentials():
    from confluxius.plugin_api import Secret

    assert (
        resource_spec(_http_entry(username=Secret(""), password=Secret("pw"))).credentials is None
    )


def test_connection_status_topic_and_wait_connected():
    from broker_fakes import ScriptedProtocol, settle

    from confluxius.core.clock import FakeClock

    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, broker_end = MemoryTransport.pair(
            clock, keys=frozenset({"tcp:broker:1883"}), seconds_per_byte=0.0
        )
        spec = ResourceSpec(
            id="b",
            kind=ResourceKind.MQTT,
            adapter="mqtt",
            limits=LIMITS,
            status=("x/status", "online", "offline"),
        )
        manager.register(spec, ours, broker=ScriptedProtocol)
        connection = ManagedConnection(manager, "b", "", "mqtt", None, DeviceTiming())
        assert connection.status_topic == "x/status"
        waiting = asyncio.ensure_future(connection.wait_connected())
        opening = asyncio.ensure_future(manager.open_all())
        await settle()
        await broker_end.write(b"c;")
        await settle()
        assert await broker_end.read_some(0.0) == b"C;Mx/status;"
        await broker_end.write(b"a1;")
        await opening
        await settle()
        assert waiting.done() and waiting.result() == 1
        assert connection.connected is True and connection.connections == 1
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_status_topic_is_empty_without_status_or_broker():
    from confluxius.core.clock import FakeClock

    _, connection, _ = mqtt_connection(FakeClock())
    assert connection.status_topic == ""
    _, tcp_connection, _ = mqtt_connection(FakeClock(), kind=ResourceKind.TCP)
    assert tcp_connection.status_topic == ""


def test_status_payloads_of_a_broker_connection():
    from confluxius.core.clock import FakeClock

    clock = FakeClock()
    manager = ResourceManager(clock, EventBus())
    ours, _broker_end = MemoryTransport.pair(
        clock, keys=frozenset({"tcp:broker:1883"}), seconds_per_byte=0.0
    )
    from broker_fakes import ScriptedProtocol

    spec = ResourceSpec(
        id="b",
        kind=ResourceKind.MQTT,
        adapter="mqtt",
        limits=LIMITS,
        status=("x/status", "up", "down"),
    )
    manager.register(spec, ours, broker=ScriptedProtocol)
    connection = ManagedConnection(manager, "b", "", "mqtt", None, DeviceTiming())
    assert (connection.status_online, connection.status_offline) == ("up", "down")
    _, plain, _ = mqtt_connection(FakeClock())
    assert (plain.status_online, plain.status_offline) == ("", "")
    _, tcp_connection, _ = mqtt_connection(FakeClock(), kind=ResourceKind.TCP)
    assert (tcp_connection.status_online, tcp_connection.status_offline) == ("", "")


def test_connection_state_of_a_resource_that_is_no_broker():
    from confluxius.core.clock import FakeClock

    async def scenario():
        _, connection, _ = mqtt_connection(FakeClock(), ResourceKind.TCP)
        assert connection.connected is False
        assert connection.connections == 0
        with pytest.raises(CommunicationError) as caught:
            await connection.wait_disconnected(1)
        assert caught.value.code == "not_a_broker"

    asyncio.run(scenario())


def test_connection_datagrams_refused_on_tcp():
    async def scenario():
        clock = SystemClock()
        manager = ResourceManager(clock, EventBus())
        ours, _peer = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(
            ResourceSpec(id="bus1", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=LIMITS),
            ours,
        )
        connection = ManagedConnection(manager, "bus1", "1", "", None, DeviceTiming())
        with pytest.raises(CommunicationError) as raised:
            connection.datagrams()
        assert raised.value.code == "not_multicast"
        unknown = ManagedConnection(manager, "nope", "1", "", None, DeviceTiming())
        with pytest.raises(CommunicationError) as raised:
            unknown.datagrams()
        assert raised.value.code == "resource_unavailable"

    asyncio.run(scenario())


def test_connection_tells_its_address():
    connection = ManagedConnection(
        ResourceManager(SystemClock(), EventBus()), "b", "1900000001", "", None, DeviceTiming()
    )
    assert connection.address == "1900000001"
