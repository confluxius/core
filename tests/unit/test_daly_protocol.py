"""The Daly UART protocol: the frames of the document, the client over a link and the reader of the
addressing `offset` (one request per data ID, several frames for the cells)."""

import asyncio

import pytest

from confluxius.integrations.daly import framing
from confluxius.integrations.daly.client import DalyClient
from confluxius.integrations.daly.reading import DalyReader
from confluxius.plugin_api import CommunicationError, PointAddress


def answer(command, data, address=0x01):
    """A frame of the BMS, with a check sum of its own (not the one of the plugin)."""
    body = bytes((0xA5, address, command, 0x08)) + bytes(data)
    return body + bytes((sum(body) & 0xFF,))


class FakeLink:
    """What a transaction sees: what was sent and what the device answers (in chunks)."""

    address = "1"

    def __init__(self, *chunks):
        self.sent = []
        self.chunks = list(chunks)
        self.resets = 0

    def reset(self):
        self.resets += 1

    async def send(self, data):
        self.sent.append(data)

    async def receive_some(self):
        if not self.chunks:
            raise CommunicationError("response_timeout")
        return self.chunks.pop(0)


def query(link, command, frames=1):
    return asyncio.run(DalyClient(link).query(command, frames))


def query_partial(link, command, frames):
    return asyncio.run(DalyClient(link).query(command, frames, partial=True))


# --- the frames -------------------------------------------------------------------------------


def test_the_request_is_the_frame_of_the_document():
    # A5, the address of the upper computer 0x40, the data ID, the length 8, eight bytes of nothing
    # and the sum of the bytes before it (low byte)
    assert framing.request(0x90) == bytes.fromhex("a54090080000000000000000" + "7d")
    assert framing.request(0x95) == bytes.fromhex("a54095080000000000000000" + "82")


def test_a_good_answer_gives_its_eight_data_bytes():
    data = bytes.fromhex("0102030405060708")
    assert framing.parse(answer(0x90, data), 0x90) == data


@pytest.mark.parametrize(
    ("frame", "reason"),
    [
        (b"\xa5\x01\x90\x08" + bytes(8), "size"),  # the check byte is missing
        (b"\xa6" + answer(0x90, bytes(8))[1:], "start"),
        (answer(0x90, bytes(8), address=0x02), "address"),
        (answer(0x91, bytes(8)), "command"),
        (answer(0x90, bytes(8))[:-1] + b"\x00", "checksum"),
    ],
)
def test_a_wrong_answer_is_named(frame, reason):
    with pytest.raises(framing.FrameError) as caught:
        framing.parse(frame, 0x90)
    assert caught.value.reason == reason


def test_a_wrong_length_byte_is_a_format_error():
    body = bytes((0xA5, 0x01, 0x90, 0x07)) + bytes(8)
    with pytest.raises(framing.FrameError) as caught:
        framing.parse(body + bytes((sum(body) & 0xFF,)), 0x90)
    assert caught.value.reason == "format"


# --- the client -------------------------------------------------------------------------------


def test_the_client_sends_the_request_and_returns_the_data():
    data = bytes.fromhex("0102030405060708")
    link = FakeLink(answer(0x90, data))
    assert query(link, "90") == [data]
    assert link.sent == [framing.request(0x90)]


def test_an_answer_that_arrives_in_pieces_is_put_together():
    frame = answer(0x92, bytes(range(8)))
    link = FakeLink(frame[:5], frame[5:9], frame[9:])
    assert query(link, "92") == [bytes(range(8))]


def test_several_frames_of_one_request_are_returned_in_turn():
    first, second = bytes((0, 1, 2, 3, 4, 5, 6, 0)), bytes((1, 7, 8, 9, 10, 11, 12, 0))
    link = FakeLink(answer(0x95, first) + answer(0x95, second))
    assert query(link, "95", 2) == [first, second]


