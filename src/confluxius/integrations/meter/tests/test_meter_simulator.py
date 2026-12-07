import asyncio
from decimal import Decimal
from pathlib import Path

import pytest

from confluxius.core.clock import FakeClock
from confluxius.integrations.meter.d0 import D0Framer, parse_d0
from confluxius.integrations.meter.sml import SmlFramer, parse_sml
from confluxius.simulator.meter import MeterSender, rising_d0, rising_sml, rising_telegrams

FIXTURES = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "meter"


def _value(telegram, code):
    return next(v.value for v in telegram.values if v.code == code)


@pytest.mark.parametrize("name", ["sml_basic", "sml_full"])
def test_sml_counters_never_decrease_over_cycles_and_every_frame_is_valid(name):
    source = rising_sml((FIXTURES / f"{name}.bin").read_bytes())
    last = {}
    for index in range(10):
        frames = SmlFramer().feed(source(index))
        assert len(frames) == 1  # the CRC of the wire bytes is valid
        telegram = parse_sml(frames[0])
        for code in ("1-0:1.8.0*255", "1-0:2.8.0*255"):
            now = _value(telegram, code)
            assert now >= last.get(code, now)
            last[code] = now
    assert last["1-0:1.8.0*255"] > _value(
        parse_sml(SmlFramer().feed(source(0))[0]), "1-0:1.8.0*255"
    )


def test_sml_first_cycle_is_the_file_itself():
    data = (FIXTURES / "sml_full.bin").read_bytes()
    source = rising_sml(data)
    assert b"".join(source(i) for i in range(3)) == data


def test_sml_rise_follows_the_file_difference():
    source = rising_sml((FIXTURES / "sml_full.bin").read_bytes())
    values = [_value(parse_sml(SmlFramer().feed(source(i))[0]), "1-0:1.8.0*255") for i in (0, 2, 3)]
    assert values[1] - values[0] == Decimal("0.1")
    assert values[2] - values[1] == Decimal("0.1")  # second cycle continues with the same pace


def test_d0_fixture_is_three_telegrams_and_cycles_with_rising_counters():
    data = (FIXTURES / "d0_basic.txt").read_bytes()
    assert len(D0Framer().feed(data)) == 3
    source = rising_d0(data)
    assert source(0) + source(1) + source(2) == data
    last = {}
    for index in range(10):
        frames = D0Framer().feed(source(index))
        assert len(frames) == 1
        telegram = parse_d0(frames[0])
        assert telegram.server_id == "TEST0001"
        for code in ("1-0:1.8.0*255", "1-0:2.8.0*255"):
            now = _value(telegram, code)
            assert now >= last.get(code, now)
            last[code] = now
    assert last["1-0:1.8.0*255"] > Decimal(12345678)  # Wh


def test_format_is_detected_from_the_content():
    assert rising_telegrams((FIXTURES / "d0_basic.txt").read_bytes())(0).startswith(b"/XXX")
    assert rising_telegrams((FIXTURES / "sml_basic.bin").read_bytes())(0).startswith(b"\x1b\x1b")
    with pytest.raises(ValueError):
        rising_telegrams(b"", "nope")
    with pytest.raises(ValueError):
        rising_telegrams(b"nothing", "sml")


def test_sender_accepts_a_function_of_the_running_number():
    class Sink:
        def __init__(self):
            self.data = []

        async def write(self, data):
            self.data.append(data)

    async def scenario():
        clock = FakeClock()
        sink = Sink()
        task = asyncio.create_task(MeterSender(clock, lambda n: b"T%d" % n, 1.0).run(sink))
        await clock.advance(0)
        await clock.advance(1.0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert sink.data[:2] == [b"T0", b"T1"]

    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["sml_basic", "sml_full"])
def test_sml_counters_widen_instead_of_wrapping_over_1000_cycles(name):
    source = rising_sml((FIXTURES / f"{name}.bin").read_bytes())
    last = {}
    for index in range(1000):
        frames = SmlFramer().feed(source(index))
        assert len(frames) == 1
        telegram = parse_sml(frames[0])
        for code in ("1-0:1.8.0*255", "1-0:2.8.0*255"):
            now = _value(telegram, code)
            assert now >= last.get(code, now)
            last[code] = now
    assert name == "sml_basic" or last["1-0:2.8.0*255"] > Decimal("25.5")  # passed one byte


def test_widened_integer_never_goes_negative_and_clamps():
    from confluxius.simulator.meter import _widened

    assert _widened(127, 1, True)[1] == bytes([0x52, 127])
    assert _widened(128, 1, True)[1] == bytes([0x53, 0, 128])
    assert _widened(256, 1, False)[1] == bytes([0x63, 1, 0])
    assert _widened(1 << 80, 8, False)[1] == bytes([0x69]) + b"\xff" * 8


def test_master_writer_drops_a_whole_frame_or_finishes_it():
    from confluxius.simulator.meter import _MasterWriter

    calls = []

    def full(fd, view):
        calls.append(bytes(view))
        raise BlockingIOError

    asyncio.run(_MasterWriter(1, full).write(b"abcdef"))
    assert calls == [b"abcdef"]  # dropped before any byte

    sent = []
    state = {"n": 0}

    def partial(fd, view):
        state["n"] += 1
        if state["n"] == 2:
            raise BlockingIOError
        sent.append(bytes(view[:2]))
        return 2

    asyncio.run(_MasterWriter(1, partial).write(b"abcdef"))
    assert b"".join(sent) == b"abcdef"


def test_sender_writes_pieces_paced_at_the_wire_rate():
    class Sink:
        def __init__(self, clock):
            self.clock = clock
            self.data = []

        async def write(self, data):
            self.data.append((self.clock.monotonic(), data))

    async def scenario():
        clock = FakeClock()
        sink = Sink(clock)
        sender = MeterSender(clock, [b"abcdefg"], 10.0, chunk_bytes=3, byte_seconds=0.5)
        task = asyncio.create_task(sender.run(sink))
        await clock.advance(0)
        await clock.advance(1.5)  # three bytes at 0.5 s each
        await clock.advance(1.5)
        await clock.advance(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return sink.data

    pieces = asyncio.run(scenario())
    assert [data for _, data in pieces] == [b"abc", b"def", b"g"]
    start = pieces[0][0]
    assert [t - start for t, _ in pieces] == [0.0, 1.5, 3.0]


def test_meter_cli_chunk_options():
    from confluxius.simulator.__main__ import parse_args

    args = parse_args(["meter", "--pty", "--telegrams", "x", "--chunk-bytes", "4", "--baud", "300"])
    assert (args.chunk_bytes, args.baud) == (4, 300)
    args = parse_args(["meter", "--pty", "--telegrams", "x"])
    assert (args.chunk_bytes, args.baud) == (0, 9600)
