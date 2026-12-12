"""The capture of a device with a PI protocol: query commands only, every answer as hex."""

import asyncio
import json
import re

import pytest

from confluxius.integrations.pi30.framing import crc
from confluxius.plugin_api import CommunicationError
from confluxius.submission.capture_pi import COMMANDS, IDENTITY, capture_pi, request_of
from confluxius.submission.link import CaptureError

SERIAL = "92931909100412"


def framed(body: bytes) -> bytes:
    return body + crc(body) + b"\r"


class FakeLink:
    """Answers each request with the bytes given for it; a request without answer times out."""

    def __init__(self, answers):
        self.answers = answers
        self.pending = b""
        self.sent = []
        self.resets = 0

    async def send(self, data):
        self.sent.append(data)
        self.pending = self.answers.get(data, b"")

    async def receive_some(self):
        if not self.pending:
            raise CommunicationError("response_timeout")
        piece, self.pending = self.pending[:64], self.pending[64:]
        return piece

    def reset(self):
        self.resets += 1


def run(link, commands=COMMANDS):
    return asyncio.run(capture_pi(link, commands=commands))


def by_command(data):
    return {entry["command"]: entry for entry in data["answers"]}


def test_only_queries_are_in_the_list():
    for protocol, command in (*COMMANDS, *IDENTITY):
        if protocol in ("pi30", "pi16"):
            assert re.fullmatch(r"Q[0-9A-Z]{1,15}", command), command
            continue
        found = re.fullmatch(r"\^P(\d{3})([0-9A-Z]+)", command)
        assert found, command
        extra = 1 if protocol == "pi17" else 3  # CR, and for PI18 the CRC
        assert int(found.group(1)) == len(found.group(2)) + extra, command
    assert len(COMMANDS) == len(set(COMMANDS))


def test_requests_of_each_protocol():
    assert request_of("pi30", "QPI") == b"QPI\xbe\xac\r"
    assert request_of("pi17", "^P003PI") == b"^P003PI\r"
    assert request_of("pi18", "^P005PI") == b"^P005PI" + crc(b"^P005PI") + b"\r"
    for protocol, command in (("pi30", "PBT01"), ("pi18", "^S007LON1"), ("pi99", "QPI")):
        with pytest.raises(ValueError):
            request_of(protocol, command)


def test_an_answer_with_its_checksum():
    frame = framed(b"(230.0 50.0 230.0 50.0 0460 0400 010")
    data, state, replaced = run(
        FakeLink({request_of("pi30", "QPIGS"): frame}), (("pi30", "QPIGS"),)
    )
    (entry,) = data["answers"]
    assert entry["outcome"] == "answer" and entry["checksum"] == "ok"
    assert entry["answer"] == frame.hex()
    assert entry["request"] == request_of("pi30", "QPIGS").hex()
    assert entry["text"].startswith("(230.0 50.0")
    assert state == "checked" and replaced == []


def test_nak_silence_and_overlong_answers_do_not_stop_the_capture():
    commands = (("pi30", "QPI"), ("pi30", "QID"), ("pi30", "QMOD"), ("pi30", "QPIGS"))
    link = FakeLink(
        {
            request_of("pi30", "QPI"): framed(b"(NAK"),
            request_of("pi30", "QMOD"): b"(" + b"A" * 600,
            request_of("pi30", "QPIGS"): framed(b"(230.0"),
        }
    )
    found = by_command(run(link, commands)[0])
    assert found["QPI"]["outcome"] == "nak"
    assert found["QID"]["outcome"] == "no_answer" and found["QID"]["answer"] is None
    assert found["QMOD"]["outcome"] == "too_long"
    assert found["QPIGS"]["outcome"] == "answer"
    assert link.resets >= 2  # after the silence and after the overlong answer


def test_serial_numbers_are_anonymized_in_text_and_hex():
    pi18_id = b"^D02514" + SERIAL.encode() + b"000000"
    link = FakeLink(
        {
            request_of("pi30", "QID"): framed(b"(" + SERIAL.encode()),
            request_of("pi18", "^P005ID"): framed(pi18_id),
        }
    )
    data, _, replaced = run(link, (("pi30", "QID"), ("pi18", "^P005ID")))
    text = json.dumps(data)
    assert SERIAL not in text
    assert SERIAL.encode().hex() not in text
    assert all(entry["checksum"] == "anonymized" for entry in data["answers"])
    assert replaced == ["serial number"]


def test_nothing_answers():
    with pytest.raises(CaptureError) as error:
        run(FakeLink({}), (("pi30", "QPI"), ("pi17", "^P003PI")))
    assert error.value.code == "no_answer"


def test_a_partial_or_overlong_identity_answer_is_anonymized_too():
    commands = (("pi30", "QID"), ("pi30", "QSID"), ("pi17", "^P003ID"))
    link = FakeLink(
        {
            request_of("pi30", "QID"): b"(" + SERIAL.encode(),  # no CR: cut off
            request_of("pi30", "QSID"): b"(" + SERIAL.encode() * 40,  # overlong
            request_of("pi17", "^P003ID"): b"12" + SERIAL.encode() + b"\r",  # odd head
        }
    )
    data, _, replaced = run(link, commands)
    text = json.dumps(data)
    assert SERIAL not in text and SERIAL.encode().hex() not in text
    assert SERIAL[:5] not in text
    assert replaced == ["serial number"]


def test_the_checksum_of_a_serial_number_is_not_kept():
    frame = framed(b"(" + SERIAL.encode())
    data, _, _ = run(FakeLink({request_of("pi30", "QID"): frame}), (("pi30", "QID"),))
    assert crc(b"(" + SERIAL.encode()).hex() not in data["answers"][0]["answer"][-6:]


def test_no_entry_keeps_a_working_key():
    link = FakeLink({request_of("pi30", "QID"): framed(b"(" + SERIAL.encode())})
    data, _, _ = run(link, (("pi30", "QID"), ("pi30", "QSID"), ("pi30", "QPI")))
    assert all("hidden" not in entry for entry in data["answers"])
