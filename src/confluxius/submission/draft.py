"""The captures of one device while the person still works on them, and the file that follows
from them, the typed facts and the redactions. No I/O; a draft is kept in memory only."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from confluxius.submission.anonymize_data import Span, is_json
from confluxius.submission.capture_modbus import ModbusReading, modbus_result
from confluxius.submission.format import (
    NUMBER,
    SubmissionError,
    add_snapshot,
    dumps,
    new_submission,
    snapshot,
)
from confluxius.submission.text import REMOVED, remove_words

DOCUMENT_TITLE = "Anleitung"


@dataclass(frozen=True)
class Capture:
    taken_at: str
    label: str
    readings: tuple[tuple[str, str, str, str], ...]
    # registers as read, or the data, state and replacements of any other kind
    result: ModbusReading | tuple[dict, str, list[str]]


@dataclass(frozen=True)
class Edit:
    """What the person changed about one capture."""

    drop: bool = False
    blank: tuple[Span, ...] = ()
    keep: tuple[Span, ...] = ()


def _snapshot(capture: Capture, edit: Edit) -> dict[str, Any]:
    if isinstance(capture.result, ModbusReading):
        data, state, replaced = modbus_result(capture.result, blank=edit.blank, keep=edit.keep)
    elif edit.blank or edit.keep:
        raise SubmissionError("no_registers")  # nothing a range could redact
    else:
        data, state, replaced = deepcopy(capture.result)
    return snapshot(
        taken_at=capture.taken_at,
        label=capture.label,
        readings=capture.readings,
        data=data,
        state=state,
        replaced=replaced,
    )


# a string or a number of a JSON text; outside of strings, digits only occur in numbers
_JSON_VALUE = re.compile(r'"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?')


def _redact_answer(body: str, words: Sequence[str]) -> str:
    """The words taken out of a device's answer. In JSON, so that it can still be evaluated:
    only strings and numbers are touched, and a number (also one in a string) goes only if a
    word is the whole of it, never because a word is a part of a measured value."""
    if not is_json(body):
        return remove_words(body, words)
    whole = {word.strip() for word in words}

    def value(found: re.Match[str]) -> str:
        token = found.group()
        quoted = token.startswith('"')
        text = token[1:-1] if quoted else token
        if not quoted or NUMBER.fullmatch(text):
            return f'"{REMOVED}"' if text in whole else token
        return f'"{remove_words(text, words)}"'

    result = _JSON_VALUE.sub(value, body)
    # a word that is a part of an escape sequence would break it: then the word goes anyway
    return result if is_json(result) else remove_words(body, words)


def _clean(holder: dict, words: Sequence[str], *keys: str) -> bool:
    """Take the words out of the texts under `keys`; True if one was there."""
    found = False
    for key in keys:
        text = holder.get(key)
        if isinstance(text, str):
            holder[key] = remove_words(text, words)
            found = found or holder[key] != text
    return found


def _redact_response(response: dict, words: Sequence[str]) -> bool:
    found = _clean(response, words, "path")
    body = response.get("body")
    if isinstance(body, str):
        response["body"] = _redact_answer(body, words)
        found = found or response["body"] != body
    return found


def _redact_snapshot(entry: dict, words: Sequence[str]) -> bool:
    found = _clean(entry, words, "label")
    for reading in entry["readings"]:
        found |= _clean(reading, words, "name", "unit")
        if not NUMBER.fullmatch(reading["value"]):
            found |= _clean(reading, words, "value")
    for response in entry["data"].get("responses", []):
        found |= _redact_response(response, words)
    return found


def _redact(doc: dict[str, Any], words: Sequence[str]) -> bool:
    """Take the words out of every text a person or a device wrote; True if one was there."""
    found = _clean(doc["device"], words, "manufacturer", "model", "firmware", "type")
    found |= _clean(doc, words, "note")
    for document in doc["documents"]:
        found |= _clean(document, words, "title", "url")
    for entry in doc["snapshots"]:
        found |= _redact_snapshot(entry, words)
    return found


def build(
    facts: Mapping[str, str],
    connection: str,
    captures: Sequence[Capture],
    *,
    edits: Sequence[Edit] = (),
    words: Sequence[str] = (),
    created: str,
    program_version: str,
) -> dict[str, Any]:
    """The submission file. `edits` belong to the captures in order; a missing one changes
    nothing."""
    url = facts.get("document_url", "")
    title = facts.get("document_title", "") or DOCUMENT_TITLE
    doc = new_submission(
        manufacturer=facts.get("manufacturer", ""),
        model=facts.get("model", ""),
        connection=connection,
        created=created,
        program_version=program_version,
        firmware=facts.get("firmware", ""),
        device_type=facts.get("device_type", ""),
        documents=[(title, url)] if url else [],
        note=facts.get("note", ""),
    )
    for index, capture in enumerate(captures):
        edit = edits[index] if index < len(edits) else Edit()
        if not edit.drop:
            doc = add_snapshot(doc, _snapshot(capture, edit))
    if words and _redact(doc, words):
        doc["anonymization"]["replaced"].append("words")
        dumps(doc)  # the limit holds for the redacted file too
    return doc
