"""A submission file as readable text: everything it holds, for the person who made it."""

from __future__ import annotations

from collections.abc import Mapping


def _ascii(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def _hex_lines(raw: bytes) -> list[str]:
    """Bytes as hex, 32 to a line, with their printable characters beside."""
    return [
        f"    {raw[at : at + 32].hex(' ')}  |{_ascii(raw[at : at + 32])}|"
        for at in range(0, len(raw), 32)
    ]


def _capture_lines(capture: dict) -> list[str]:
    line = (
        f"  serial {capture['baudrate']} {capture['bytesize']}{capture['parity']}"
        f"{capture['stopbits']}, format {capture['format'] or 'unknown'}"
    )
    if "pieces" in capture:  # a timed capture: the pieces with their seconds, as stored
        suspect = (
            f", looks like wrong line settings ({capture['suspect']})"
            if capture.get("suspect")
            else ""
        )
        errors = capture.get("line_errors")
        counted = (
            "" if not errors else ", line errors " + " ".join(f"{k} {v}" for k, v in errors.items())
        )
        head = f"{line}, {len(capture['pieces'])} pieces{counted}{suspect}"
        return [head, *(f"    {piece}" for piece in capture["pieces"])]
    raw = bytes.fromhex(capture["hex"])
    return [f"{line}, {len(raw)} bytes", *_hex_lines(raw)]


def _block_lines(block: dict) -> list[str]:
    head = f"  {block['table']} {block['start']}+{block['count']}"
    if "registers" not in block:
        return [f"{head}: {block['error']} {block.get('exception') or ''}"]
    lines = [head]
    for at in range(0, len(block["registers"]), 8):
        piece = block["registers"][at : at + 8]
        text = _ascii(b"".join(r.to_bytes(2, "big") for r in piece))
        numbers = " ".join(str(r) for r in piece)
        lines.append(f"    {block['start'] + at:>5}: {numbers}  |{text}|")
    return lines


def _answer_lines(answer: dict) -> list[str]:
    checksum = f", checksum {answer['checksum']}" if answer["checksum"] else ""
    head = f"  {answer['protocol']} {answer['command']} -> {answer['outcome']}{checksum}"
    if answer["answer"] is None:
        return [head]
    return [head, *_hex_lines(bytes.fromhex(answer["answer"]))]


def _response_lines(response: dict) -> list[str]:
    lines = [f"  GET {response['path']} -> {response['status']} {response['error'] or ''}"]
    if response["body"] is not None:
        lines += [f"    {line}" for line in response["body"].splitlines()]
    return lines


def _data_lines(data: dict) -> list[str]:
    """Everything a snapshot holds, readable."""
    lines: list[str] = []
    if "sunspec_search" in data:  # older files do not say
        base = data.get("sunspec_base")
        lines.append(
            f"  SunSpec search: {data['sunspec_search']}"
            + (f" at {base}" if base is not None else "")
        )
    for key, shown in (
        ("captures", _capture_lines),
        ("blocks", _block_lines),
        ("answers", _answer_lines),
        ("responses", _response_lines),
    ):
        for item in data.get(key, []):
            lines += shown(item)
    return lines


def view(doc: Mapping) -> str:
    device, anonymization = doc["device"], doc["anonymization"]
    lines = [
        f"Device: {device['manufacturer']} {device['model']} ({device['type'] or 'type not given'})",
        f"Firmware: {device['firmware'] or '-'}   Connection: {device['connection']}",
        f"Made: {doc['created']} with confluxius {doc['program_version']}",
    ]
    lines += [f"Document: {d['title']} {d['url']}" for d in doc["documents"]]
    if doc["note"]:
        lines.append(f"Note: {doc['note']}")
    lines.append(f"Anonymisation: {anonymization['state']}")
    if anonymization["replaced"]:
        lines.append(f"Replaced: {', '.join(anonymization['replaced'])}")
    for number, entry in enumerate(doc["snapshots"], 1):
        lines.append(f"Snapshot {number}: {entry['label'] or '-'} ({entry['taken_at']})")
        lines += [
            f"  reading {r['name']} = {r['value']} {r['unit']} ({r['kind']})"
            for r in entry["readings"]
        ]
        try:
            lines += _data_lines(entry["data"])
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            lines.append("  (the data of this snapshot cannot be shown)")
    # a text of the file must not start a line of its own and pass for one of the program
    return "\n".join(" ".join(line.splitlines()) for line in lines)
