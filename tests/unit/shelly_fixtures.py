"""A simulated Shelly: the connection of the plugin with fixed answers (phase 5b2, 8b2)."""

import asyncio
import contextlib
import json
from pathlib import Path

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.integrations.shelly.plugin import ShellyIntegration
from confluxius.plugin_api import CommunicationError, HttpResponse, PluginKind, Priority
from confluxius.plugins.context import HostContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "shelly"
MAC = "AABBCCDDEEFF"
OTHER_MAC = "112233445566"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def gen1(name):
    return {
        "/shelly": load(f"{name}_shelly"),
        "/settings": load(f"{name}_settings"),
        "/status": load(f"{name}_status"),
    }


def gen2():
    return {
        "/shelly": load("gen2_plus1pm_shelly"),
        "/rpc/Shelly.GetConfig": load("gen2_plus1pm_config"),
        "/rpc/Shelly.GetStatus": load("gen2_plus1pm_status"),
    }


class FakeClient:
    def __init__(self, device):
        self.device = device
        self.has_credentials = device.credentials

    async def get(self, path, *, query=None, headers=(), once=False):
        device = self.device
        device.sequence.append(path)
        if path in device.handlers:  # a write target: recorded apart from the reads
            device.writes.append((path, dict(query or {})))
            device.onces.append(once)
            device.write_times.append(device.clock.monotonic())
            if device.write_hang > 0:
                device.write_hang -= 1
                await asyncio.Event().wait()  # until cancelled
            if device.write_down:
                raise CommunicationError("response_timeout")
            if device.write_status != 200:
                return HttpResponse(status=device.write_status, reason="", headers=(), body=b"")
            body = json.dumps(device.handlers[path](dict(query or {}))).encode()
            return HttpResponse(status=200, reason="", headers=(), body=body)
        device.read_onces.append(once)
        if device.read_hang == path:
            await asyncio.Event().wait()  # until cancelled
        self.device.requests.append(("GET", path))
        if self.device.down:
            raise CommunicationError("response_timeout")
        if self.device.status_code != 200:
            return HttpResponse(status=self.device.status_code, reason="", headers=(), body=b"")
        body = json.dumps(self.device.routes[path]).encode()
        return HttpResponse(status=200, reason="", headers=(), body=body)


class FakeDevice:
    """The connection of the plugin: fixed answers per target, every request recorded."""

    def __init__(self, routes, clock, credentials=False):
        self.routes = routes
        self.clock = clock
        self.credentials = credentials
        self.requests = []
        self.attempts = []
        self.down = False
        self.status_code = 200
        self.handlers = {}  # write target -> function(query) -> JSON answer
        self.writes = []  # (path, query) of every write request
        self.priorities = []
        self.write_status = 200
        self.write_down = False
        self.sequence = []  # every path asked, in order, reads and writes
        self.onces = []  # the `once` of every write request
        self.read_onces = []  # the `once` of every read request
        self.write_hang = 0  # this many of the next write requests never get an answer
        self.read_hang = None  # the path whose read never gets an answer
        self.write_times = []  # monotonic time of every write request
        self.lock = asyncio.Lock()  # the device serves one transaction at a time

    @contextlib.asynccontextmanager
    async def transaction(self, priority=Priority.SCHEDULED, *, contiguous=False):
        assert priority in (Priority.MANUAL, Priority.CONTROL)
        self.priorities.append(priority)
        self.attempts.append(self.clock.monotonic())
        async with self.lock:
            yield FakeClient(self)


class Rig:
    def __init__(self, routes, settings=None, credentials=False):
        self.clock = FakeClock()
        bus = EventBus()
        self.registry = Registry(default_catalog())
        sources = SourceSelector(self.clock, bus, hold_seconds=60)
        self.states = StateManager(self.clock, bus, observer=sources.observe)
        self.device = FakeDevice(routes, self.clock, credentials)
        self.context = HostContext(
            plugin_id="shelly",
            instance_id="s1",
            settings=settings or {},
            profiles=(),
            kind=PluginKind.DEVICE,
            clock=self.clock,
            bus=bus,
            registry=self.registry,
            states=self.states,
            sources=sources,
            connection=self.device,
            learns_devices=True,
        )
        self.used = []
        real = self.context.use_profile

        def spy(discovery, profile, variant):
            self.used.append((discovery, profile, variant))
            return real(discovery, profile, variant)

        self.context.use_profile = spy
        self.plugin = ShellyIntegration()
        self.task = None

    async def start(self):
        await self.plugin.setup(self.context)
        self.task = asyncio.ensure_future(self.plugin.run())
        await self.clock.advance(0)

    async def stop(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def tick(self, seconds):
        await self.clock.advance(seconds)


def with_components(routes, **components):
    """The routes with extra components in the status (generation 2) or lists (generation 1)."""
    out = {path: json.loads(json.dumps(doc)) for path, doc in routes.items()}
    status = out["/rpc/Shelly.GetStatus"] if "/rpc/Shelly.GetStatus" in out else out["/status"]
    for key, value in components.items():
        status[key.replace("__", ":")] = value
    return out


def install_writes(device, *, roller_arrives=True):
    """Make the device take writes: each write target changes the status the device reports,
    like the real one (a roller only after `arrive()` unless `roller_arrives`)."""
    routes = device.routes
    pending = []
    if "/status" in routes:  # generation 1
        _install_gen1(device, routes["/status"], pending, roller_arrives)
    else:
        _install_gen2(device, routes["/rpc/Shelly.GetStatus"], pending, roller_arrives)
    for verb in ("Open", "Close", "Stop"):
        device.handlers[f"/rpc/Cover.{verb}"] = lambda q: {}
    device.arrive = lambda: [move() for move in pending] and pending.clear()


def _truth(value):
    return str(value).lower() in ("1", "y", "t", "true", "on")


def _install_gen1(device, status, pending, roller_arrives):
    for i in range(len(status.get("relays", []))):
        device.handlers[f"/relay/{i}"] = lambda q, i=i: (
            status["relays"][i].update(ison=q["turn"] == "on") or status["relays"][i]
        )
    for i in range(len(status.get("lights", []))):

        def light(q, i=i):
            if "turn" in q:
                status["lights"][i]["ison"] = q["turn"] == "on"
            if "brightness" in q:
                status["lights"][i]["brightness"] = int(q["brightness"])
            return status["lights"][i]

        device.handlers[f"/light/{i}"] = light
    for i in range(len(status.get("rollers", []))):

        def roller(q, i=i):
            if "roller_pos" not in q:  # open, close, stop: nothing to follow here
                return {"state": "open"}
            move = lambda: status["rollers"][i].update(current_pos=int(q["roller_pos"]))
            move() if roller_arrives else pending.append(move)
            return {"state": "open"}

        device.handlers[f"/roller/{i}"] = roller


def _install_gen2(device, status, pending, roller_arrives):
    device.handlers["/rpc/Switch.Set"] = lambda q: (
        status[f"switch:{q['id']}"].update(output=_truth(q["on"])) or {"was_on": False}
    )

    def light2(q):
        node = status[f"light:{q['id']}"]
        if "on" in q:
            node["output"] = _truth(q["on"])
        if "brightness" in q:
            node["brightness"] = int(q["brightness"])

    device.handlers["/rpc/Light.Set"] = light2

    def cover(q):
        node = status[f"cover:{q['id']}"]
        move = lambda: node.update(current_pos=int(q["pos"]))
        move() if roller_arrives else pending.append(move)

    device.handlers["/rpc/Cover.GoToPosition"] = cover
