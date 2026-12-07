import asyncio

import pytest

from confluxius.integrations.schueco.client import SchuecoClient
from confluxius.integrations.schueco.framing import checksum
from confluxius.integrations.schueco.plugin import SchuecoAdapter
from confluxius.integrations.schueco.reading import SchuecoReader
from confluxius.plugin_api import CommunicationError

REAL = bytes.fromhex(
    "0a2a30313020202031203239362e392020302e3030202020202030"
    "203232372e312020302e3030202020202030202020312020202020203020cb0d"
)
CR_TEXT = "   1089"  # payload whose check byte is CR


def frame(address, command, text):
    body = f"*{address:02d}{command}{text} ".encode("ascii")
    return b"\n" + body + bytes((checksum(body),)) + b"\r"


class ChunkLink:
    """Link that hands out prepared chunks on receive_some and records what was sent."""

    def __init__(self, address, chunks):
        self.address = address
        self.chunks = list(chunks)
        self.sent = []
        self.receives = 0

    async def send(self, data):
        self.sent.append(bytes(data))

    async def receive_some(self):
        self.receives += 1
        if not self.chunks:
            raise CommunicationError("response_timeout")
        return self.chunks.pop(0)


def query(link, command="0"):
    return asyncio.run(SchuecoClient(link).query(command))


def error_of(link, command="0"):
    with pytest.raises(CommunicationError) as caught:
        query(link, command)
    return caught.value


def test_query_sends_request_and_returns_payload():
    link = ChunkLink("1", [REAL])
    assert query(link).split()[1] == "296.9"
    assert link.sent == [b"#010\r"]


def test_query_reads_a_frame_that_arrives_byte_by_byte():
    link = ChunkLink("1", [bytes((b,)) for b in REAL])
    assert query(link).split()[0] == "1"
    assert link.chunks == []


def test_query_checksum_cr_in_one_chunk():
    full = frame(1, "0", CR_TEXT)
    assert full.endswith(b" \r\r")
    assert query(ChunkLink("1", [full])) == CR_TEXT


def test_query_checksum_cr_byte_by_byte():
    full = frame(1, "0", CR_TEXT)
    assert query(ChunkLink("1", [bytes((b,)) for b in full])) == CR_TEXT


def test_address_with_leading_zero_is_accepted():
    link = ChunkLink("07", [frame(7, "9", " SG3502")])
    assert query(link, "9") == " SG3502"
    assert link.sent == [b"#079\r"]


@pytest.mark.parametrize("address", ["0", "100", "x", "", "1.0", "٣", " 1", "-1"])
def test_invalid_address(address):
    link = ChunkLink(address, [REAL])
    assert error_of(link).code == "invalid_address"
    assert link.sent == []


def test_answer_of_other_device_is_frame_error():
    error = error_of(ChunkLink("1", [frame(2, "0", " 1")]))
    assert error.code == "frame_error"
    assert error.params["reason"] == "address"


def test_answer_to_other_command_is_frame_error():
    error = error_of(ChunkLink("1", [frame(1, "9", " SG3502")]))
    assert error.code == "frame_error"
    assert error.params["reason"] == "command"


def test_wrong_checksum_is_frame_error():
    bad = REAL[:-2] + bytes((REAL[-2] ^ 1,)) + b"\r"
    error = error_of(ChunkLink("1", [bad]))
    assert error.code == "frame_error"
    assert error.params["reason"] == "checksum"


def test_bytes_after_the_frame_are_frame_error():
    error = error_of(ChunkLink("1", [REAL + b"\n*"]))
    assert error.code == "frame_error"
    assert error.params["reason"] == "trailing"


def test_endless_answer_is_response_too_large():
    assert error_of(ChunkLink("1", [b"\n*010" + b"1" * 300])).code == "response_too_large"


def test_endless_answer_in_small_chunks_is_response_too_large():
    link = ChunkLink("1", [b"\n*010"] + [b"1" * 10] * 100)
    assert error_of(link).code == "response_too_large"
    assert link.receives < 40


def test_silence_passes_the_timeout_through():
    assert error_of(ChunkLink("1", [])).code == "response_timeout"


def test_adapter_hands_out_client_and_reader():
    adapter = SchuecoAdapter()
    assert isinstance(adapter.client("schueco", ChunkLink("1", [])), SchuecoClient)
    assert isinstance(adapter.reader("schueco"), SchuecoReader)
    assert adapter.reader("modbus_rtu") is None
    with pytest.raises(ValueError, match="unknown adapter"):
        adapter.client("modbus_rtu", ChunkLink("1", []))
