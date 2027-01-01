"""Batteries over Bluetooth with the whole platform: one pretended radio, time in fast motion."""

import asyncio
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from bluetooth_answers import HYSINCERE, POWER_QUEEN
from test_reading_end_to_end import QuietPlatform, free_port

from confluxius.app import App
from confluxius.core.clock import FakeClock
from confluxius.plugin_api import Quality
from confluxius.transports.memory_radio import MemoryDevice, MemoryRadio

INTERVAL = 120
SOC = {35, Decimal("38.1")}  # what the answers say
LOST = "AA:BB:CC:DD:EE:03"
BROKEN, REFUSED = "AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"  # once, then they work again
AWAY = range(20 * 60, 40 * 60)  # when it is out of reach
# the pauses between two tries grow up to ten minutes, and one more round until it is read
BACK_AFTER = 600 + INTERVAL + 60


def config(port):
    batteries = "".join(
        f"  - {{id: akku_{n}, plugin: bluetooth_battery, variant: bluetooth,"
        f" profile: {'hysincere_hy24314b' if n == 5 else 'power_queen_p24100bnn160'},"
        f' connection: {{resource: funk, address: "AA:BB:CC:DD:EE:0{n}"}}}}\n'
        for n in range(1, 6)
    )
    return (
        f"web: {{port: {port}}}\n"
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n  - {id: funk, kind: bluetooth, adapter: ble_bms}\n"
        f"integrations:\n{batteries}"
    )


def soc_of(app):
    """Address of the battery -> quality and value of its state of charge."""
    said = {}
    for n in range(1, 6):
        state = app.states.get(f"bluetooth_battery:akku_{n}:soc")
        said[f"AA:BB:CC:DD:EE:0{n}"] = (state.quality, state.value) if state else None
    return said


def test_five_batteries_for_an_hour(tmp_path, monkeypatch, caplog):
    clock = FakeClock()
    devices = {
        f"AA:BB:CC:DD:EE:0{n}": MemoryDevice(
            f"{'HY24314B' if n == 5 else 'P-24100BNN160'}-000{n}",
            lambda _characteristic, _data, n=n: [HYSINCERE if n == 5 else POWER_QUEEN],
        )
        for n in range(1, 6)
    }
    radio = MemoryRadio(clock, devices)
    monkeypatch.setattr("confluxius.transports.BluetoothTransport", lambda _device: radio)
    platform = QuietPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(config(free_port()), encoding="utf-8")
    seen = {}

    async def pass_time(app, seconds):
        for _ in range(seconds):
            await clock.advance(1)
            await asyncio.sleep(0.001)  # the threads of the database come along
            seen[int(clock.monotonic())] = soc_of(app)

    async def main():
        app = App(platform, clock=clock)
        task = asyncio.create_task(app.run())
        try:
            async with asyncio.timeout(60):
                while not (app.web is not None and app.web.started):
                    await clock.advance(0.1)
                    await asyncio.sleep(0.01)
            start = int(clock.monotonic())
            await pass_time(app, AWAY.start // 2)
            devices[BROKEN].breaks = devices[REFUSED].refusals = 1
            await pass_time(app, AWAY.start - AWAY.start // 2)
            devices[LOST].present = False
            await pass_time(app, len(AWAY))
            devices[LOST].present = True
            await pass_time(app, 3600 - AWAY.stop)
            return start
        finally:
            app.request_stop()
            while not task.done():
                await clock.advance(0.1)
                await asyncio.sleep(0.01)
            assert task.result() == 0

    start = asyncio.run(main())
    asked = {address: len(device.written) for address, device in devices.items()}
    for address in devices.keys() - {LOST}:
        assert 28 <= asked[address] <= 32, asked
    assert 14 <= asked[LOST] <= 24, asked

    # no value is ever made up, and the others never lose theirs
    assert {said[a][1] for said in seen.values() for a in said if said[a]} == {*SOC, None}
    settled = [said for at, said in seen.items() if at >= start + INTERVAL + 30]
    assert all(said[a][0] is Quality.VALID for said in settled for a in said.keys() - {LOST})
    qualities = {at - start: said[LOST][0] for at, said in seen.items() if said[LOST]}
    assert qualities[AWAY.start - 1] is Quality.VALID
    assert qualities[AWAY.stop - 1] is not Quality.VALID
    assert qualities[AWAY.stop + BACK_AFTER] is Quality.VALID
    assert qualities[3599] is Quality.VALID

    # a connection that fails once costs no reading, and the log tells of it without the address
    for name, phase in (("akku_1/main", "answer"), ("akku_2/main", "connect")):
        assert caplog.text.count(f"bluetooth {name}: {phase} failed, attempt 1") == 1
        assert caplog.text.count(f"bluetooth {name}: attempt 2 answered") == 1
        assert f"read {name} failed" not in caplog.text
    assert "read akku_3/main failed: device_not_found" in caplog.text
    assert "AA:BB" not in caplog.text

    assert radio.most == 1
    assert radio.connected == set()
    assert radio.connects == radio.disconnects


HERE = Path(__file__).resolve().parent
# not the path of this process: pytest puts the folder of the plugins on it, and `http` is one
WHERE = (HERE.parents[1] / "src", HERE.parents[1], HERE)
WITHOUT = """
import asyncio, sys
from pathlib import Path
from test_reading_end_to_end import QuietPlatform
from confluxius.app import App

async def main():
    root = Path(sys.argv[1])
    platform = QuietPlatform(root)
    (platform.config_dir / "confluxius.yaml").write_text("web: {port: %s}\\n" % sys.argv[2])
    app = App(platform)
    task = asyncio.create_task(app.run())
    async with asyncio.timeout(60):
        while not (app.web is not None and app.web.started):
            await asyncio.sleep(0.05)
    print("LOADED", sorted({name.split(".")[0] for name in sys.modules} & {"bleak", "dbus_fast"}))
    app.request_stop()
    print("CODE", await task)

asyncio.run(main())
"""


@pytest.mark.skipif(sys.platform != "linux", reason="Bluetooth is for Linux only")
def test_without_bluetooth_nothing_is_loaded(tmp_path):
    done = subprocess.run(
        [sys.executable, "-c", WITHOUT, str(tmp_path), str(free_port())],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env={"PYTHONPATH": ":".join(map(str, WHERE)), "PATH": "/usr/bin:/bin"},
    )
    assert "LOADED []" in done.stdout, done.stderr
    assert "CODE 0" in done.stdout, done.stderr
