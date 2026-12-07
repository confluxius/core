# tests/sim/test_http_simulator.py: ResourceManager + create_transports + HttpAdapter against
# HttpDevice on 127.0.0.1:0, with the system clock
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import queue
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from confluxius.config.validation import RESOURCE_SCHEMA
from confluxius.core.bus import EventBus
from confluxius.core.clock import SystemClock
from confluxius.core.events import ResourceStateChanged
from confluxius.core.resources import ResourceManager
from confluxius.integrations.http.plugin import HttpAdapter
from confluxius.plugin_api import CommunicationError, Priority
from confluxius.plugin_api.schema import validate
from confluxius.simulator.__main__ import main
from confluxius.simulator.http import HttpDevice
from confluxius.transports import create_transports, resource_spec
from confluxius.transports.resolver import Resolver

TLS_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "tls"


class FixedResolver(Resolver):
    """Every name leads to the loopback address."""

    async def resolve(self, clock, host, port, timeout):
        return ("127.0.0.1",)


class Bench:
    def __init__(self, manager, events, device, server, port):
        self.manager = manager
        self.events = events
        self.device = device
        self.servers = [server]  # every server of this bench, closed on every path
        self.port = port

    @property
    def server(self):
        return self.servers[-1]

    async def restart(self):
        self.servers.append(await self.device.serve("127.0.0.1", self.port))

    async def wait_for(self, status, seconds=10.0):
        deadline = time.monotonic() + seconds
        while self.status() != status and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert self.status() == status

    async def get(self, path, *, query=None, once=False):
        async with self.manager.session("dev").transaction("1", Priority.SCHEDULED) as link:
            return await HttpAdapter().client("http", link).get(path, query=query, once=once)

    async def post(self, path):
        async with self.manager.session("dev").transaction("1", Priority.SCHEDULED) as link:
            return await HttpAdapter().client("http", link).request("POST", path)

    def status(self):
        return self.manager.info()[0].status


@contextlib.asynccontextmanager
async def bench(*, device=None, entry=None, tls_context=None, resolver=None, run=False):
    device = HttpDevice(**(device or {}))
    server = await device.serve("127.0.0.1", 0, ssl=tls_context)
    port = server.sockets[0].getsockname()[1]
    clock = SystemClock()
    bus = EventBus()
    events = bus.subscribe(ResourceStateChanged, name="test", maxsize=1000)
    manager = ResourceManager(clock, bus)
    resolver = resolver or Resolver()
    raw = {
        "id": "dev",
        "kind": "http",
        "host": "127.0.0.1",
        "port": port,
        "adapter": "http",
        "response_timeout_seconds": 2.0,
        **(entry or {}),
    }
    validated, _ = validate(RESOURCE_SCHEMA, raw)
    manager.register(resource_spec(validated), create_transports(validated, clock, resolver))
    runner = None
    current = Bench(manager, events, device, server, port)
    try:
        await manager.open_all()
        if run:
            runner = asyncio.create_task(manager.run())
        yield current
    finally:
        if runner is not None:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
        await manager.close(clock.monotonic() + 2.0)
        resolver.close()
        for item in current.servers:
            item.close()
        device.drop_connections()
        for item in current.servers:
            await asyncio.wait_for(item.wait_closed(), 5)


def test_get_status_through_the_resource_manager():
    async def scenario():
        async with bench() as b:
            first = await b.get("/status")
            second = await b.get("/status")
            assert first.status == 200 and first.json() == {"counter": 1, "power_w": 1001}
            assert second.json() == {"counter": 2, "power_w": 1002}
            assert (await b.get("/big", query={"bytes": "5000"})).body == b"x" * 5000
            assert (await b.get("/nothing")).status == 404
            assert b.status() == "open" and b.device.requests == 4

    asyncio.run(scenario())


def test_chunked_answers_are_read():
    async def scenario():
        async with bench(device={"chunked": True}) as b:
            assert (await b.get("/status")).json()["counter"] == 1

    asyncio.run(scenario())


