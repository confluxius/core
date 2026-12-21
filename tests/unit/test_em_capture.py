"""The capture tool for SMA Energy Meter packets: serials are replaced, nothing is sent."""

import asyncio
import sys
from pathlib import Path

from confluxius.integrations.sma_energy_meter.protocol import parse
from tools.sma import em_capture

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "src/confluxius/integrations/sma_energy_meter/tests"),
)
from packets import build_packet


class FakeTransport:
    def __init__(self, datagrams):
        self._datagrams = list(datagrams)
        self.opened = self.closed = False

    async def open(self):
        self.opened = True

    async def receive(self, timeout):
        if self._datagrams:
            return self._datagrams.pop(0)
        await asyncio.sleep(timeout)
        return None

    async def close(self, timeout):
        self.closed = True
        return True


def test_capture_replaces_serials(tmp_path):
    first, second = 1234567890, 1987654321
    inverter = build_packet(first, {(1, 4): 1}, protocol=0x6065)
    datagrams = [
        build_packet(first, {(1, 4): 32050}),
        build_packet(second, {(1, 4): 100}),
        inverter,
        b"garbage",
        build_packet(first, {(1, 4): 32060}),
    ]
    transport = FakeTransport(datagrams)
    out = tmp_path / "capture.txt"
    packets, meters = asyncio.run(em_capture.capture(transport, 0.05, out))
    assert (packets, meters) == (3, 2)
    assert transport.opened and transport.closed
    lines = out.read_text().splitlines()
    assert len(lines) == 3
    serials = [parse(bytes.fromhex(line)).serial for line in lines]
    assert serials == [1900000001, 1900000002, 1900000001]
    text = out.read_text()
    for original in (first, second):
        assert original.to_bytes(4, "big").hex() not in text
    assert bytes.fromhex(lines[0])[24:] == datagrams[0][24:]


def test_capture_without_packets_writes_an_empty_file(tmp_path):
    out = tmp_path / "capture.txt"
    assert asyncio.run(em_capture.capture(FakeTransport([]), 0.05, out)) == (0, 0)
    assert out.read_text() == ""


def test_main_reports_when_the_port_cannot_be_opened(tmp_path, capsys, monkeypatch):
    class Broken(FakeTransport):
        async def open(self):
            raise OSError(98, "")

    monkeypatch.setattr(em_capture, "MulticastTransport", lambda *a, **k: Broken([]))
    assert em_capture.main(["--seconds", "1", str(tmp_path / "x.txt")]) == 1
    assert "98" in capsys.readouterr().err
