"""Devices that fail now and then, seen through the whole running platform: switched off by day and
back again, answering only sometimes, answering garbage, an unplugged USB adapter, a lost network.

Two things hold in every case: no value is ever shown as valid that the device did not have, and
everything comes back by itself."""

import asyncio
import contextlib
import json
import logging
import random
import sqlite3
import sys
from decimal import Decimal

import pytest
from test_eastron_reading import EastronSlave, meter, registers
from test_reading_end_to_end import QuietPlatform, free_port

from confluxius.app import App
from confluxius.core.events import StateChanged
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.mqtt import MqttBroker
from confluxius.simulator.tcp import serve_tcp
from confluxius.status import AppStatus

PATIENCE_SECONDS = 90.0
# address of the input register -> point; the values of each meter are its own
VOLTAGE, POWER, ENERGY = 0, 12, 72
POINTS = {VOLTAGE: "voltage", POWER: "active_power", ENERGY: "energy_import"}


class Meter(EastronSlave):
    """A meter with values no other one has. `pattern` says which of its requests it answers."""

    def __init__(self, unit):
        inputs, holding = meter("sdm120")
        super().__init__(unit, inputs=inputs, holding=holding)
        self.name = f"m{unit}"
        self.had = {address: set() for address in POINTS}  # every value it ever had
        self.pattern = None
        self.set({VOLTAGE: 220 + unit, POWER: 1000 * unit, ENERGY: 100 * unit})

    def set(self, values):
        self.inputs.update(registers(values))
        for address, value in values.items():
            self.had[address].add(Decimal(value))

    async def pace(self, clock):
        if self.pattern is not None and not next(self.pattern):
            return False
        return await super().pace(clock)

    def uid(self, address):
        return entity_uid("eastron", self.name, POINTS[address])


def every(count, answered):
    """Of each `count` requests the first `answered` ones get an answer."""
    while True:
        for number in range(count):
            yield number < answered


def now_and_then(share, seed):
    """Answers by chance, but never misses three in a row: that would block the device a while."""
    chance = random.Random(seed)
    missed = 0
    while True:
        answers = missed == 2 or chance.random() < share
        missed = 0 if answers else missed + 1
        yield answers


class Line:
    """The way to the meters: it can be cut, with everybody on it, and mended."""

    def __init__(self, meters):
        self.meters = meters
        self.port = free_port()
        self.server = None
        self.writers = set()
        self.behind = None

    async def mend(self):
        self.behind = await serve_tcp(self.meters, "127.0.0.1", 0)
        self.server = await asyncio.start_server(self._relay, "127.0.0.1", self.port)

    async def cut(self):
        for server in (self.server, self.behind):
            server.close()
        for writer in list(self.writers):
            writer.close()

    async def _relay(self, reader, writer):
        target = self.behind.sockets[0].getsockname()[1]
        there = await asyncio.open_connection("127.0.0.1", target)
        self.writers |= {writer, there[1]}

        async def pump(source, sink):
            with contextlib.suppress(OSError):
                while data := await source.read(4096):
                    sink.write(data)
                    await sink.drain()
            sink.close()

        await asyncio.gather(pump(reader, there[1]), pump(there[0], writer))
        self.writers -= {writer, there[1]}

    @property
    def resource(self):
        return f"kind: tcp, host: 127.0.0.1, port: {self.port}, adapter: modbus_tcp"


class Adapter:
    """A USB adapter with the meters behind it. Its name stays, the port behind it is a new one
    each time it is plugged in, as with /dev/serial/by-id."""

    def __init__(self, meters, folder):
        self.meters = meters
        self.path = folder / "usb-adapter"
        self.stop = None

    async def mend(self):
        from confluxius.simulator.pty import serve_pty

        port, self.stop = serve_pty(self.meters, baudrate=38400)
        self.path.symlink_to(port)

    async def cut(self):
        self.path.unlink()
        port = self.stop
        port.set()
        await asyncio.sleep(0.3)  # its thread closes the port

    @property
    def resource(self):
        return f"kind: serial, device: '{self.path}', adapter: modbus_rtu, baudrate: 38400"


