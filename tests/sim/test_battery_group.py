"""A battery group with the whole platform: pretended batteries over Bluetooth, a server that takes
the messages, time in fast motion. One more pretended battery stands for the shunt."""

import asyncio
import json
import sqlite3
import struct
from contextlib import closing

import pytest
from bluetooth_answers import POWER_QUEEN
from test_reading_end_to_end import QuietPlatform, free_port

from confluxius.app import App
from confluxius.core.clock import FakeClock
from confluxius.transports.memory_radio import MemoryDevice, MemoryRadio

STEP = 5  # seconds of the pretended clock
SHUNT, OUTSIDE = 8, 9
MINUTE = 60
AUTOMATION = (
    "automations:\n"
    "  - id: abweichung\n    name: Abweichung\n"
    "    trigger: [{value: {entity: %s, equals: warning}}]\n"
    "    action: [{notify: {title: Regel, text: Abweichung}}]\n"
)


def answer(soc, remaining, capacity):
    """The recorded answer with other numbers and its check sum."""
    frame = bytearray(POWER_QUEEN)
    struct.pack_into("<H", frame, 90, soc)
    struct.pack_into("<2H", frame, 62, int(remaining * 100), int(capacity * 100))
    frame[-1] = sum(frame[:-1]) & 0xFF
    return bytes(frame)


async def this_machine(host, _port):
    return host


def uid(number, point="soc"):
    return f"bluetooth_battery:akku_{number}:{point}"


def reported(number, strand=0):
    return {
        "soc": uid(number),
        "remaining": uid(number, "capacity_remaining"),
        "capacity": uid(number, "capacity"),
        "strand": strand,
    }


