"""A capture of a device with a PI protocol (Voltronic and its many relatives): confluxius asks
a fixed list of query commands, one after the other, and keeps every answer as it came, as hex.

PI30 and PI16 ask with `Q` commands (`command CRC CR`), PI18 with `^Pnnn…` and a CRC, PI17 with
`^Pnnn…` without one. Only queries are in the list: nothing here sets anything on the device.
A serial number in an answer is replaced, in the text and in the hex."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from confluxius.integrations.pi30 import framing
from confluxius.plugin_api import CommunicationError, Link
from confluxius.submission.link import CaptureError

COMMANDS: tuple[tuple[str, str], ...] = (
    *(
        ("pi30", command)
        for command in (
            "QPI", "QID", "QSID", "QVFW", "QVFW2", "QMN", "QGMN", "QPIRI",
            "QPIGS", "QPIGS2", "QMOD", "QPIWS", "QFLAG", "QET",
        )
    ),
    ("pi16", "QPIBI"),
    *(
        ("pi17", command)
        for command in (
            "^P003PI", "^P003ID", "^P004VFW", "^P003MD", "^P005PIRI", "^P003GS",
            "^P003PS", "^P004MOD", "^P003WS", "^P005FLAG", "^P003ET",
        )
    ),
    *(
        ("pi18", command)
        for command in (
            "^P005PI", "^P005ID", "^P006VFW", "^P007PIRI", "^P005GS", "^P006MOD",
            "^P006FWS", "^P007FLAG", "^P005ET",
        )
    ),
)  # fmt: skip
# what the check before the capture asks: is anybody there, and which protocol
IDENTITY: tuple[tuple[str, str], ...] = (("pi30", "QPI"), ("pi17", "^P003PI"), ("pi18", "^P005PI"))
# answers that carry the serial number of the device
_SERIAL_COMMANDS = frozenset({"QID", "QSID", "^P003ID", "^P005ID"})

_CARET = re.compile(r"\^P(\d{3})([0-9A-Z]+)")
_CR = b"\r"
_NAKS = (b"(NAK", b"^0")


def request_of(protocol: str, command: str) -> bytes:
    """The bytes of one query; anything that is not a query of the protocol is refused."""
    if protocol in ("pi30", "pi16"):
        return framing.request(command)  # refuses all but `Q…`
    found = _CARET.fullmatch(command)
    if protocol not in ("pi17", "pi18") or found is None:
        raise ValueError("command_invalid")
    data = command.encode("ascii")
    with_crc = protocol == "pi18"
    if int(found.group(1)) != len(found.group(2)) + (3 if with_crc else 1):
        raise ValueError("command_invalid")
    return data + (framing.crc(data) if with_crc else b"") + _CR


async def _answer(link: Link) -> tuple[bytes | None, str]:
    """The frame up to its CR and the outcome: answer, no_answer or too_long."""
    buffer = b""
    while True:
        try:
            buffer += await link.receive_some()
        except CommunicationError:
            link.reset()
            return (buffer or None), "no_answer"
        end = framing.frame_end(buffer)
        if end is not None and end <= framing.MAX_FRAME:
            return buffer[:end], "answer"
        if len(buffer) > framing.MAX_FRAME:
            link.reset()
            return buffer[: framing.MAX_FRAME], "too_long"


def _checked(body: bytes) -> bool:
    return len(body) >= 3 and framing.crc(body[:-2]) == body[-2:]


def _printable(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def _hidden(frame: bytes) -> bytes:
    """The frame with every letter and digit after its head replaced and its CRC blanked, as
    the CRC of the real payload would confirm a guessed serial number; head and CR stay."""
    ends = frame.endswith(_CR)
    body = frame[:-1] if ends else frame
    head = 0  # an answer of an unknown shape is hidden whole
    if body.startswith(b"("):
        head = 1
    elif body.startswith(b"^D"):
        head = 5  # `^Dnnn`
    check = 2 if _checked(body) else 0
    middle = bytes(ord("X") if chr(b).isalnum() else b for b in body[head : len(body) - check])
    return body[:head] + middle + b"X" * check + (_CR if ends else b"")


def _is_nak(body: bytes, good: bool) -> bool:
    return body in _NAKS or (good and body[:-2] in _NAKS)


def _entry(protocol: str, command: str, request: bytes, frame: bytes | None, outcome: str) -> dict:
    entry: dict[str, Any] = {
        "protocol": protocol,
        "command": command,
        "request": request.hex(),
        "answer": None,
        "text": None,
        "checksum": None,
        "outcome": outcome,
        "hidden": False,
    }
    if frame is None:
        return entry
    body = frame[:-1] if frame.endswith(_CR) else frame
    good = outcome == "answer" and _checked(body)
    if outcome == "answer" and _is_nak(body, good):
        entry["outcome"] = "nak"
    elif command in _SERIAL_COMMANDS:
        # whatever came, whole, cut off or overlong, may carry the serial number
        frame, good, entry["hidden"] = _hidden(frame), False, True
        body = frame[:-1] if frame.endswith(_CR) else frame
        entry["checksum"] = "anonymized" if outcome == "answer" else None
    elif outcome == "answer":
        entry["checksum"] = "ok" if good else "no_match"
    entry["answer"] = frame.hex()
    entry["text"] = _printable(body[:-2] if good else body)
    return entry


async def capture_pi(
    link: Link, *, commands: Sequence[tuple[str, str]] = COMMANDS
) -> tuple[dict, str, list[str]]:
    """The data of a snapshot, its anonymisation state and what was replaced. A command without
    an answer does not stop the others; without any answer the capture fails with no_answer."""
    answers = []
    for protocol, command in commands:
        request = request_of(protocol, command)
        try:
            await link.send(request)
        except CommunicationError as error:
            if error.code == "resource_unavailable":
                raise CaptureError("unreachable") from None
            link.reset()
            answers.append(_entry(protocol, command, request, None, "no_answer"))
            continue
        frame, outcome = await _answer(link)
        answers.append(_entry(protocol, command, request, frame, outcome))
    if all(entry["answer"] is None for entry in answers):
        raise CaptureError("no_answer")
    flags = [entry.pop("hidden") for entry in answers]  # every entry loses the working key
    hidden = True in flags
    return {"answers": answers}, "checked", ["serial number"] if hidden else []
