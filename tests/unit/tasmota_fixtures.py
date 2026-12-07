"""A simulated Tasmota device: the connection of the plugin with answers per command."""

import asyncio
import contextlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.integrations.tasmota.plugin import TasmotaIntegration
from confluxius.plugin_api import CommunicationError, HttpResponse, PluginKind, Priority
from confluxius.plugins.context import HostContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tasmota"
MAC = "AABBCCDDEEFF"
OTHER_MAC = "112233445566"


def load(name="sonoff_basic_status0"):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeClient:
    def __init__(self, device):
        self.device = device
        self.has_credentials = device.credentials

    async def get(self, path, *, query=None, headers=(), once=False):
        device = self.device
        assert path.split("?")[0] == "/cm", path  # the only target of a Tasmota
        cmnd = (query or {}).get("cmnd") or parse_qs(urlsplit(path).query)["cmnd"][0]
        device.sequence.append(cmnd)
        if cmnd.startswith("Power"):
            device.writes.append(cmnd)
            device.onces.append(once)
            device.write_times.append(device.clock.monotonic())
            if device.write_hang > 0:
                device.write_hang -= 1
                await asyncio.Event().wait()  # until cancelled
            if device.write_down:
                raise CommunicationError("response_timeout")
            if device.write_status != 200:
                return HttpResponse(status=device.write_status, reason="", headers=(), body=b"")
        else:
            device.requests.append(cmnd)
            if device.down:
                raise CommunicationError("response_timeout")
            if device.status_code != 200:
                return HttpResponse(status=device.status_code, reason="", headers=(), body=b"")
        return HttpResponse(status=200, reason="", headers=(), body=device.body(cmnd))


class FakeDevice:
    """The connection of the plugin: the answers come from `doc`, the `Status 0` of the device."""

    def __init__(self, doc, clock, credentials=False):
        self.doc = doc
        self.clock = clock
        self.credentials = credentials
        self.requests = []  # the command of every read
        self.attempts = []
        self.down = False
        self.status_code = 200
        self.writes = []  # the command of every write
        self.priorities = []
        self.write_status = 200
        self.write_down = False
        self.sequence = []  # every command asked, in order, reads and writes
        self.onces = []  # the `once` of every write request
        self.write_hang = 0  # this many of the next write requests never get an answer
        self.write_times = []
        self.overrides = {}  # command -> body bytes that replace the answer
        self.lock = asyncio.Lock()  # the device serves one transaction at a time

    def body(self, cmnd):
        if cmnd in self.overrides:
            return self.overrides[cmnd]
        if cmnd == "Status 0":
            return json.dumps(self.doc).encode()
        if cmnd == "Status 10":
            return json.dumps({"StatusSNS": self.doc["StatusSNS"]}).encode()
        if cmnd == "Status 11":
            return json.dumps({"StatusSTS": self.doc["StatusSTS"]}).encode()
        name, _, state = cmnd.partition(" ")  # `Power1 on`: the device switches and says so
        key = "POWER" + name.removeprefix("Power")
        if key not in self.doc["StatusSTS"]:
            key = "POWER"  # a single relay answers `POWER` to `Power1`
        self.doc["StatusSTS"][key] = state.upper()
        return json.dumps({key: state.upper()}).encode()

    @contextlib.asynccontextmanager
    async def transaction(self, priority=Priority.SCHEDULED, *, contiguous=False):
        assert priority in (Priority.MANUAL, Priority.CONTROL)
        self.priorities.append(priority)
        self.attempts.append(self.clock.monotonic())
        async with self.lock:
            yield FakeClient(self)


class Rig:
    def __init__(self, doc=None, settings=None, credentials=False):
        self.clock = FakeClock()
        bus = EventBus()
        self.registry = Registry(default_catalog())
        sources = SourceSelector(self.clock, bus, hold_seconds=60)
        self.states = StateManager(self.clock, bus, observer=sources.observe)
        self.device = FakeDevice(doc if doc is not None else load(), self.clock, credentials)
        self.context = HostContext(
            plugin_id="tasmota",
            instance_id="t1",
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
        self.plugin = TasmotaIntegration()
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
