import asyncio
import logging
import time

import pytest
from net import free_port, wait_until

from confluxius.app import App
from confluxius.config.validation import RESOURCE_SCHEMA
from confluxius.core.clock import FakeClock
from confluxius.core.endpoints import tcp_key
from confluxius.core.resources import ResourceKind
from confluxius.plugin_api.schema import validate
from confluxius.transports import create_transports, resource_spec
from confluxius.transports.resolver import Resolver
from confluxius.transports.tcp import TcpTransport


def entry(**fields):
    base = {"id": "r", "kind": "http", "host": "dev", "adapter": "http"}
    validated, _ = validate(RESOURCE_SCHEMA, {**base, **fields})
    return validated


def build(**fields):
    resolver = Resolver()
    try:
        return create_transports(entry(**fields), FakeClock(), resolver)
    finally:
        resolver.close()


def test_http_entry_gives_on_demand_transports_with_default_port():
    transports = build(connections=2)
    assert len(transports) == 2 and all(isinstance(t, TcpTransport) for t in transports)
    assert all(t.keys == {tcp_key("dev", 80)} for t in transports)
    assert all(t.connect_seconds > 0 for t in transports)  # on demand
    secure = build(tls=True)
    assert secure[0].keys == {tcp_key("dev", 443)}


def test_tcp_entry_with_connections_gives_that_many_transports():
    transports = build(kind="tcp", host="inv", adapter="modbus_tcp", connections=3)
    assert len(transports) == 3
    assert all(t.keys == {tcp_key("inv", 502)} and t.connect_seconds == 0 for t in transports)


def test_every_tcp_transport_gets_the_resolver():
    resolver = Resolver()
    try:
        for kind, adapter in (("tcp", "modbus_tcp"), ("http", "http")):
            transports = create_transports(
                entry(kind=kind, host="localhost", adapter=adapter, connections=2),
                FakeClock(),
                resolver,
            )
            assert all(t._resolver is resolver for t in transports)
    finally:
        resolver.close()


def test_resource_spec_of_http_has_peer_and_credentials():
    spec = resource_spec(entry(host="Dev", port=8080, username="admin", password="pw"))
    assert spec.kind is ResourceKind.HTTP and spec.peer == "Dev:8080"
    assert spec.credentials.username == "admin" and spec.credentials.password.reveal() == "pw"
    assert resource_spec(entry()).credentials is None


def test_peer_omits_the_default_port():
    assert resource_spec(entry()).peer == "dev"
    assert resource_spec(entry(port=80)).peer == "dev"
    assert resource_spec(entry(tls=True)).peer == "dev"
    assert resource_spec(entry(tls=True, port=80)).peer == "dev:80"
    assert resource_spec(entry(kind="tcp", adapter="modbus_tcp")).peer == "dev"


def test_peer_brackets_ipv6_literals():
    assert resource_spec(entry(host="::1", port=8080)).peer == "[::1]:8080"
    assert resource_spec(entry(host="::1")).peer == "[::1]"


def test_resource_spec_has_zero_frame_gap_for_tcp_and_http():
    assert resource_spec(entry()).limits.frame_gap == 0.0
    assert resource_spec(entry(kind="tcp", adapter="modbus_tcp")).limits.frame_gap == 0.0


def test_missing_ca_file_is_an_oserror_at_open():
    async def scenario():
        resolver = Resolver()
        (transport,) = create_transports(
            entry(host="127.0.0.1", tls=True, tls_ca_file="/nonexistent/ca.pem"),
            FakeClock(),
            resolver,
        )
        try:
            with pytest.raises(OSError):
                await transport.open()
        finally:
            await transport.close(1.0)
            resolver.close()

    asyncio.run(scenario())


