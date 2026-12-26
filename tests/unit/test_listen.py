"""Passive listening: tries the usual serial settings, reads only, never writes."""

import asyncio
import json
from pathlib import Path

import pytest

import confluxius.__main__ as cli
import confluxius.listen as listen_module
from confluxius.core.clock import FakeClock
from confluxius.integrations.meter.detect import Detector, detect
from confluxius.listen import PROBE_ORDER, ListenError, SerialSettings, listen
from confluxius.platform.ports import SerialPort

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "meter"
START = bytes.fromhex("1b1b1b1b01010101")
SML = START + (FIXTURES / "sml_basic.bin").read_bytes().split(START)[1]
D0 = b"/ISK5MT174-0001\r\n\r\n1-0:1.8.0*255(001234.5*kWh)\r\n1-0:16.7.0*255(000123*W)\r\n!\r\n"


def run(coro):
    return asyncio.run(coro)


def test_detect_sml():
    found = detect(b"\x00\x01garbage" + SML)
    assert found is not None and found.format == "sml"


def test_detect_d0():
    found = detect(D0)
    assert found is not None and found.format == "d0"
    assert found.manufacturer


def test_detect_nothing():
    assert detect(b"") is None
    assert detect(b"\xff\x00random bytes /") is None
    assert detect(SML[: len(SML) // 2]) is None


def test_detect_forced_format():
    assert detect(SML, "d0") is None
    assert detect(D0, "sml") is None
    assert detect(D0, "d0") is not None


class SteppingClock(FakeClock):
    """Nobody else advances time in these tests, so a sleep moves it forward itself."""

    async def sleep(self, seconds):
        await self.advance(seconds)


class Rig:
    """One fake transport per tried setting; `data` maps a setting to the bytes it delivers."""

    def __init__(self, clock, data, open_error=None):
        self.clock = clock
        self.data = data
        self.open_error = open_error
        self.created = []
        self.closed = 0

    def factory(self, device, settings):
        self.created.append((device, settings))
        return FakeTransport(self, self.data.get(settings, b""))


class FakeTransport:
    def __init__(self, rig, data):
        self.rig = rig
        self.data = data

    async def open(self):
        if self.rig.open_error is not None:
            raise self.rig.open_error

    async def close(self, timeout):
        self.rig.closed += 1
        return True

    async def write(self, data):
        raise AssertionError("listening must never write")

    async def read_some(self, timeout):
        if self.data:
            data, self.data = self.data, b""
            return data
        await self.rig.clock.advance(timeout)
        return b""


S_9600_8N1, S_9600_7E1 = PROBE_ORDER[0], PROBE_ORDER[1]


def test_probe_order():
    assert PROBE_ORDER == (
        SerialSettings(9600, 8, "N", 1),
        SerialSettings(9600, 7, "E", 1),
        SerialSettings(2400, 8, "N", 1),
        SerialSettings(4800, 7, "E", 1),
        SerialSettings(19200, 8, "N", 1),
        SerialSettings(300, 7, "E", 1),
    )


def test_finds_sml_at_9600_8n1():
    clock = SteppingClock()
    rig = Rig(clock, {S_9600_8N1: SML})
    result = run(listen("/dev/ttyUSB0", clock=clock, transport_factory=rig.factory))
    found = result["found"]
    assert (found["baudrate"], found["bytesize"], found["parity"], found["stopbits"]) == (
        9600,
        8,
        "N",
        1,
    )
    assert found["format"] == "sml"
    assert found["server_id"]
    assert result["device"] == "/dev/ttyUSB0"
    assert result["tried"] == [
        {"baudrate": 9600, "bytesize": 8, "parity": "N", "stopbits": 1, "outcome": "found"}
    ]
    assert len(rig.created) == 1 and rig.closed == 1


def test_finds_d0_at_9600_7e1():
    clock = SteppingClock()
    rig = Rig(clock, {S_9600_8N1: b"\xfe\x80\x00\xff" * 40, S_9600_7E1: D0})
    result = run(listen("COM3", clock=clock, transport_factory=rig.factory))
    assert result["found"]["format"] == "d0"
    assert result["found"]["parity"] == "E" and result["found"]["bytesize"] == 7
    assert [t["outcome"] for t in result["tried"]] == ["no_telegram", "found"]
    assert rig.closed == 2


def test_nothing_found():
    clock = SteppingClock()
    rig = Rig(clock, {PROBE_ORDER[2]: b"junk"})
    result = run(listen("COM3", clock=clock, seconds=2.0, transport_factory=rig.factory))
    assert result["found"] is None
    assert [t["outcome"] for t in result["tried"]] == [
        "no_data",
        "no_data",
        "no_telegram",
        "no_data",
        "no_data",
        "no_data",
    ]
    assert len(rig.created) == len(PROBE_ORDER)
    assert rig.closed == len(PROBE_ORDER)


def test_each_setting_is_read_for_the_given_seconds():
    clock = SteppingClock()
    rig = Rig(clock, {})
    start = clock.monotonic()
    run(listen("COM3", clock=clock, seconds=3.0, transport_factory=rig.factory))
    assert clock.monotonic() - start == pytest.approx(3.0 * len(PROBE_ORDER))


def test_never_writes():
    clock = SteppingClock()
    rig = Rig(clock, {S_9600_7E1: D0})
    assert run(listen("COM3", clock=clock, transport_factory=rig.factory))["found"]


def test_cannot_open():
    clock = SteppingClock()
    rig = Rig(clock, {}, open_error=OSError(13))
    with pytest.raises(ListenError) as raised:
        run(listen("COM3", clock=clock, transport_factory=rig.factory))
    assert raised.value.code == "resource_unavailable"


def test_a_port_without_permission_says_so(monkeypatch):
    monkeypatch.setattr("confluxius.listen.port_denied", lambda device: device == "COM3")
    clock = SteppingClock()
    rig = Rig(clock, {}, open_error=OSError(13))
    with pytest.raises(ListenError) as raised:
        run(listen("COM3", clock=clock, transport_factory=rig.factory))
    assert raised.value.code == "port_denied"


def test_refuses_configured_port():
    clock = SteppingClock()
    rig = Rig(clock, {S_9600_8N1: SML})
    with pytest.raises(ListenError) as raised:
        run(
            listen(
                "/dev/serial/by-id/x",
                clock=clock,
                configured={"/dev/serial/by-id/x": "zaehler"},
                transport_factory=rig.factory,
            )
        )
    assert raised.value.code == "port_configured"
    assert rig.created == []


def test_refuses_configured_port_through_its_resolved_path(monkeypatch):
    port = SerialPort("/dev/serial/by-id/x", "/dev/ttyUSB0", None, None, None, None, "resource:z")
    monkeypatch.setattr(listen_module, "list_system_ports", lambda configured: [port])
    clock = SteppingClock()
    rig = Rig(clock, {})
    with pytest.raises(ListenError) as raised:
        run(
            listen(
                "/dev/ttyUSB0",
                clock=clock,
                configured={"/dev/serial/by-id/x": "z"},
                transport_factory=rig.factory,
            )
        )
    assert raised.value.code == "port_configured"


class OpenCancelled:
    closed = 0

    async def open(self):
        raise asyncio.CancelledError

    async def close(self, timeout):
        type(self).closed += 1
        return True


def test_cancelled_open_still_closes(monkeypatch):
    clock = SteppingClock()
    monkeypatch.setattr(OpenCancelled, "closed", 0)
    with pytest.raises(asyncio.CancelledError):
        run(listen("COM3", clock=clock, transport_factory=lambda d, s: OpenCancelled()))
    assert OpenCancelled.closed == 1


def test_failed_open_closes():
    clock = SteppingClock()
    rig = Rig(clock, {}, open_error=OSError(13))
    with pytest.raises(ListenError):
        run(listen("COM3", clock=clock, transport_factory=rig.factory))
    assert rig.closed == 1


def test_read_error_after_bytes_stops_probing():
    clock = SteppingClock()

    class Failing(FakeTransport):
        async def read_some(self, timeout):
            if self.data:
                data, self.data = self.data, b""
                return data
            raise OSError(5)

    rig = Rig(clock, {S_9600_8N1: b"\x00\x01"})
    rig.factory = lambda device, settings: (
        rig.created.append((device, settings)) or Failing(rig, rig.data.get(settings, b""))
    )
    result = run(listen("COM3", clock=clock, transport_factory=rig.factory))
    assert result["found"] is None
    assert [t["outcome"] for t in result["tried"]] == ["read_error"]
    assert len(rig.created) == 1 and rig.closed == 1


class SleepingClock(FakeClock):
    """Sleeping moves time, so a test without a second task can run it."""

    async def sleep(self, seconds):
        self._mono += seconds


def test_instant_empty_reads_do_not_spin():
    clock = SleepingClock()
    reads = []

    class Instant(FakeTransport):
        async def read_some(self, timeout):
            reads.append(timeout)
            return b""

    rig = Rig(clock, {})
    rig.factory = lambda device, settings: Instant(rig, b"")
    result = run(
        listen(
            "COM3",
            clock=clock,
            seconds=1.0,
            settings=PROBE_ORDER[:1],
            transport_factory=rig.factory,
        )
    )
    assert result["tried"][0]["outcome"] == "no_data"
    assert len(reads) <= 25


class TickingClock(FakeClock):
    """Time moves a microsecond with every look; sleeping moves it by the given seconds."""

    def monotonic(self):
        self._mono += 1e-6
        return self._mono

    async def sleep(self, seconds):
        self._mono += seconds


def test_instant_empty_reads_do_not_spin_with_a_fine_clock():
    clock = TickingClock()
    reads = []

    class Instant(FakeTransport):
        async def read_some(self, timeout):
            reads.append(timeout)
            return b""

    rig = Rig(clock, {})
    rig.factory = lambda device, settings: Instant(rig, b"")
    run(
        listen(
            "COM3",
            clock=clock,
            seconds=1.0,
            settings=PROBE_ORDER[:1],
            transport_factory=rig.factory,
        )
    )
    assert len(reads) <= 25


def test_detect_recovers_from_a_false_d0_ident():
    noise = b"\x00\x01 noise /ABC1 not a meter\r\n" + b"\xaa" * 50
    assert detect(noise + SML) is not None
    detector = Detector()
    assert detector.feed(noise) is None
    found = detector.feed(SML)
    assert found is not None and found.format == "sml"
    split = Detector()
    assert split.feed(noise + SML[:3]) is None
    assert split.feed(SML[3:]) is not None


def test_cli_read_error_exits_2(monkeypatch, capsys):
    async def fake(device, **kwargs):
        return {"device": device, "found": None, "tried": [{"outcome": "read_error"}]}

    monkeypatch.setattr(cli, "listen", fake)
    assert cli.main(["--listen", "COM3"]) == 2
    assert json.loads(capsys.readouterr().out)["tried"][0]["outcome"] == "read_error"


def test_cli_found_exits_0(monkeypatch, capsys):
    async def fake(device, **kwargs):
        return {"device": device, "found": {"format": "sml"}, "tried": []}

    monkeypatch.setattr(cli, "listen", fake)
    assert cli.main(["--listen", "COM3"]) == 0
    assert json.loads(capsys.readouterr().out)["found"] == {"format": "sml"}


def test_cli_nothing_found_exits_2_with_json(monkeypatch, capsys):
    async def fake(device, **kwargs):
        return {"device": device, "found": None, "tried": []}

    monkeypatch.setattr(cli, "listen", fake)
    assert cli.main(["--listen", "COM3"]) == 2
    assert json.loads(capsys.readouterr().out)["found"] is None


def _fake_platform(monkeypatch, config_dir):
    class Platform:
        pass

    platform = Platform()
    platform.config_dir = config_dir
    platform.data_dir = config_dir / "data"  # no configuration versions there
    monkeypatch.setattr(cli, "detect_platform", lambda: platform)


def test_cli_uses_the_default_config_file(tmp_path, monkeypatch):
    (tmp_path / "confluxius.yaml").write_text(
        "resources:\n  - {id: zaehler, kind: serial_stream, device: COM7, adapter: sml}\n",
        encoding="utf-8",
    )
    _fake_platform(monkeypatch, tmp_path)
    seen = {}

    async def fake(device, **kwargs):
        seen.update(kwargs)
        return {"device": device, "found": None, "tried": []}

    monkeypatch.setattr(cli, "listen", fake)
    cli.main(["--listen", "COM3"])
    assert seen["configured"] == {"COM7": "zaehler"}
    ports = []
    monkeypatch.setattr(cli, "list_system_ports", lambda configured: ports.append(configured) or [])
    assert cli.main(["--list-ports"]) == 0
    assert ports == [{"COM7": "zaehler"}]


def test_cli_missing_default_config_is_an_empty_map(tmp_path, monkeypatch):
    _fake_platform(monkeypatch, tmp_path)
    seen = {}

    async def fake(device, **kwargs):
        seen.update(kwargs)
        return {"device": device, "found": None, "tried": []}

    monkeypatch.setattr(cli, "listen", fake)
    cli.main(["--listen", "COM3"])
    assert seen["configured"] == {}


def test_cli_invalid_default_config_exits_1(tmp_path, monkeypatch, capsys):
    (tmp_path / "confluxius.yaml").write_text(
        "resources:\n  - {id: a, kind: serial}\n", encoding="utf-8"
    )
    _fake_platform(monkeypatch, tmp_path)

    async def fake(device, **kwargs):
        raise AssertionError("must not listen")

    monkeypatch.setattr(cli, "listen", fake)
    assert cli.main(["--listen", "COM3"]) == 1
    assert capsys.readouterr().out == ""


def test_cli_passes_seconds_and_configured_devices(tmp_path, monkeypatch):
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        "resources:\n  - {id: zaehler, kind: serial_stream, device: COM7, adapter: sml}\n",
        encoding="utf-8",
    )
    seen = {}

    async def fake(device, **kwargs):
        seen.update(kwargs)
        return {"device": device, "found": None, "tried": []}

    monkeypatch.setattr(cli, "listen", fake)
    cli.main(["--listen", "COM3", "--listen-seconds", "1.5", "--config", str(config)])
    assert seen["seconds"] == 1.5
    assert seen["configured"] == {"COM7": "zaehler"}


def test_cli_configured_port_exits_1(monkeypatch, capsys):
    async def fake(device, **kwargs):
        raise ListenError("port_configured")

    monkeypatch.setattr(cli, "listen", fake)
    assert cli.main(["--listen", "COM3"]) == 1
    assert json.loads(capsys.readouterr().out) == {"device": "COM3", "error": "port_configured"}


def test_cli_cannot_open_exits_2(monkeypatch, capsys):
    async def fake(device, **kwargs):
        raise ListenError("resource_unavailable")

    monkeypatch.setattr(cli, "listen", fake)
    assert cli.main(["--listen", "COM3"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "resource_unavailable"
