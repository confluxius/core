"""The Fronius plugin against a fake connection and the real context of the host: the order and
spacing of its requests, and what it does when the plant answers differently."""

import asyncio
import contextlib
import itertools
import json
import logging

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.integrations.fronius.plugin import FLOW, INVERTERS, LOGGER, Fronius
from confluxius.plugin_api import CommunicationError, PluginError, PluginKind, Quality
from confluxius.plugin_api.http import HttpResponse
from confluxius.plugins.context import HostContext


def answer(body, code=0):
    return {"Head": {"Status": {"Code": code}}, "Body": body}


def flow(inverters=("1",)):
    site = {"Mode": "meter", "P_PV": 900.0, "P_Grid": -500.0, "P_Load": -400.0, "P_Akku": None}
    return answer({"Data": {"Site": site, "Inverters": {n: {"DT": 102} for n in inverters}}})


def info(numbers=("1",)):
    return answer(
        {"Data": {n: {"DT": 102, "UniqueID": f"id{n}", "StatusCode": 7} for n in numbers}}
    )


def logger():
    return answer({"LoggerInfo": {"SWVersion": "3.14.1-10"}})


class Plant:
    """The connection of the plugin: an answer per path, every request with its time."""

    def __init__(self, clock):
        self.clock = clock
        self.answers = {FLOW: flow(), INVERTERS: info(), LOGGER: logger()}
        self.failures = {}  # path -> (status, body) or a communication code
        self.requests = []
        self.has_credentials = False

    @contextlib.asynccontextmanager
    async def transaction(self, priority=None, *, contiguous=False):
        yield self

    async def get(self, path, *, query=None, headers=(), once=False):
        self.requests.append((self.clock.monotonic(), path))
        failure = self.failures.get(path)
        if isinstance(failure, str):
            raise CommunicationError(failure)
        status, body = failure or (200, json.dumps(self.answers[path]).encode())
        return HttpResponse(status=status, reason="", headers=(), body=body)


class Rig:
    def __init__(self, settings=None):
        self.clock = FakeClock()
        bus = EventBus()
        self.registry = Registry(default_catalog())
        sources = SourceSelector(self.clock, bus, hold_seconds=60)
        self.states = StateManager(self.clock, bus, observer=sources.observe)
        self.device = Plant(self.clock)
        self.context = HostContext(
            plugin_id="fronius",
            instance_id="dach",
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
        self.plugin = Fronius()

    async def start(self):
        await self.plugin.setup(self.context)
        self.task = asyncio.ensure_future(self.plugin.run())
        await self.clock.advance(0)

    async def stop(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def seconds(self, count):
        for _ in range(count):
            await self.clock.advance(1)

    def state(self, point):
        return self.states.get(entity_uid("fronius", "dach", point))

    def times(self, path):
        start = self.device.requests[0][0]
        return [at - start for at, asked in self.device.requests if asked == path]


def run(scenario, settings=None, prepare=None):
    async def whole():
        rig = Rig(settings)
        if prepare:
            prepare(rig.device)
        await rig.start()
        try:
            await scenario(rig)
        finally:
            await rig.stop()

    asyncio.run(whole())


def test_the_power_flow_first_then_the_infos_four_seconds_apart():
    async def scenario(rig):
        assert rig.state("pv_power").value == 900
        assert rig.state("grid_power").value == -500
        assert rig.state("inverter_1_serial") is None
        await rig.seconds(320)
        assert [path for _, path in rig.device.requests[:4]] == [FLOW, INVERTERS, LOGGER, FLOW]
        stamps = [at for at, _ in rig.device.requests]
        assert min(b - a for a, b in itertools.pairwise(stamps)) >= 4
        assert rig.times(FLOW)[:3] == [0, 15, 30]
        assert len(rig.times(INVERTERS)) == 2  # again after five minutes
        assert rig.state("inverter_1_serial").value == "id1"
        assert rig.plugin.describe() == {
            "last_error": None,
            "model": "Fronius Primo 8.2-1",
            "firmware": "3.14.1-10",
        }

    run(scenario)


def test_the_shortest_interval_still_keeps_the_four_seconds():
    async def scenario(rig):
        await rig.seconds(30)
        assert rig.times(FLOW)[:3] == [0, 12, 22]

    run(scenario, {"interval_seconds": 10})


@pytest.mark.parametrize("failure", [(500, b""), (200, json.dumps(answer({}, 255)).encode())])
def test_a_logger_that_does_not_tell_is_no_failure(failure):
    def prepare(device):
        device.failures[LOGGER] = failure

    async def scenario(rig):
        await rig.seconds(20)
        assert rig.plugin.describe()["last_error"] is None
        assert rig.plugin.describe()["firmware"] == ""
        assert rig.state("inverter_1_serial").value == "id1"

    run(scenario, prepare=prepare)


def test_a_vanished_inverter_keeps_its_points_as_unavailable():
    def prepare(device):
        device.answers[FLOW] = flow(("1", "2"))
        device.answers[INVERTERS] = info(("1", "2"))

    async def scenario(rig):
        await rig.seconds(20)
        assert rig.state("inverter_2_serial").value == "id2"
        rig.device.answers[FLOW] = flow()
        rig.device.answers[INVERTERS] = info()
        await rig.seconds(320)
        assert rig.state("inverter_2_serial").quality is Quality.UNAVAILABLE
        assert rig.state("inverter_1_serial").quality is Quality.VALID
        records = {r.description.point: r for r in rig.registry.entities()}
        assert not records["inverter_2_serial"].orphaned

    run(scenario, prepare=prepare)


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ((404, b"Solar API disabled by customer config"), "solar_api_disabled"),
        ((404, b"<h1>Not Found</h1>"), "device_exception"),
        ((200, b"<html></html>"), "frame_error"),
        ("response_timeout", "response_timeout"),
    ],
)
def test_a_failing_plant_is_told_and_logged_once(failure, code, caplog):
    caplog.set_level(logging.INFO)

    def prepare(device):
        device.failures[FLOW] = failure

    async def scenario(rig):
        await rig.seconds(70)
        assert rig.plugin.describe()["last_error"] == code
        assert rig.registry.entities() == []
        del rig.device.failures[FLOW]
        await rig.seconds(20)
        assert rig.plugin.describe()["last_error"] is None
        assert rig.state("pv_power").value == 900

    run(scenario, prepare=prepare)
    assert sum(f"fronius_read_failed {code}" in message for message in caplog.messages) == 1


def test_a_failing_inverter_info_is_logged_once_and_not_asked_every_round(caplog):
    caplog.set_level(logging.INFO)

    def prepare(device):
        device.failures[INVERTERS] = (500, b"")

    async def scenario(rig):
        await rig.seconds(160)
        assert len(rig.times(INVERTERS)) == 3  # a minute between the tries
        assert len(rig.times(FLOW)) >= 9  # the values keep coming
        assert rig.plugin.describe()["last_error"] is None
        del rig.device.failures[INVERTERS]
        await rig.seconds(90)
        assert rig.state("inverter_1_serial").value == "id1"

    run(scenario, prepare=prepare)
    assert sum("fronius_info_failed device_exception" in m for m in caplog.messages) == 1


def test_a_failure_after_the_power_flow_is_logged_once(caplog):
    caplog.set_level(logging.INFO)

    async def scenario(rig):
        def broken(*args, **kwargs):
            raise PluginError("processing_failed")

        rig.context.evaluate = broken
        await rig.seconds(70)
        assert rig.plugin.describe()["last_error"] == "processing_failed"

    run(scenario)
    assert sum("fronius_read_failed processing_failed" in m for m in caplog.messages) == 1