def test_missing_ca_file_fails_only_that_resource_and_not_the_platform(tmp_path, caplog):
    from test_app import RecordingPlatform

    async def scenario():
        async def idle(reader, writer):
            await asyncio.sleep(5)

        server = await asyncio.start_server(idle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        platform = RecordingPlatform(tmp_path)
        missing = (tmp_path / "secret-dir" / "missing.pem").as_posix()
        (platform.config_dir / "confluxius.yaml").write_text(
            "resources:\n"
            f"  - {{id: good, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
            f"  - {{id: bad, kind: http, host: 127.0.0.1, port: {free_port()}, tls: true,"
            f" tls_ca_file: '{missing}', adapter: http}}\n",
            encoding="utf-8",
        )
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.resources is not None and len(app.resources.info()) == 2)

            def states():
                return {info.id: info.status for info in app.resources.info()}

            await wait_until(lambda: states() == {"bad": "failed", "good": "open"})
            assert app.mode.value == "normal"
            begin = time.monotonic()
            app.request_stop()
            assert await asyncio.wait_for(task, 60) == 0
            assert time.monotonic() - begin < 10
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "resource bad cannot be opened" in caplog.text
    assert "missing.pem" not in caplog.text and "secret-dir" not in caplog.text


def test_mqtt_spec_and_peer():
    spec = resource_spec(
        entry(kind="mqtt", host="broker.lan", adapter="mqtt", client_id="c1", keepalive_seconds=30)
    )
    assert spec.kind is ResourceKind.MQTT
    assert spec.peer == "broker.lan"
    assert (spec.client_id, spec.keepalive) == ("c1", 30)


def test_retry_maximum_defaults_follow_the_kind():
    assert resource_spec(entry()).backoff.maximum == 30  # LAN device: a failed try costs little
    assert resource_spec(entry(kind="mqtt", adapter="mqtt")).backoff.maximum == 60
    assert resource_spec(entry(kind="tcp", adapter="modbus_tcp")).backoff.maximum == 600
    assert resource_spec(entry(device_retry_max_seconds=300)).backoff.maximum == 300
    assert resource_spec(entry(device_retry_max_seconds=5)).backoff.maximum == 5


def test_response_timeout_defaults_follow_the_kind():
    def timeout(**fields):
        return resource_spec(entry(**fields)).limits.response_timeout

    assert timeout() == 5  # a web server, often on the internet, takes longer than a bus
    assert timeout(kind="mqtt", adapter="mqtt") == 5
    assert timeout(kind="tcp", adapter="modbus_tcp") == 1
    assert timeout(kind="serial", adapter="modbus_rtu", port="/dev/x") == 1
    assert timeout(response_timeout_seconds=0.5) == 0.5
    assert timeout(kind="tcp", adapter="modbus_tcp", response_timeout_seconds=3) == 3


def test_reopen_maximum_defaults_follow_the_kind():
    assert resource_spec(entry()).reopen_max == 30  # LAN device: a failed try costs little
    assert resource_spec(entry(reopen_max_seconds=120)).reopen_max == 120
    assert resource_spec(entry(kind="tcp", adapter="modbus_tcp")).reopen_max == 300
    assert resource_spec(entry(kind="mqtt", adapter="mqtt")).reopen_max == 300
    assert (
        resource_spec(entry(kind="serial", adapter="modbus_rtu", port="/dev/x")).reopen_max == 300
    )
    assert (
        resource_spec(entry(kind="tcp", adapter="modbus_tcp", reopen_max_seconds=7)).reopen_max == 7
    )


def test_missing_reopen_maximum_validates():
    validated, errors = validate(
        RESOURCE_SCHEMA, {"id": "r", "kind": "http", "host": "dev", "adapter": "http"}
    )
    assert not errors
    assert resource_spec(validated).reopen_max == 30


def test_mqtt_peer_names_a_non_default_port():
    spec = resource_spec(entry(kind="mqtt", host="broker.lan", port=1884, adapter="mqtt"))
    assert spec.peer == "broker.lan:1884"


def test_mqtt_creates_one_persistent_tcp_transport():
    [transport] = build(kind="mqtt", adapter="mqtt", host="127.0.0.1")
    assert isinstance(transport, TcpTransport)
    assert transport.keys == {tcp_key("127.0.0.1", 1883)}
    assert transport.connect_seconds == 0.0  # persistent, not on demand
