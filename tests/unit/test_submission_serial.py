"""The serial capture listens only, and keeps raw telegrams without the meter number."""

import asyncio
from pathlib import Path

import pytest

from confluxius.integrations.meter.sml import SmlFramer, parse_sml
from confluxius.listen import ListenError
from confluxius.submission.capture_serial import capture_serial
from confluxius.submission.link import CaptureError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "meter"


class Time:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class Port:
    """Delivers its chunks, then nothing. Writing to it is a failure of the test."""

    def __init__(self, time: Time, chunks) -> None:
        self.time, self.chunks, self.opened = time, list(chunks), False

    async def open(self) -> None:
        self.opened = True

    async def close(self, timeout: float) -> bool:
        return True

    async def read_some(self, timeout: float) -> bytes:
        if self.chunks:
            self.time.now += 0.1
            return self.chunks.pop(0)
        self.time.now += timeout
        return b""

    async def write(self, data: bytes) -> None:
        raise AssertionError("a serial capture never writes")


def _capture(chunks_per_setting, **options):
    time, ports = Time(), []

    def factory(device, settings):
        index = len(ports)
        chunks = chunks_per_setting[index] if index < len(chunks_per_setting) else []
        ports.append(Port(time, chunks))
        return ports[-1]

    result = asyncio.run(capture_serial("COM9", clock=time, transport_factory=factory, **options))
    return result, ports, time


def _chunks(data: bytes, size: int = 64):
    return [data[i : i + size] for i in range(0, len(data), size)]


def test_sml_telegrams_are_kept_and_the_search_ends():
    raw = (FIXTURES / "sml_basic.bin").read_bytes() * 5
    (data, state, replaced), ports, _ = _capture([_chunks(raw)])
    (capture,) = data["captures"]
    assert (capture["format"], capture["baudrate"], state) == ("sml", 9600, "checked")
    frames = SmlFramer().feed(bytes.fromhex(capture["hex"]))
    assert 1 <= len(frames) <= 3
    assert parse_sml(frames[0]).server_id[4:10] == "585858"  # "XXX"
    assert len(ports) == 1 and replaced


def test_d0_telegrams_lose_the_meter_number():
    raw = (FIXTURES / "d0_basic.txt").read_bytes()
    (data, state, _), ports, _ = _capture([[], _chunks(raw)])
    (capture,) = data["captures"]
    stored = bytes.fromhex(capture["hex"])
    assert (capture["format"], capture["bytesize"], state) == ("d0", 7, "checked")
    assert b"TEST0001" not in stored and b"1.8.0" in stored
    assert len(ports) == 2


def test_unknown_data_is_kept_in_part_and_marked_unchecked():
    noise = [b"\x55" * 1000] * 10
    (data, state, replaced), ports, time = _capture([noise] * 6, seconds=60.0)
    assert state == "unchecked" and replaced == []
    assert len(data["captures"]) == 6
    assert all(c["format"] is None and len(c["hex"]) <= 2 * 4096 for c in data["captures"])
    assert time.now <= 61.0 and len(ports) == 6


def test_silence_is_no_answer():
    with pytest.raises(CaptureError) as error:
        _capture([])
    assert error.value.code == "no_answer"


def test_a_port_the_configuration_uses_is_refused_before_it_is_opened():
    opened = []

    def factory(device, settings):
        opened.append(device)
        raise AssertionError("must not be built")

    with pytest.raises(ListenError) as error:
        asyncio.run(
            capture_serial(
                "COM9", clock=Time(), configured={"COM9": "bus1"}, transport_factory=factory
            )
        )
    assert error.value.code == "port_configured" and opened == []