@pytest.mark.parametrize(
    "garbled",
    [
        answer(0x90, bytes(8))[:-1] + b"\x00",  # check sum
        answer(0x91, bytes(8)),  # an answer to another request
        answer(0x90, bytes(8)) + b"\x00",  # bytes after the answer
    ],
)
def test_a_wrong_or_surplus_answer_is_a_frame_error_never_a_value(garbled):
    with pytest.raises(CommunicationError) as caught:
        query(FakeLink(garbled), "90")
    assert caught.value.code == "frame_error"


def test_silence_ends_with_the_timeout_of_the_link():
    with pytest.raises(CommunicationError) as caught:
        query(FakeLink(answer(0x95, bytes(8))), "95", 2)  # the second frame never comes
    assert caught.value.code == "response_timeout"


# --- the reader -------------------------------------------------------------------------------


def addr(point, command, offset, width):
    return PointAddress(point, {"command": command, "offset": offset}, width, "u16")


def test_the_points_of_one_command_are_read_with_one_request():
    plan = DalyReader().plan(
        [addr("voltage", "90", 0, 2), addr("soc", "90", 6, 2), addr("cycles", "93", 3, 1)], {}
    )
    assert sorted(request.key for request in plan) == ["command:90", "command:93"]


def test_the_cells_ask_for_as_many_frames_as_the_last_cell_needs():
    # three cells in a frame of the cells, two bytes each: cell 4 is the first of the second frame
    plan = DalyReader().plan([addr("cell_1", "95", 0, 2), addr("cell_4", "95", 6, 2)], {})
    assert plan[0].data["frames"] == 2
    plan = DalyReader().plan([addr("cell_3", "95", 4, 2)], {})
    assert plan[0].data["frames"] == 1


@pytest.mark.parametrize(
    "bad", [("zz", 0, 2), ("90", 7, 2), ("90", -1, 2), ("95", 96, 2), ("9", 0, 2)]
)
def test_an_address_beyond_the_frame_is_refused_when_planning(bad):
    command, offset, width = bad
    with pytest.raises(ValueError):
        DalyReader().plan([addr("x", command, offset, width)], {})


class AskedLink:
    """A client that returns prepared blocks, for the reader alone."""

    def __init__(self, blocks):
        self.blocks = blocks
        self.asked = []

    async def query(self, command, frames=1, partial=False):
        self.asked.append((command, frames))
        return self.blocks


def read(blocks, addresses):
    (request,) = DalyReader().plan(addresses, {})
    return asyncio.run(DalyReader().read(AskedLink(blocks), request))


def test_a_single_frame_gives_each_point_its_bytes():
    data = bytes.fromhex("0102030405060708")
    got = read([data], [addr("a", "90", 0, 2), addr("b", "90", 6, 2), addr("c", "90", 4, 1)])
    assert got == {"a": b"\x01\x02", "b": b"\x07\x08", "c": b"\x05"}


def test_the_cells_of_all_frames_form_one_row_without_the_frame_numbers():
    first = bytes((0, 0x0C, 0xE4, 0x0C, 0xE5, 0x0C, 0xE6, 0))
    second = bytes((1, 0x0C, 0xE7, 0x0C, 0xE8, 0x0C, 0xE9, 0))
    got = read([first, second], [addr("cell_1", "95", 0, 2), addr("cell_4", "95", 6, 2)])
    assert got == {"cell_1": b"\x0c\xe4", "cell_4": b"\x0c\xe7"}


def test_frames_out_of_order_or_invalid_are_a_frame_error():
    for blocks in (
        [bytes((2, 0, 0, 0, 0, 0, 0, 0))],  # starts with neither 0 nor 1
        [bytes((0, 0, 0, 0, 0, 0, 0, 0)), bytes((2, 0, 0, 0, 0, 0, 0, 0))],  # a gap
        [bytes((0xFF, 0, 0, 0, 0, 0, 0, 0))],  # 0xFF: invalid
    ):
        with pytest.raises(CommunicationError) as caught:
            read(blocks, [addr("cell_1", "95", 0, 2)])
        assert caught.value.code == "frame_error"