def test_close_after_every_request_keeps_the_resource_open():
    async def scenario():
        async with bench(device={"close_after": 1}) as b:
            for number in range(1, 11):
                response = await b.get("/status")
                assert response.status == 200 and response.json()["counter"] == number
            assert b.status() == "open"
            assert b.device.connections == 10
            assert "failed" not in [event.state for event in b.events.drain()]

    asyncio.run(scenario())


def test_unknown_simulator_mode_exits_with_code_2():
    with pytest.raises(SystemExit) as raised:
        main(["nonsense"])
    assert raised.value.code == 2


@pytest.mark.parametrize("auth", ["basic", "digest"])
def test_login_against_the_simulator(auth):
    async def scenario():
        login = {"username": "admin", "password": "pw-1"}
        async with bench(device={"auth": auth, "password": "pw-1"}, entry=login) as b:
            for _ in range(120):  # a digest nonce changes after 100 requests (stale=true)
                assert (await b.get("/status")).status == 200
            assert b.status() == "open"
        wrong = {"username": "admin", "password": "wrong"}
        async with bench(device={"auth": auth, "password": "pw-1"}, entry=wrong) as b:
            assert (await b.get("/status")).status == 401
            assert b.status() == "open"
        async with bench(device={"auth": auth}) as b:  # no credentials: the 401 goes to the caller
            assert (await b.get("/status")).status == 401

    asyncio.run(scenario())


def test_cookie_login_is_kept_per_connection():
    async def scenario():
        async with bench(device={"cookie_login": True}) as b:
            assert (await b.get("/status")).status == 401
            assert (await b.post("/login")).status == 200
            assert (await b.get("/status")).status == 200
            assert (await b.get("/big", query={"bytes": "3"})).body == b"xxx"

    asyncio.run(scenario())


def test_two_connections_serve_two_slow_requests_at_once():
    async def scenario():
        async with bench(device={"delay": 0.5}, entry={"connections": 2}) as b:
            start = time.monotonic()
            first, second = await asyncio.gather(b.get("/status"), b.get("/status"))
            elapsed = time.monotonic() - start
            assert first.status == second.status == 200
            assert 0.45 <= elapsed < 0.95  # one after the other: 1.0 s
            assert b.device.connections == 2

    asyncio.run(scenario())


def test_endless_answer_ends_with_response_too_large_and_next_request_works():
    async def scenario():
        async with bench(device={"endless": True}) as b:
            with pytest.raises(CommunicationError) as raised:
                await b.get("/status")
            assert raised.value.code == "response_too_large"
            assert b.status() == "open"
            b.device.endless = False
            assert (await b.get("/status")).status == 200
            assert b.status() == "open"

    asyncio.run(scenario())


def test_https_with_fingerprint_against_the_simulator():
    async def scenario():
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS_DIR / "cert.pem", TLS_DIR / "key.pem")
        der = ssl.PEM_cert_to_DER_cert((TLS_DIR / "cert.pem").read_text())
        fingerprint = hashlib.sha256(der).hexdigest()
        entry = {"tls": True, "tls_fingerprint": fingerprint}
        async with bench(entry=entry, tls_context=context) as b:
            assert (await b.get("/status")).json()["counter"] == 1
            assert (await b.get("/status")).json()["counter"] == 2
            assert b.status() == "open"

    asyncio.run(scenario())


def test_server_gone_fails_the_resource_and_it_reopens():
    async def scenario():
        async with bench(entry={"reopen_initial_seconds": 0.1}, run=True) as b:
            assert (await b.get("/status")).status == 200
            b.server.close()
            b.device.drop_connections()
            await asyncio.wait_for(b.server.wait_closed(), 5)
            with pytest.raises(CommunicationError):
                await b.get("/status")
            await b.wait_for("failed")
            with pytest.raises(CommunicationError) as raised:
                await b.get("/status")
            assert raised.value.code == "resource_unavailable"
            await b.restart()
            await b.wait_for("open")
            assert (await b.get("/status")).status == 200
            states = [event.state for event in b.events.drain()]
            assert states[0] == "open" and "failed" in states and states[-1] == "open"

    asyncio.run(scenario())


