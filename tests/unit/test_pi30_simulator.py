"""The simulated PI30 inverter: answers with its own CRC, NAK for the unknown, silence for damage."""

import asyncio

from confluxius.integrations.pi30.framing import crc
from confluxius.simulator.pi30 import ANSWERS_PI30, ANSWERS_REVO, Pi30Inverter, serve_pi30_tcp
from tests.ports import free_port


def request(command: str, damage: int = 0) -> bytes:
    check = crc(command.encode())
    check = check[:1] + bytes(((check[1] ^ damage) or 1,)) if damage else check
    return command.encode() + check + b"\r"


async def ask(inverter: Pi30Inverter, wire: bytes, wait: float = 1.0) -> bytes:
    """What the inverter sends back for the bytes; b"" if it stays silent."""
    port = free_port()
    server = await serve_pi30_tcp(inverter, "127.0.0.1", port)
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(wire)
        await writer.drain()
        try:
            return await asyncio.wait_for(reader.readuntil(b"\r"), wait)
        except TimeoutError:
            return b""
    finally:
        writer.close()
        server.close()
        await server.wait_closed()


def test_answers_qpigs_with_crc():
    inverter = Pi30Inverter(ANSWERS_PI30)
    answer = asyncio.run(ask(inverter, request("QPIGS")))
    text = ("(" + ANSWERS_PI30["QPIGS"]).encode()
    assert answer[:-3] == text and answer[-1:] == b"\r"
    assert answer[-3:-1] == crc(text)
    assert inverter.requests == ["QPIGS"]


def test_check_values_of_the_document():
    assert request("QPIGS")[-3:-1] == bytes.fromhex("B7A9")
    assert request("QPI")[-3:-1] == bytes.fromhex("BEAC")
    answer = asyncio.run(ask(Pi30Inverter(ANSWERS_PI30), request("QPI")))
    assert answer == b"(PI30" + bytes.fromhex("9A0B") + b"\r"


def test_unknown_command_is_nak():
    answer = asyncio.run(ask(Pi30Inverter(ANSWERS_PI30), request("QXYZ")))
    assert answer == b"(NAK" + bytes.fromhex("7373") + b"\r"


def test_listed_command_is_nak_and_nak_without_crc():
    wire = request("QPIGS")
    answer = asyncio.run(ask(Pi30Inverter(ANSWERS_PI30, nak=["QPIGS"]), wire))
    assert answer == b"(NAK" + bytes.fromhex("7373") + b"\r"
    answer = asyncio.run(ask(Pi30Inverter(ANSWERS_PI30, nak=["QPIGS"], crc_on_nak=False), wire))
    assert answer == b"(NAK\r"


def test_request_with_bad_crc_gets_no_answer():
    inverter = Pi30Inverter(ANSWERS_PI30)
    assert asyncio.run(ask(inverter, request("QPIGS", damage=1), wait=0.3)) == b""
    assert inverter.requests == []


def test_documented_answers_have_the_field_layout():
    for answers, qpigs_fields in ((ANSWERS_PI30, 21), (ANSWERS_REVO, 21)):
        assert len(answers["QPIGS"].split()) == qpigs_fields
        assert len(answers["QPIRI"].split()) == 25
        assert len(answers["QPIGS2"].split()) == 12
        assert len(answers["QPIWS"]) == 36 and answers["QPIWS"].count("1") == 1
        assert len(answers["QID"]) == 14 and answers["QET"].isdigit()