class Watch:
    """The running platform with a record of every state it ever showed."""

    def __init__(self, app, meters, broker):
        self.app = app
        self.meters = meters
        self.broker = broker
        self.shown = []

    async def record(self):
        events = self.app.bus.subscribe(StateChanged, name="test")
        while True:
            self.shown.append((await events.get()).state)

    def state(self, meter, address=VOLTAGE):
        return self.app.states.get(meter.uid(address))

    def current(self, meter):
        """Whether the platform shows exactly what the meter has now."""
        states = {a: self.state(meter, a) for a in POINTS}
        return all(
            s is not None
            and s.quality is Quality.VALID
            and registers({a: float(s.value)}).items() <= meter.inputs.items()
            for a, s in states.items()
        )

    def lost(self, meter):
        states = [self.state(meter, a) for a in POINTS]
        return all(s is not None and s.quality is Quality.UNAVAILABLE for s in states)

    def exported(self, meter, address=POWER):
        """Value and quality as the export shows them."""
        entity = self.app.registry.entity(meter.uid(address)).entity_id
        found = [p for t, (p, _q) in self.broker.retained.items() if t.endswith(entity)]
        if not found:
            return None
        payload = json.loads(found[0])
        return payload["value"], payload["quality"]

    async def until(self, condition, *args, patience=PATIENCE_SECONDS):
        loop = asyncio.get_running_loop()
        end = loop.time() + patience
        while not condition(*args):
            assert loop.time() < end, [(s.entity_uid, s.quality, s.value) for s in self.shown[-9:]]
            await asyncio.sleep(0.05)

    def qualities(self, meter, address=VOLTAGE):
        """The qualities a value went through, each named once until the next one. A value gets
        old before it is given up, if the failed reads take long enough: that is left out."""
        found = [
            s.quality
            for s in self.shown
            if s.entity_uid == meter.uid(address) and s.quality is not Quality.STALE
        ]
        return [q for i, q in enumerate(found) if i == 0 or found[i - 1] is not q]

    def check(self):
        """No valid value the meter did not have, at any time of the run."""
        for unit in self.meters:
            for address, had in unit.had.items():
                valid = {
                    s.value
                    for s in self.shown
                    if s.entity_uid == unit.uid(address) and s.quality is Quality.VALID
                }
                assert valid and valid <= had, (unit.uid(address), valid - had)


@pytest.fixture
def messages(monkeypatch):
    """The messages of the platform; an outage is told at once instead of after minutes."""
    sent = []

    class Sender:
        def __init__(self, version):
            pass

        async def send(self, target, message):
            sent.append(f"{message.title} {message.body}")

    monkeypatch.setattr("confluxius.app.ChannelSender.for_version", Sender)
    monkeypatch.setattr("confluxius.notification_runtime.MINUTE", 0.02)
    monkeypatch.setattr("confluxius.notification_runtime.STEP_SECONDS", 0.05)
    return sent


def counted(folder, uid):
    """What the statistics counted of a meter reading during the run."""
    (path,) = folder.rglob("confluxius.db")
    with contextlib.closing(sqlite3.connect(path)) as database:
        rows = database.execute("select increase from statistics where entity_uid = ?", (uid,))
        return sum(Decimal(row[0]) for row in rows if row[0] is not None)


def run(tmp_path, way, meters, steps, caplog):
    """The platform with the meters behind `way`; `steps(watch)` disturbs them."""
    platform = QuietPlatform(tmp_path)
    broker, broker_port = MqttBroker(), free_port()
    entries = "".join(
        f"  - {{id: {m.name}, plugin: eastron, profile: sdm120, variant: modbus,"
        " settings: {interval_seconds: 1}, entities: {active_power: {role: pv_production}},"
        f" connection: {{resource: way, address: {m.unit}}}}}\n"
        for m in meters
    )
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        f"web: {{port: {free_port()}}}\n"
        "notifications: {enabled: true, after_minutes: 5, ntfy: {topic: haus},"
        f" devices: [{', '.join(m.name for m in meters)}]}}\n"
        f"resources:\n  - {{id: way, {way.resource}, response_timeout_seconds: 0.2}}\n"
        f"  - {{id: out, kind: mqtt, host: 127.0.0.1, port: {broker_port}, adapter: mqtt,"
        " status_topic: confluxius/status}\n"
        f"integrations:\n{entries}"
        "  - {id: export, plugin: mqtt_export, settings: {payload: json},"
        " connection: {resource: out}}\n",
        encoding="utf-8",
    )

    async def scenario():
        await way.mend()
        await broker.start("127.0.0.1", broker_port)
        app = App(platform)
        watch = Watch(app, meters, broker)
        recorder = asyncio.create_task(watch.record())
        task = asyncio.create_task(app.run())
        try:
            for unit in meters:
                await watch.until(watch.current, unit)
            await steps(watch)
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            recorder.cancel()
            await way.cut()
            await broker.close()
        assert code == 0
        watch.check()

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert not [r for r in caplog.records if r.exc_info or "Traceback" in r.getMessage()]


