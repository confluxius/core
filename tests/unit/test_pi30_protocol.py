"""The PI30 protocol: frames with CRC-16/XMODEM, the client over a link and the reader of the
addressing `field` (queries only)."""

import asyncio
import logging

import pytest

from confluxius.integrations.pi30 import framing
from confluxius.integrations.pi30.client import Pi30Client
from confluxius.integrations.pi30.reading import Pi30Reader
from confluxius.plugin_api import CommunicationError, PointAddress


def answer(text):
    data = b"(" + text.encode("ascii")
    return data + framing.crc(data) + b"\r"


class FakeLink:
    address = "1"

    def __init__(self, *chunks):
        self.sent = []
        self.chunks = list(chunks)

    async def send(self, data):
        self.sent.append(data)

    async def receive_some(self):
        if not self.chunks:
            raise CommunicationError("response_timeout")
        return self.chunks.pop(0)


def query(link, command="QPIGS"):
    return asyncio.run(Pi30Client(link).query(command))


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"QPI", "beac"),
        (b"QPIGS", "b7a9"),
        (b"QMOD", "49c1"),
        (b"QPIWS", "b4da"),
        (b"QPIRI", "f854"),
        (b"QID", "d6ea"),
        (b"QVFW", "6299"),
        (b"QPIGS2", "682d"),
        (b"QET", "81b6"),
        (b"(PI30", "9a0b"),
        (b"(NAK", "7373"),
        (b"(9", "2935"),
    ],
)
def test_crc_matches_known_values(data, expected):
    assert framing.crc(data) == bytes.fromhex(expected)


def test_request_frames_a_query():
    assert framing.request("QPIGS") == b"QPIGS\xb7\xa9\r"


@pytest.mark.parametrize("command", ["POP02", "qpigs", "", "Q", "QPIGS\r", "Q" + "A" * 16])
def test_request_refuses_anything_but_a_query(command):
    with pytest.raises(ValueError, match="command_invalid"):
        framing.request(command)


def test_payload_returns_the_fields():
    assert framing.payload(answer("230.0 49.9 1")) == "230.0 49.9 1"


def test_payload_nak_with_and_without_crc_is_none():
    assert framing.payload(answer("NAK")) is None
    assert framing.payload(b"(NAK\r") is None


def test_payload_bad_crc_is_a_frame_error():
    frame = bytearray(answer("230.0"))
    frame[-2] ^= 0x01
    with pytest.raises(framing.FrameError) as error:
        framing.payload(bytes(frame))
    assert error.value.reason == "checksum"


def test_bytes_before_the_bracket_are_a_frame_error():
    with pytest.raises(CommunicationError) as error:
        query(FakeLink(b"\x00" + answer("A")))
    assert error.value.code == "frame_error"
    assert error.value.params["reason"] == "start"


def test_short_garbage_is_a_format_error():
    with pytest.raises(framing.FrameError) as error:
        framing.payload(b"(A\r")
    assert error.value.reason == "format"


def test_answer_in_pieces_is_put_together():
    frame = answer("230.0 49.9 1")
    link = FakeLink(frame[:1], frame[1:5], frame[5:-1], frame[-1:])
    assert query(link) == "230.0 49.9 1"
    assert link.sent == [framing.request("QPIGS")]


def test_endless_noise_is_response_too_large():
    link = FakeLink(*[b"x" * 100] * 10)
    with pytest.raises(CommunicationError) as error:
        query(link)
    assert error.value.code == "response_too_large"


def test_cr_after_the_limit_in_one_buffer_is_response_too_large():
    with pytest.raises(CommunicationError) as error:
        query(FakeLink(b"x" * 600 + b"\r"))
    assert error.value.code == "response_too_large"


def test_bytes_after_the_answer_are_trailing():
    with pytest.raises(CommunicationError) as error:
        query(FakeLink(answer("A") + b"x"))
    assert error.value.code == "frame_error"
    assert error.value.params["reason"] == "trailing"


# --- the reader -------------------------------------------------------------------------------


class FakeClient:
    def __init__(self, **answers):
        self.answers = answers
        self.asked = []

    async def query(self, command):
        self.asked.append(command)
        return self.answers[command]


def addresses(*items):
    return [PointAddress(point, address, 1, "string") for point, address in items]


def read_all(reader, client, items):
    out = {}
    for request in reader.plan(addresses(*items), {}):
        out.update(asyncio.run(reader.read(client, request)))
    return out


def test_reader_groups_by_command_and_picks_fields_and_chars():
    reader = Pi30Reader()
    items = [
        ("grid", {"command": "QPIGS", "field": 0}),
        ("freq", {"command": "QPIGS", "field": 1}),
        ("flag", {"command": "QPIGS", "field": 16, "char": 2}),
        ("mode", {"command": "QMOD", "field": 0}),
    ]
    requests = reader.plan(addresses(*items), {})
    assert [r.key for r in requests] == ["command:QPIGS", "command:QMOD"]
    assert requests[0].points == ("grid", "freq", "flag")
    client = FakeClient(QPIGS="230.0 49.9 " + " ".join("0" * 14) + " 10101000", QMOD="L")
    out = read_all(reader, client, items)
    assert out == {"grid": "230.0", "freq": "49.9", "flag": "1", "mode": "L"}
    assert client.asked == ["QPIGS", "QMOD"]


def test_reader_plan_refuses_a_bad_command():
    with pytest.raises(ValueError, match="command_invalid"):
        Pi30Reader().plan(addresses(("x", {"command": "POP02", "field": 0})), {})


def test_reader_short_qpigs_leaves_only_missing_points_out():
    items = [
        ("a", {"command": "QPIGS", "field": 0}),
        ("b", {"command": "QPIGS", "field": 2}),
        ("c", {"command": "QPIGS", "field": 5}),
    ]
    out = read_all(Pi30Reader(), FakeClient(QPIGS="1 2 3"), items)
    assert out == {"a": "1", "b": "3"}


def test_reader_char_beyond_field_leaves_point_out():
    items = [
        ("a", {"command": "QPIGS", "field": 0, "char": 1}),
        ("b", {"command": "QPIGS", "field": 0, "char": 3}),
    ]
    assert read_all(Pi30Reader(), FakeClient(QPIGS="abc"), items) == {"a": "b"}


def test_reader_nak_gives_nothing_and_logs_once(caplog):
    reader = Pi30Reader()
    items = [("a", {"command": "QPIGS2", "field": 0})]
    client = FakeClient(QPIGS2=None)
    with caplog.at_level(logging.INFO):
        assert read_all(reader, client, items) == {}
        assert read_all(reader, client, items) == {}
    lines = [r.getMessage() for r in caplog.records if "not supported" in r.getMessage()]
    assert lines == ["pi30 command QPIGS2 not supported"]
    assert client.asked == ["QPIGS2", "QPIGS2"]


@pytest.mark.parametrize("text", ["LL", "L B", ""])
def test_reader_qmod_with_more_than_one_character_is_unexpected(text):
    items = [("mode", {"command": "QMOD", "field": 0})]
    with pytest.raises(CommunicationError) as error:
        read_all(Pi30Reader(), FakeClient(QMOD=text), items)
    assert error.value.code == "frame_error"
    assert error.value.params["reason"] == "unexpected"
