"""The submission file: one JSON document, its shape and its limits. No I/O.

A file that is read is foreign input: `loads` refuses everything that does not have the shape."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from confluxius.submission.text import mask_query, scrub

FORMAT_VERSION = 1
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_SNAPSHOTS = 3
MAX_READINGS = 50  # per snapshot
MAX_REGISTERS = 2000  # per snapshot
CONNECTIONS = ("serial_listen", "modbus_tcp", "modbus_rtu", "http", "pi_query", "other")
READING_KINDS = ("counter", "power", "other")
STATES = ("checked", "unchecked")

NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?", re.ASCII)
_DEVICE = ("manufacturer", "model", "firmware", "type", "connection")
_NAME_PART = 40
_HOME_SUFFIXES = (".local", ".localhost", ".lan", ".home", ".internal", ".box", ".home.arpa")


class SubmissionError(Exception):
    """`code`: invalid_file, document_not_public, too_many_snapshots, file_too_large,
    connection_differs or no_registers."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _require(condition: object) -> None:
    if not condition:
        raise SubmissionError("invalid_file")


def _public(host: str) -> bool:
    """Whether a document address can be a public one; without asking the network. No IP
    address is: the file holds none, and a bare one is more likely the user's own."""
    try:
        ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        name = host.rstrip(".").lower()
        last = name.rpartition(".")[2]
        return "." in name and not last.isdigit() and not name.endswith(_HOME_SUFFIXES)
    return False


def _document(title: str, url: str) -> dict[str, str]:
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise SubmissionError("invalid_file") from None
    _require(parts.scheme in ("http", "https") and parts.netloc and "@" not in parts.netloc)
    if not host or not _public(host):
        raise SubmissionError("document_not_public")
    return {"title": scrub(title), "url": mask_query(url)[0]}


def new_submission(
    *,
    manufacturer: str,
    model: str,
    connection: str,
    created: str,
    program_version: str,
    firmware: str = "",
    device_type: str = "",
    documents: Sequence[tuple[str, str]] = (),
    note: str = "",
) -> dict[str, Any]:
    _require(connection in CONNECTIONS)
    device = {
        "manufacturer": scrub(manufacturer).strip(),
        "model": scrub(model).strip(),
        "firmware": scrub(firmware, version=True),
        "type": scrub(device_type),
        "connection": connection,
    }
    _require(device["manufacturer"] and device["model"])
    return {
        "format_version": FORMAT_VERSION,
        "created": created,
        "program_version": program_version,
        "device": device,
        "documents": [_document(title, url) for title, url in documents],
        "note": scrub(note),
        "snapshots": [],
        "anonymization": {"state": "checked", "replaced": []},
    }


def _reading(name: str, value: str, unit: str, kind: str) -> dict[str, str]:
    _require(kind in READING_KINDS)
    typed = value.strip()
    # a number stays as it was typed (a counter may have eight digits)
    return {
        "name": scrub(name),
        "value": typed if NUMBER.fullmatch(typed) else scrub(typed),
        "unit": scrub(unit),
        "kind": kind,
    }


def snapshot(
    *,
    taken_at: str,
    label: str,
    readings: Sequence[tuple[str, str, str, str]],
    data: dict[str, Any],
    state: str,
    replaced: Sequence[str] = (),
) -> dict[str, Any]:
    """One capture; `state` and `replaced` are folded into the file by `add_snapshot`."""
    _require(state in STATES and len(readings) <= MAX_READINGS)
    return {
        "taken_at": taken_at,
        "label": scrub(label),
        "readings": [_reading(*entry) for entry in readings],
        "data": data,
        "anonymization": {"state": state, "replaced": list(replaced)},
    }