def test_credentials_and_paths_never_reach_the_log(caplog):
    caplog.set_level(logging.DEBUG)
    host = "meter-unique-789.example"

    async def scenario():
        secrets_ = {"username": "admin", "password": "pw-unique-123"}
        entry = {"host": host, **secrets_}
        async with bench(
            device={"auth": "digest", "password": "other"}, entry=entry, resolver=FixedResolver()
        ) as b:
            assert (await b.get("/status", query={"token": "t-unique-456"})).status == 401
            b.device.auth = "none"
            assert (await b.get("/status?token=t-unique-456")).status == 200
            b.server.close()
            b.device.drop_connections()
            await asyncio.wait_for(b.server.wait_closed(), 5)
            with pytest.raises(CommunicationError):
                await b.get("/status?token=t-unique-456")

    asyncio.run(scenario())
    text = caplog.text
    assert "resource dev failed: " in text  # the scenario did log; now look for leaks
    assert any(record.levelno >= logging.ERROR for record in caplog.records)
    for forbidden in ("pw-unique-123", "t-unique-456", "Authorization", host, "/status"):
        assert forbidden not in text


def test_command_line_prints_its_endpoint():
    source = str(Path(__file__).resolve().parents[2] / "src")
    process = subprocess.Popen(
        [sys.executable, "-m", "confluxius.simulator", "http", "--port", "0", "--auth", "digest"],
        stdout=subprocess.PIPE,
        text=True,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(filter(None, [source, os.environ.get("PYTHONPATH")])),
        },
    )
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        line = json.loads(lines.get(timeout=20))
        assert line["host"] == "127.0.0.1" and line["port"] > 0
    finally:
        process.kill()
        process.communicate(timeout=10)


@pytest.mark.parametrize("auth", ["none", "basic", "digest"])
def test_routes_serve_json_files(auth, tmp_path):
    from confluxius.simulator.http import load_routes

    (tmp_path / "status.json").write_text('{"switch:0": {"apower": 12.5}}', encoding="utf-8")
    (tmp_path / "routes.yaml").write_text("/rpc/status: status.json\n", encoding="utf-8")
    routes = load_routes(tmp_path / "routes.yaml")

    async def scenario():
        login = {"username": "admin", "password": "pw-1"} if auth != "none" else {}
        device = {"auth": auth, "password": "pw-1", "routes": routes}
        async with bench(device=device, entry=login) as b:
            response = await b.get("/rpc/status")
            assert response.status == 200
            assert response.json() == {"switch:0": {"apower": 12.5}}
            assert dict(response.headers)["content-type"] == "application/json"
            assert (await b.get("/rpc/unknown")).status == 404

    asyncio.run(scenario())


def test_routes_file_must_be_valid(tmp_path):
    from confluxius.simulator.http import load_routes

    (tmp_path / "bad.yaml").write_text("- a\n", encoding="utf-8")
    with pytest.raises(TypeError):
        load_routes(tmp_path / "bad.yaml")
    (tmp_path / "bad.yaml").write_text("nopath: x.json\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_routes(tmp_path / "bad.yaml")


def test_a_drop_path_closes_after_the_request_arrived():
    async def scenario():
        async with bench(device={"drop_paths": frozenset({"/relay/0"})}) as b:
            with pytest.raises(CommunicationError):
                await b.get("/relay/0", query={"turn": "on"}, once=True)
            assert b.device.paths == ["/relay/0"]  # it arrived once and got no answer
            assert (await b.get("/status")).status == 200
            assert b.device.paths == ["/relay/0", "/status"]
            assert b.device.requests == 2

    asyncio.run(scenario())


def test_a_slow_path_answers_late():
    async def scenario():
        async with bench(device={"slow_paths": {"/relay/0": 1.0}}) as b:
            start = time.monotonic()
            response = await b.get("/relay/0")
            assert time.monotonic() - start >= 0.9
            assert (response.status, response.json()) == (200, {})
            start = time.monotonic()
            assert (await b.get("/status")).status == 200
            assert time.monotonic() - start < 0.8  # not slow like the other path
            assert b.device.paths == ["/relay/0", "/status"]

    asyncio.run(scenario())
