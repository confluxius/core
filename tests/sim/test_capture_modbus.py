"""The Modbus capture against the simulator: only reads, slowly, only what was typed."""

import asyncio

import pytest

from confluxius.core.clock import SystemClock
from confluxius.simulator.slave import Faults, ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from confluxius.submission.anonymize_data import Span
from confluxius.submission.capture_modbus import capture_modbus, parse_span
from confluxius.submission.link import CaptureError, DirectLink
from confluxius.transports.tcp import TcpTransport


class Pauses(SystemClock):
    """Records the pauses of the capture and does not wait."""

    def __init__(self) -> None:
        self.pauses: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)


class Spy(TcpTransport):
    sent: list[bytes]

    async def write(self, data: bytes) -> None:
        self.sent.append(data)
        await super().write(data)


def _capture(slave, ranges=(), *, sunspec=False, clock=None, sent=None, timeout=0.3, keep=()):
    async def run():
        server = await serve_tcp([slave], "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        transport = Spy(SystemClock(), "127.0.0.1", port)
        transport.sent = sent if sent is not None else []
        link = DirectLink(transport, address="1", response_timeout=timeout)
        try:
            return await capture_modbus(
                link,
                tcp=True,
                ranges=[parse_span(text) for text in ranges],
                sunspec=sunspec,
                clock=clock or Pauses(),
                keep=keep,
            )
        finally:
            await link.close()
            server.close()

    return asyncio.run(run())


def _read(data):
    """Address -> register of every block that was read."""
    return {
        block["start"] + offset: register
        for block in data["blocks"]
        for offset, register in enumerate(block.get("registers", ()))
    }


def test_reads_the_typed_range():
    data, state, replaced = _capture(ModbusSlave(1, inputs={0: 17254, 1: 13108}), ["input:0:2"])
    assert data == {
        "unit": 1,
        "sunspec_base": None,
        "sunspec_search": "off",
        "blocks": [{"table": "input", "start": 0, "count": 2, "registers": [17254, 13108]}],
    }
    assert state == "unchecked" and replaced == []


@pytest.mark.parametrize("text", ["coil:0:1", "input:0:0", "input:65535:2", "input:0", "x"])
def test_a_wrong_range_is_refused(text):
    with pytest.raises(ValueError):
        parse_span(text)


def test_parse_span():
    assert parse_span("input:0:80") == Span("input", 0, 80)


def test_too_many_registers_are_refused_before_the_first_request():
    slave = ModbusSlave(1, holding={})
    with pytest.raises(CaptureError) as error:
        _capture(slave, ["holding:0:2001"])
    assert error.value.code == "too_many_registers" and slave.requests == 0


def test_blocks_of_125_with_a_pause_between_the_requests():
    slave, clock = ModbusSlave(1, holding={a: 0 for a in range(300)}), Pauses()
    data, _, _ = _capture(slave, ["holding:0:300"], clock=clock)
    assert [b["count"] for b in data["blocks"]] == [125, 125, 50]
    assert slave.requests == 3
    assert len(clock.pauses) == 2 and min(clock.pauses) >= 0.2


def test_a_gap_costs_at_most_one_register_beside_it_and_is_one_line():
    values = {a: a + 100 for a in [*range(9), *range(20, 30)]}
    slave = ModbusSlave(1, inputs=values)
    data, _, _ = _capture(slave, ["input:0:30"])
    # pieces of 8, 4 and 2: register 8 shares the last piece of two with the gap
    assert _read(data) == {a: v for a, v in values.items() if a != 8}
    failed = [(b["start"], b["count"], b["exception"]) for b in data["blocks"] if "error" in b]
    assert failed == [(8, 12, 2)]


def test_the_pieces_are_bounded():
    slave = ModbusSlave(1, inputs={2000: 1})  # one register that is there, or nothing is kept
    data, _, _ = _capture(slave, ["input:0:1999", "input:2000:1"])
    assert slave.requests <= 17 + 500
    assert sum(b["count"] for b in data["blocks"]) == 2000
    assert len(data["blocks"]) <= 3  # what was rejected is joined


def test_a_rejected_block_is_read_again_in_pieces_of_eight_four_and_two():
    data, _, _ = _capture(ModbusSlave(1, inputs={a: a for a in range(14)}), ["input:0:16"])
    assert [(b["start"], b["count"], "registers" in b) for b in data["blocks"]] == [
        (0, 8, True),
        (8, 4, True),
        (12, 2, True),
        (14, 2, False),
    ]


def test_a_silent_device_is_given_up_after_three_requests():
    slave = ModbusSlave(1, faults=Faults(silent=True))
    with pytest.raises(CaptureError) as error:
        _capture(slave, ["holding:0:625"], timeout=0.2)
    assert error.value.code == "no_answer" and slave.requests == 3


def test_nobody_listening():
    async def run():
        link = DirectLink(TcpTransport(SystemClock(), "127.0.0.1", 1), address="1")
        await capture_modbus(
            link, tcp=True, ranges=[Span("input", 0, 2)], sunspec=False, clock=Pauses()
        )

    with pytest.raises(CaptureError) as error:
        asyncio.run(run())
    assert error.value.code == "unreachable"


def _sunspec_image():
    maker = [int.from_bytes(b"AcmeInverter\x00\x00\x00\x00"[i : i + 2], "big") for i in (0, 2, 4)]
    common = maker + [0] * 45 + [0x4131] + [0] * 17  # SN "A1" at offset 48 of the body
    image = [0x5375, 0x6E53, 1, 66, *common, 103, 4, 1, 2, 3, 4, 0xFFFF, 0]
    return {40000 + i: value for i, value in enumerate(image)}


def test_sunspec_is_walked_and_loses_the_serial_number():
    data, state, replaced = _capture(ModbusSlave(1, holding=_sunspec_image()), sunspec=True)
    read = _read(data)
    assert data["sunspec_base"] == 40000 and state == "checked"
    assert data["sunspec_search"] == "found"
    assert read[40052] == 0x5858 and replaced == ["holding:40052:1"]
    assert read[40070] == 103 and read[40072] == 1 and read[40076] == 0xFFFF


def test_without_a_marker_only_the_three_bases_are_asked():
    # the device answered every probe, with an exception: it is there, it has no SunSpec
    slave = ModbusSlave(1, holding={})
    with pytest.raises(CaptureError) as error:
        _capture(slave, sunspec=True)
    assert error.value.code == "no_sunspec" and slave.requests == 3


def test_a_device_without_sunspec_that_answers_is_not_called_silent():
    # a Growatt answers at register 0, but there is no marker: without a typed range nothing is kept
    slave = ModbusSlave(1, holding={0: 1, 1: 2, 2: 3})
    with pytest.raises(CaptureError) as error:
        _capture(slave, sunspec=True)
    assert error.value.code == "no_sunspec"


def test_a_silent_device_searched_for_sunspec_stays_no_answer():
    with pytest.raises(CaptureError) as error:
        _capture(SilentForTheProbes(1), sunspec=True, timeout=0.2)
    assert error.value.code == "no_answer"


class SilentForTheProbes(ModbusSlave):
    async def pace(self, clock) -> bool:
        return self.requests == 1


def test_a_device_silent_for_the_probes_still_yields_the_ranges():
    slave = SilentForTheProbes(1, inputs={0: 7, 1: 8})
    data, state, _ = _capture(slave, ["input:0:2"], sunspec=True, timeout=0.2)
    assert _read(data) == {0: 7, 1: 8} and data["sunspec_base"] is None
    assert slave.requests == 2 and state == "unchecked"


def test_only_read_functions_reach_the_wire():
    sent: list[bytes] = []
    slave = ModbusSlave(1, holding=_sunspec_image(), inputs={0: 1})
    _capture(slave, ["input:0:4", "holding:0:4"], sunspec=True, sent=sent)
    assert sent and {frame[7] for frame in sent} <= {3, 4}


class Rejecting(ModbusSlave):
    """Answers every request with one exception code, like a gateway without that unit."""

    def __init__(self, code):
        super().__init__(1)
        self.code = code

    def handle(self, pdu):
        self.requests += 1
        return bytes([pdu[0] | 0x80, self.code])


@pytest.mark.parametrize("code", [0x0A, 0x0B])
def test_a_gateway_without_the_unit_is_no_answer(code):
    slave = Rejecting(code)
    with pytest.raises(CaptureError) as error:
        _capture(slave, ["holding:0:625"])
    assert error.value.code == "no_answer" and slave.requests == 3


def test_a_device_that_rejects_every_range_writes_nothing():
    with pytest.raises(CaptureError) as error:
        _capture(ModbusSlave(1, inputs={}), ["input:0:4"])
    assert error.value.code == "all_rejected"


def _one_model(model, content):
    image = [0x5375, 0x6E53, model, len(content), *content, 0xFFFF, 0]
    return {40000 + offset: register for offset, register in enumerate(image)}


@pytest.mark.parametrize("model,state", [(103, "checked"), (64001, "unchecked")])
def test_a_vendor_model_cannot_be_vouched_for(model, state):
    slave = ModbusSlave(1, holding=_one_model(model, [1, 2, 3]))
    assert _capture(slave, sunspec=True)[1] == state


@pytest.mark.parametrize("start,state", [(40052, "unchecked"), (40000, "checked")])
def test_a_serial_number_brought_back_cannot_be_vouched_for(start, state):
    content = [0] * 66
    content[48] = 0x4131  # SN "A1" at base + 52
    slave = ModbusSlave(1, holding=_one_model(1, content))
    _, result, _ = _capture(slave, sunspec=True, keep=[Span("holding", start, 1)])
    assert result == state


@pytest.mark.parametrize("typed,asked", [(1998, 1), (1996, 2), (1994, 3)])
def test_the_search_for_sunspec_counts_against_the_register_limit(typed, asked):
    slave = ModbusSlave(1, holding={a: 0 for a in range(2000)})
    slave.holding.update({a: 0 for base in (40000, 50000) for a in (base, base + 1)})
    sent = []
    _capture(slave, [f"holding:0:{typed}"], sunspec=True, sent=sent)
    assert len(sent) == 16 + asked


class FallsSilent(ModbusSlave):
    """Answers the first `answers` requests, then never again."""

    def __init__(self, *args, answers: int, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.left = answers

    async def pace(self, clock) -> bool:
        self.left -= 1
        return self.left >= 0 and await super().pace(clock)


def test_what_was_not_read_after_the_device_fell_silent_is_named():
    slave = FallsSilent(1, inputs={a: a for a in range(1000)}, answers=1)
    data, _, _ = _capture(slave, ["input:0:1000", "holding:0:10"], timeout=0.2)
    assert data["blocks"][0]["registers"] == list(range(125))
    timeouts = [b for b in data["blocks"] if b.get("error") == "response_timeout"]
    assert [(b["start"], b["count"]) for b in timeouts] == [(125, 375)]
    rest = [
        (b["table"], b["start"], b["count"]) for b in data["blocks"] if b.get("error") == "not_read"
    ]
    assert rest == [("input", 500, 500), ("holding", 0, 10)]


def test_without_the_search_the_file_says_so():
    data, _, _ = _capture(ModbusSlave(1, inputs={0: 1}), ["input:0:1"])
    assert data["sunspec_base"] is None and data["sunspec_search"] == "off"


def test_a_search_without_a_marker_says_not_found():
    data, _, _ = _capture(ModbusSlave(1, inputs={0: 1}, holding={}), ["input:0:1"], sunspec=True)
    assert data["sunspec_search"] == "not_found"


def test_a_search_without_room_says_so():
    slave = ModbusSlave(1, inputs={a: 0 for a in range(2000)})
    data, _, _ = _capture(slave, ["input:0:2000"], sunspec=True)
    assert data["sunspec_search"] == "no_room"


def test_a_search_cut_short_by_silence_says_so():
    slave = SilentForTheProbes(1, inputs={0: 7, 1: 8})
    data, _, _ = _capture(slave, ["input:0:2"], sunspec=True, timeout=0.2)
    assert data["sunspec_search"] == "stopped"