class Site:
    """The batteries, the platform and the phone."""

    def __init__(self, root, monkeypatch, batteries, *, shunt=None, automation=False):
        self.clock = FakeClock()
        self.devices = {}
        self.messages = []
        self.platform = QuietPlatform(root)
        self.batteries = batteries
        self.shunt = shunt
        self.automation = automation
        for battery in batteries:
            number = int(battery["soc"].split("_")[2].split(":")[0])
            self.charge(number, 68, 68, 100)
        self.charge(OUTSIDE, 50, 50, 100)
        if shunt is not None:
            self.charge(SHUNT, shunt, 1, 100)
        radio = MemoryRadio(
            self.clock, {f"AA:BB:CC:DD:EE:0{n}": d for n, d in self.devices.items()}
        )
        monkeypatch.setattr("confluxius.transports.BluetoothTransport", lambda _device: radio)
        # the platform sends nothing to its own machine; here the phone is there
        monkeypatch.setattr("confluxius.notify_ntfy.check_target", this_machine)

    def charge(self, number, soc, remaining=1, capacity=100):
        device = self.devices.setdefault(number, MemoryDevice(f"P-24100BNN160-000{number}"))
        frame = answer(soc, remaining, capacity)
        device.answer = lambda _characteristic, _data: [frame]

    def configure(self, ntfy_port):
        group = {"batteries": self.batteries, "reference": uid(SHUNT) if self.shunt else ""}
        lines = "".join(
            f"  - {{id: akku_{n}, plugin: bluetooth_battery, variant: bluetooth,"
            f" profile: power_queen_p24100bnn160,"
            f' connection: {{resource: funk, address: "AA:BB:CC:DD:EE:0{n}"}}}}\n'
            for n in self.devices
        )
        text = (
            f"web: {{port: {free_port()}}}\n"
            "plugins: {allow_unverified_profiles: true}\n"
            "notifications: {enabled: true, devices: [],"
            f' ntfy: {{server: "http://127.0.0.1:{ntfy_port}", topic: geheimthema}}}}\n'
            "resources:\n  - {id: funk, kind: bluetooth, adapter: ble_bms}\n"
            f"integrations:\n{lines}"
            f"  - {{id: bank, plugin: battery_group, title: Speicher, settings: {json.dumps(group)}}}\n"
        )
        if self.automation:
            text += AUTOMATION % "text.bank_level"
        (self.platform.config_dir / "confluxius.yaml").write_text(text, encoding="utf-8")

    async def _phone(self, reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        length = next(
            int(line.split(b":")[1])
            for line in head.split(b"\r\n")
            if line.lower().startswith(b"content-length")
        )
        message = json.loads(await reader.readexactly(length))
        self.messages.append((self.clock.monotonic(), message["title"], message["message"]))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
        await writer.drain()
        writer.close()

    def titles(self):
        return [title for _, title, _ in self.messages]

    def value(self, point, number=None):
        state = self.app.states.get(uid(number, point) if number else f"battery_group:bank:{point}")
        return None if state is None or state.value is None else str(state.value)

    async def minutes(self, count):
        for _ in range(int(count * MINUTE / STEP)):
            await self.clock.advance(STEP)
            await asyncio.sleep(0.002)  # the threads and the server come along
        await asyncio.sleep(0.05)

    async def until(self, holds, minutes):
        """The time at which it held first, looked at every ten seconds."""
        for _ in range(minutes * 6):
            if holds():
                return self.clock.monotonic()
            await self.minutes(1 / 6)
        raise AssertionError(f"not within {minutes} minutes")

    async def start(self):
        self.app = App(self.platform, clock=self.clock)
        self.task = asyncio.create_task(self.app.run())
        async with asyncio.timeout(30):
            while not (self.app.web is not None and self.app.web.started):
                await self.clock.advance(0.1)
                await asyncio.sleep(0.01)
        self.app.apply_master({"language": "de"})  # not the language of this machine

    async def stop(self):
        self.app.request_stop()
        while not self.task.done():
            await self.clock.advance(0.1)
            await asyncio.sleep(0.01)
        assert self.task.result() == 0

    def run(self, story):
        async def main():
            server = await asyncio.start_server(self._phone, "127.0.0.1", 0)
            self.configure(server.sockets[0].getsockname()[1])
            async with server:
                await self.start()
                try:
                    await self.until(lambda: self.value("soc") is not None, 10)
                    await story()
                finally:
                    await self.stop()

        asyncio.run(main())


FOUR = [reported(n) for n in range(1, 5)]


@pytest.fixture
def site(tmp_path, monkeypatch):
    return lambda batteries=FOUR, **more: Site(tmp_path, monkeypatch, batteries, **more)


def is_warning(title):
    return "weicht" in title and "etwas" not in title


def test_one_warning_after_half_an_hour(site):
    here = site(shunt=81, automation=True)

    async def story():
        assert (here.value("remaining"), here.value("capacity")) == ("272.00", "400.00")
        assert (here.value("soc"), here.value("deviation")) == ("68.0", "13.0")
        await here.minutes(28)
        assert here.messages == []
        assert here.value("level") == "ok"
        await here.minutes(62)
        assert here.value("level") == "warning"

    here.run(story)
    assert sorted(map(is_warning, here.titles())) == [False, True]
    assert here.titles().count("Regel") == 1  # the automation on the level, once
    body = next(body for _, title, body in here.messages if is_warning(title))
    assert "81" in body and "68" in body

    with closing(sqlite3.connect(here.platform.data_dir / "confluxius.db")) as db:
        kept = db.execute(
            "SELECT count(*) FROM raw_history h JOIN history_entities e ON e.id = h.entity"
            " WHERE e.entity_uid LIKE 'battery_group:bank:%'"
        ).fetchone()[0]
    assert kept > 0


def test_a_battery_that_falls_out_starts_the_wait_anew(site):
    here = site(shunt=81)
    times = {}

    async def story():
        await here.minutes(20)
        here.devices[3].present = False
        await here.until(lambda: here.value("soc") is None, 6)
        await here.minutes(20)
        assert here.messages == []
        here.devices[3].present = True
        times["back"] = await here.until(lambda: here.value("soc") is not None, 15)
        await here.until(lambda: here.messages, 35)

    here.run(story)
    assert len(here.messages) == 1
    assert is_warning(here.titles()[0])
    assert 30 * MINUTE - 10 <= here.messages[0][0] - times["back"] <= 33 * MINUTE


def test_a_battery_outside_the_group_changes_nothing(site):
    here = site(shunt=68)

    async def story():
        before = [here.value(p) for p in ("soc", "remaining", "capacity", "deviation", "level")]
        here.charge(OUTSIDE, 3, 3)
        await here.minutes(40)
        assert here.value("soc", OUTSIDE) == "3"
        after = [here.value(p) for p in ("soc", "remaining", "capacity", "deviation", "level")]
        assert before == after

    here.run(story)
    assert here.messages == []


def test_a_restart_repeats_nothing(site):
    here = site(shunt=81, automation=True)

    async def story():
        await here.minutes(35)
        assert len(here.messages) == 2  # the warning and the automation
        await here.stop()
        await here.start()
        await here.minutes(45)
        assert here.value("level") == "warning"
        assert len(here.messages) == 2
        here.charge(SHUNT, 69)
        await here.minutes(60)
        assert here.value("level") == "ok"

    here.run(story)
    assert len(here.messages) == 3
    assert not is_warning(here.titles()[2])


def test_swinging_around_the_hint_says_nothing(site):
    here = site(shunt=74)

    async def story():
        for reading in (72, 74) * 6:
            here.charge(SHUNT, reading)
            await here.minutes(10)
        assert here.value("level") == "ok"

    here.run(story)
    assert here.messages == []


def test_a_hint_becomes_one_warning(site):
    here = site(shunt=74)

    async def story():
        await here.minutes(40)
        assert here.value("level") == "hint"
        assert len(here.messages) == 1
        here.charge(SHUNT, 80)
        await here.minutes(28)
        assert len(here.messages) == 1
        await here.minutes(40)

    here.run(story)
    assert [is_warning(title) for title in here.titles()] == [False, True]


def test_two_strands_of_two(site):
    here = site([reported(1, 1), reported(2, 1), reported(3, 2), reported(4, 2)])
    for number, charge in ((1, 40), (2, 60), (3, 40), (4, 60)):
        here.charge(number, charge, charge)

    async def story():
        assert (here.value("remaining"), here.value("capacity")) == ("80.00", "200.00")
        assert here.value("soc") == "40.0"

    here.run(story)


def test_a_typed_capacity(site):
    typed = {"soc": uid(1), "remaining": "", "capacity": "", "capacity_ah": 200, "strand": 0}
    here = site([typed])
    here.charge(1, 50, 1, 1)

    async def story():
        assert (here.value("remaining"), here.value("capacity")) == ("100.00", "200.00")

    here.run(story)
