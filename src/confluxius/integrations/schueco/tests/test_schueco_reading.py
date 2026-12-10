import asyncio

import pytest

from confluxius.integrations.schueco.reading import SchuecoReader
from confluxius.plugin_api import CommunicationError, PointAddress


class FakeClient:
    """Answers query(command) from a table; an unknown command is a timeout."""

    def __init__(self, answers):
        self.answers = answers
        self.asked = []

    async def query(self, command):
        self.asked.append(command)
        if command not in self.answers:
            raise CommunicationError("response_timeout")
        return self.answers[command]


def addr(point, command, field, decode_type="f64"):
    return PointAddress(point, {"command": command, "field": field}, 1, decode_type)


def read(client, request):
    return asyncio.run(SchuecoReader().read(client, request))


def test_addressing_is_field():
    assert SchuecoReader.addressing == "field"


def test_plan_one_request_per_command():
    requests = SchuecoReader().plan(
        [addr("pac", "0", 6), addr("udc", "0", 1), addr("model", "9", 0, "string")], {}
    )
    assert sorted(r.key for r in requests) == ["command:0", "command:9"]
    zero = next(r for r in requests if r.key == "command:0")
    assert set(zero.points) == {"pac", "udc"}


def test_plan_of_nothing_is_empty():
    assert SchuecoReader().plan([], {}) == []


@pytest.mark.parametrize("command", ["", "00", "#", " ", "\r", "ä", "*", "٣"])
def test_plan_rejects_invalid_commands(command):
    with pytest.raises(ValueError, match="command_invalid"):
        SchuecoReader().plan([addr("p", command, 0)], {})


def test_read_asks_once_per_request_and_splits_on_whitespace_runs():
    client = FakeClient({"0": "   4 349.7  0.53   185"})
    request = SchuecoReader().plan([addr("status", "0", 0), addr("pdc", "0", 3)], {})[0]
    assert read(client, request) == {"status": "4", "pdc": "185"}
    assert client.asked == ["0"]


def test_read_with_separator_option():
    client = FakeClient({"0": "1;2;;4"})
    request = SchuecoReader().plan([addr("a", "0", 2), addr("b", "0", 3)], {"separator": ";"})[0]
    assert read(client, request) == {"a": "", "b": "4"}


def test_two_points_on_the_same_field():
    client = FakeClient({"0": " 4 1"})
    request = SchuecoReader().plan([addr("code", "0", 0), addr("text", "0", 0)], {})[0]
    assert read(client, request) == {"code": "4", "text": "4"}


def test_missing_field_is_a_missing_point():
    client = FakeClient({"0": " 1 2"})
    request = SchuecoReader().plan([addr("a", "0", 1), addr("z", "0", 8)], {})[0]
    assert read(client, request) == {"a": "2"}


def test_communication_error_passes_through():
    request = SchuecoReader().plan([addr("a", "0", 0)], {})[0]
    with pytest.raises(CommunicationError):
        read(FakeClient({}), request)


def test_char_picks_one_character():
    client = FakeClient({"0": "4 00010110"})
    address = PointAddress("p", {"command": "0", "field": 1, "char": 2}, 1, "string")
    request = SchuecoReader().plan([address], {})[0]
    assert read(client, request) == {"p": "0"}


def test_char_beyond_the_field_leaves_the_point_out():
    client = FakeClient({"0": "4 00010110"})
    address = PointAddress("p", {"command": "0", "field": 1, "char": 8}, 1, "string")
    request = SchuecoReader().plan([address], {})[0]
    assert read(client, request) == {}