def add_snapshot(doc: Mapping[str, Any], snap: Mapping[str, Any]) -> dict[str, Any]:
    """A new document with `snap` appended; `doc` stays as it is."""
    if len(doc["snapshots"]) >= MAX_SNAPSHOTS:
        raise SubmissionError("too_many_snapshots")
    entry = {key: value for key, value in snap.items() if key != "anonymization"}
    before, added = doc["anonymization"], snap["anonymization"]
    worst = "unchecked" if "unchecked" in (before["state"], added["state"]) else "checked"
    replaced = list(dict.fromkeys([*before["replaced"], *added["replaced"]]))
    result = {
        **doc,
        "snapshots": [*doc["snapshots"], entry],
        "anonymization": {"state": worst, "replaced": replaced},
    }
    dumps(result)
    return result


# a list of registers as `json.dumps` writes it with an indent: one whole number to a line
_REGISTERS = re.compile(r'("registers": \[)\n((?: +\d+,\n)* +\d+)\n( *)\]')
REGISTERS_PER_LINE = 10


def _register_lines(match: re.Match[str]) -> str:
    numbers = match.group(2).replace(",", " ").split()
    indent = match.group(3) + " "
    lines = [
        indent + ", ".join(numbers[at : at + REGISTERS_PER_LINE])
        for at in range(0, len(numbers), REGISTERS_PER_LINE)
    ]
    return "\n".join([match.group(1), ",\n".join(lines), match.group(3) + "]"])


def dumps(doc: Mapping[str, Any]) -> bytes:
    """The file as text: indented, with the registers ten to a line, so that 2000 of them are
    200 lines and not 2000."""
    text = _REGISTERS.sub(_register_lines, json.dumps(doc, ensure_ascii=False, indent=1))
    data = (text + "\n").encode("utf-8", "replace")
    if len(data) > MAX_FILE_BYTES:
        raise SubmissionError("file_too_large")
    return data


def _texts(value: object, keys: Sequence[str]) -> bool:
    return isinstance(value, dict) and all(isinstance(value.get(key), str) for key in keys)


def _check_snapshot(entry: object) -> None:
    _require(_texts(entry, ("taken_at", "label")))
    assert isinstance(entry, dict)
    _require(isinstance(entry.get("data"), dict))
    readings = entry.get("readings")
    _require(isinstance(readings, list) and len(readings) <= MAX_READINGS)
    blocks = entry["data"].get("blocks")
    registers = (
        [b.get("registers") for b in blocks if isinstance(b, dict)]
        if isinstance(blocks, list)
        else []
    )
    _require(sum(len(r) for r in registers if isinstance(r, list)) <= MAX_REGISTERS)
    for reading in readings:
        _require(_texts(reading, ("name", "value", "unit", "kind")))
        _require(reading["kind"] in READING_KINDS)


def _check(doc: object) -> None:
    _require(isinstance(doc, dict))
    assert isinstance(doc, dict)
    version = doc.get("format_version")
    _require(type(version) is int and version == FORMAT_VERSION)
    _require(_texts(doc, ("created", "program_version", "note")))
    _require(_texts(doc.get("device"), _DEVICE))
    device = doc["device"]
    _require(device["connection"] in CONNECTIONS and device["manufacturer"] and device["model"])
    documents = doc.get("documents")
    _require(isinstance(documents, list) and all(_texts(d, ("title", "url")) for d in documents))
    snapshots = doc.get("snapshots")
    _require(isinstance(snapshots, list) and len(snapshots) <= MAX_SNAPSHOTS)
    for entry in snapshots:
        _check_snapshot(entry)
    anonymization = doc.get("anonymization")
    _require(isinstance(anonymization, dict) and anonymization.get("state") in STATES)
    replaced = anonymization.get("replaced")
    _require(isinstance(replaced, list) and all(isinstance(item, str) for item in replaced))


def loads(data: bytes) -> dict[str, Any]:
    _require(len(data) <= MAX_FILE_BYTES)
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise SubmissionError("invalid_file") from None
    _check(doc)
    return doc


def suggested_name(doc: Mapping[str, Any]) -> str:
    """A file name from manufacturer and model: letters, digits, `-` and `_` only."""

    def part(text: str) -> str:
        kept = "".join(c for c in text if c.isalnum() or c in "-_")
        return kept[:_NAME_PART] or "unbekannt"

    device = doc["device"]
    return f"geraet-{part(device['manufacturer'])}-{part(device['model'])}.json"
