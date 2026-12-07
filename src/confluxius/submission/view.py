"""A submission file as readable text: everything it holds, for the person who made it."""

from __future__ import annotations

from collections.abc import Mapping


def _ascii(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def _data_lines(data: dict) -> list[str]:
    """Everything a snapshot holds, readable."""
    lines: list[str] = []
    for capture in data.get("captures", []):
        raw = bytes.fromhex(capture["hex"])
        lines.append(
            f"  serial {capture['baudrate']} {capture['bytesize']}{capture['parity']}"
            f"{capture['stopbits']}, format {capture['format'] or 'unknown'}, {len(raw)} bytes"
        )
        for at in range(0, len(raw), 32):
            piece = raw[at : at + 32]
            lines.append(f"    {piece.hex(' ')}  |{_ascii(piece)}|")
    for block in data.get("blocks", []):
        head = f"  {block['table']} {block['start']}+{block['count']}"
        if "registers" not in block:
            lines.append(f"{head}: {block['error']} {block.get('exception') or ''}")
            continue
        lines.append(head)
        for at in range(0, len(block["registers"]), 8):
            piece = block["registers"][at : at + 8]
            text = _ascii(b"".join(r.to_bytes(2, "big") for r in piece))
            numbers = " ".join(str(r) for r in piece)
            lines.append(f"    {block['start'] + at:>5}: {numbers}  |{text}|")
    for response in data.get("responses", []):
        lines.append(f"  GET {response['path']} -> {response['status']} {response['error'] or ''}")
        if response["body"] is not None:
            lines += [f"    {line}" for line in response["body"].splitlines()]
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
