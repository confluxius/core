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


class TimedPort(Port):
    """Delivers each chunk after its delay, in seconds from the read before."""

    async def read_some(self, timeout: float) -> bytes:
        if self.chunks:
            delay, chunk = self.chunks.pop(0)
            self.time.now += delay
            return chunk
        self.time.now += timeout
        return b""


def _timed(chunks, **options):
    from confluxius.listen import SerialSettings

    time = Time()

    def factory(device, settings):
        return TimedPort(time, chunks)

    setting = SerialSettings(9600, 8, "N", 1)
    return asyncio.run(
        capture_serial(
            "COM9",
            clock=time,
            transport_factory=factory,
            settings=(setting,),
            seconds=5.0,
            timed=True,
            **options,
        )
    )


REQUEST = bytes.fromhex("01030000000ac5cd")
ANSWER = bytes.fromhex("010314") + bytes(range(20)) + bytes.fromhex("aabb")


def test_a_timed_capture_cuts_the_bytes_at_pauses_and_keeps_their_times():
    chunks = [(0.5, REQUEST), (0.1, ANSWER[:20]), (0.001, ANSWER[20:]), (1.0, REQUEST)]
    (data, state, replaced) = _timed(chunks)
    (capture,) = data["captures"]
    assert state == "unchecked" and replaced == [] and "hex" not in capture
    assert capture["pieces"] == [
        "0.500: " + REQUEST.hex(" "),
        "0.600: " + ANSWER.hex(" "),
        "1.601: " + REQUEST.hex(" "),
    ]
    assert "suspect" not in capture


def test_a_timed_capture_keeps_more_than_the_first_four_kilobytes():
    chunks = [(0.1, bytes([n % 250 + 1]) * 1000) for n in range(20)]
    (data, _, _) = _timed(chunks)
    pieces = data["captures"][0]["pieces"]
    assert sum(len(piece.split(": ")[1].split()) for piece in pieces) == 20000


@pytest.mark.parametrize("byte,suspect", [(0x00, "zero_bytes"), (0xFF, "ff_bytes")])
def test_a_capture_of_mostly_one_byte_value_hints_at_wrong_settings(byte, suspect):
    (data, _, _) = _timed([(0.1, bytes([byte]) * 60 + REQUEST)])
    assert data["captures"][0]["suspect"] == suspect


def test_the_view_shows_the_pieces_with_their_times():
    from confluxius.submission.view import _capture_lines

    chunks = [(0.1, bytes(60) + REQUEST)]
    (capture,) = _timed(chunks)[0]["captures"]
    lines = _capture_lines(capture)
    assert "1 pieces, looks like wrong line settings (zero_bytes)" in lines[0]
    assert lines[1].startswith("    0.100: 00 00")


class CountingPort(TimedPort):
    """Counts line errors like a Linux driver: `errors` more after every read."""

    def __init__(self, time, chunks, errors) -> None:
        super().__init__(time, chunks)
        self.counts, self.errors = {"frame": 100, "parity": 5, "break": 0}, errors

    async def read_some(self, timeout: float) -> bytes:
        chunk = await super().read_some(timeout)
        if chunk:
            self.counts = {**self.counts, "frame": self.counts["frame"] + self.errors}
        return chunk

    def line_errors(self):
        return dict(self.counts)


def _counted(chunks, errors):
    from confluxius.listen import SerialSettings

    time = Time()
    setting = SerialSettings(9600, 8, "N", 1)
    return asyncio.run(
        capture_serial(
            "COM9",
            clock=time,
            transport_factory=lambda device, settings: CountingPort(time, chunks, errors),
            settings=(setting,),
            seconds=5.0,
            timed=True,
        )
    )


def test_line_errors_during_the_capture_are_counted_and_hint_at_wrong_settings():
    (data, _, _) = _counted([(0.1, REQUEST), (1.0, ANSWER)], errors=4)
    (capture,) = data["captures"]
    assert capture["line_errors"] == {"frame": 8, "parity": 0, "break": 0}
    assert capture["suspect"] == "line_errors"


def test_a_clean_line_has_no_errors_and_no_hint():
    (data, _, _) = _counted([(0.1, REQUEST), (1.0, ANSWER)], errors=0)
    (capture,) = data["captures"]
    assert capture["line_errors"] == {"frame": 0, "parity": 0, "break": 0}
    assert "suspect" not in capture