def test_an_inverter_that_drops_out_by_day_and_comes_back(tmp_path, caplog, messages):
    roof, barn = Meter(1), Meter(2)

    async def steps(watch):
        def solar():
            return AppStatus(watch.app).balance_now().values["pv_production"].watts

        await watch.until(lambda: solar() == 3000)
        for turn in (1, 2):
            roof.faults.silent = True
            await watch.until(watch.lost, roof)
            assert solar() is None  # not the half of what the roof and the barn make
            assert watch.current(barn)
            await watch.until(lambda: watch.exported(roof)[1] == "unavailable")
            await watch.until(lambda t=turn: len(messages) == 2 * t - 1)
            # it went on counting; at its return the counter is ahead by hours
            roof.set({POWER: 1000 + turn, ENERGY: 100 + 20 * turn})
            roof.faults.silent = False
            await watch.until(watch.current, roof)
            await watch.until(lambda t=turn: solar() == 3000 + t)
            await watch.until(lambda t=turn: watch.exported(roof) == (1000 + t, "valid"))
            await watch.until(lambda t=turn: len(messages) == 2 * t)
        valid, gone = Quality.VALID, Quality.UNAVAILABLE
        assert watch.qualities(roof) == [valid, gone, valid, gone, valid]
        assert watch.qualities(barn) == [valid]  # it never noticed

    run(tmp_path, Line([roof, barn]), [roof, barn], steps, caplog)
    # what it made while it was silent is not lost, and nothing is counted twice
    assert counted(tmp_path, roof.uid(ENERGY)) == 40
    assert counted(tmp_path, barn.uid(ENERGY)) == 0


def test_a_device_that_misses_a_request_now_and_then(tmp_path, caplog, messages):
    weak, good = Meter(1), Meter(2)

    async def steps(watch):
        weak.pattern = every(9, 8)
        for power in (1100, 1200, 1300):
            weak.set({POWER: power})
            await watch.until(lambda p=power: watch.state(weak, POWER).value == p)
            assert watch.current(good)
        weak.pattern = None
        await watch.until(watch.current, weak)
        for unit in (weak, good):
            assert watch.qualities(unit) == [Quality.VALID]
        assert messages == []

    run(tmp_path, Line([weak, good]), [weak, good], steps, caplog)


def test_every_point_of_a_weak_device_gets_its_turn(tmp_path, caplog, messages):
    """A run ends at the first missing answer: the next one goes on behind it."""
    weak = Meter(1)

    async def steps(watch):
        weak.pattern = now_and_then(0.5, seed=1)
        for turn in (1, 2, 3):
            weak.set({VOLTAGE: 230 + turn, POWER: 1100 + turn, ENERGY: 100 + turn})
            for address in POINTS:
                await watch.until(
                    lambda a=address: watch.state(weak, a).value == max(weak.had[a]), patience=30
                )

    run(tmp_path, Line([weak]), [weak], steps, caplog)


def test_garbled_and_late_answers_never_become_values(tmp_path, caplog, messages):
    first, second = Meter(1), Meter(2)

    async def steps(watch):
        for late in (0.25, 0.35, 0.5):
            for unit in (first, second):
                unit.faults.late = late  # its answer arrives while the other one is asked
                await asyncio.sleep(1.1)
        first.faults.corrupt = True
        await watch.until(watch.lost, first)
        assert watch.current(second)
        first.faults.corrupt = False
        for unit in (first, second):
            await watch.until(watch.current, unit)

    run(tmp_path, Line([first, second]), [first, second], steps, caplog)


def ways(meters, folder):
    yield "network", Line(meters)
    if sys.platform.startswith("linux"):
        yield "usb", Adapter(meters, folder)


@pytest.mark.parametrize("kind", ["network", "usb"])
def test_a_cut_line_takes_all_devices_down_and_brings_all_back(tmp_path, caplog, messages, kind):
    meters = [Meter(1), Meter(2), Meter(3)]
    way = dict(ways(meters, tmp_path)).get(kind)
    if way is None:
        pytest.skip("needs a pseudo terminal")

    async def steps(watch):
        for turn in (1, 2):
            await way.cut()
            for unit in meters:
                await watch.until(watch.lost, unit)
                unit.set({POWER: 1000 * unit.unit + turn, ENERGY: 100 * unit.unit + turn})
            await way.mend()
            for unit in meters:
                await watch.until(watch.current, unit)
            # one message for the line, not one for each device, and one that all are back
            await watch.until(lambda t=turn: len(messages) >= 2 * t)
        assert len(messages) == 4
        instances = {s.instance_id: s.state.value for s in watch.app.plugins.facts.status()}
        assert instances == dict.fromkeys(["m1", "m2", "m3", "export"], "running")

    run(tmp_path, way, meters, steps, caplog)