def test_frame_numbers_may_start_with_one_as_many_devices_count():
    first = bytes((1, 0x0C, 0xE4, 0x0C, 0xE5, 0x0C, 0xE6, 0))
    second = bytes((2, 0x0C, 0xE7, 0x0C, 0xE8, 0x0C, 0xE9, 0))
    got = read([first, second], [addr("cell_1", "95", 0, 2), addr("cell_4", "95", 6, 2)])
    assert got == {"cell_1": b"\x0c\xe4", "cell_4": b"\x0c\xe7"}


def test_a_pack_with_fewer_cells_than_the_profile_still_gives_the_cells_it_has():
    # the profile asks for 2 frames, the BMS has sent 1 and then keeps silent
    first = bytes((0, 0x0C, 0xE4, 0x0C, 0xE5, 0x0C, 0xE6, 0))
    link = FakeLink(answer(0x95, first))
    assert query_partial(link, "95", 2) == [first]


def test_more_cells_than_the_profile_asks_for_are_ignored_not_an_error():
    frames = [bytes((n, 0, 1, 0, 2, 0, 3, 0)) for n in range(3)]
    link = FakeLink(b"".join(answer(0x95, frame) for frame in frames))
    assert query_partial(link, "95", 2) == frames[:2]


def test_partial_reading_still_fails_on_silence_without_any_frame():
    with pytest.raises(CommunicationError) as caught:
        query_partial(FakeLink(), "95", 2)
    assert caught.value.code == "response_timeout"


def test_surplus_frames_that_arrive_in_pieces_are_ignored_not_an_error():
    frames = [bytes((n, 0, 1, 0, 2, 0, 3, 0)) for n in range(3)]
    wire = b"".join(answer(0x95, frame) for frame in frames)
    # the pieces end in the middle of the third frame, as a serial line delivers them
    link = FakeLink(wire[:20], wire[20:30], wire[30:])
    assert query_partial(link, "95", 2) == frames[:2]


def test_a_partial_answer_with_leftovers_makes_the_next_transaction_clean_the_input():
    frames = [bytes((n, 0, 1, 0, 2, 0, 3, 0)) for n in range(3)]
    surplus = FakeLink(b"".join(answer(0x95, frame) for frame in frames))
    query_partial(surplus, "95", 2)
    assert surplus.resets == 1  # more frames may still be on their way
    fewer = FakeLink(answer(0x95, frames[0]))
    query_partial(fewer, "95", 2)  # then silence
    assert fewer.resets == 1
    exact = FakeLink(b"".join(answer(0x95, frame) for frame in frames[:2]))
    query_partial(exact, "95", 2)
    assert exact.resets == 0


def test_a_cut_off_frame_after_silence_is_dropped_when_reading_partially():
    frames = [bytes((n, 0, 1, 0, 2, 0, 3, 0)) for n in range(2)]
    link = FakeLink(answer(0x95, frames[0]) + answer(0x95, frames[1])[:5])
    assert query_partial(link, "95", 3) == frames[:1]


def test_filler_frames_with_the_number_ff_are_left_out_of_the_cells():
    first = bytes((0, 0x0C, 0xE4, 0x0C, 0xE5, 0x0C, 0xE6, 0))
    filler = bytes((0xFF, 0, 0, 0, 0, 0, 0, 0))
    got = read([first, filler], [addr("cell_1", "95", 0, 2), addr("cell_3", "95", 4, 2)])
    assert got == {"cell_1": bytes((0x0C, 0xE4)), "cell_3": bytes((0x0C, 0xE6))}


def test_only_filler_frames_are_a_frame_error():
    filler = bytes((0xFF, 0, 0, 0, 0, 0, 0, 0))
    with pytest.raises(CommunicationError) as caught:
        read([filler], [addr("cell_1", "95", 0, 2)])
    assert caught.value.code == "frame_error"


def test_the_cells_are_asked_last_whatever_the_order_of_the_points():
    # surplus frames of a cell answer may still trail in: nothing may be asked after them
    plan = DalyReader().plan(
        [addr("cell_1", "95", 0, 2), addr("voltage", "90", 0, 2), addr("fault", "98", 7, 1)], {}
    )
    assert [request.key for request in plan] == ["command:90", "command:98", "command:95"]
