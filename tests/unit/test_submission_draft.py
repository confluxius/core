"""A draft: the captures kept in memory, and the file that is built from them."""

import pytest

from confluxius.submission import draft
from confluxius.submission.anonymize_data import Span
from confluxius.submission.capture_modbus import ModbusReading
from confluxius.submission.format import SubmissionError, dumps, loads
from confluxius.submission.view import view

FACTS = {"manufacturer": "Acme", "model": "Meter 5"}


def _block(registers, start=0):
    return {"table": "holding", "start": start, "count": len(registers), "registers": registers}


def _modbus(registers, *, base=None, ranges=True, readings=()):
    start = 0 if base is None else base
    reading = ModbusReading(1, (_block(registers, start),), base, ranges)
    return draft.Capture("t", "", tuple(readings), reading)


def _sunspec():
    image = [0x5375, 0x6E53, 1, 66] + [0] * 66
    image[52] = 0x4131  # serial number "A1"
    return _modbus(image, base=40000, ranges=False)


def _build(captures, connection="modbus_tcp", facts=FACTS, **options):
    return draft.build(
        facts, connection, captures, created="2026-12-05", program_version="1", **options
    )


def _registers(doc, snapshot=0):
    return doc["snapshots"][snapshot]["data"]["blocks"][0]["registers"]


def _code(action):
    with pytest.raises(SubmissionError) as error:
        action()
    return error.value.code


def test_blanking_a_range_overwrites_exactly_it():
    captures = [_modbus([1, 2, 3, 4])]
    blanked = _build(captures, edits=[draft.Edit(blank=(Span("holding", 1, 2),))])
    assert _registers(blanked) == [1, 0x5858, 0x5858, 4]
    assert _registers(_build(captures)) == [1, 2, 3, 4]


def test_keeping_a_replacement_brings_it_back_and_the_file_is_unchecked():
    plain = _build([_sunspec()])
    assert _registers(plain)[52] == 0x5858 and plain["anonymization"]["state"] == "checked"
    kept = _build([_sunspec()], edits=[draft.Edit(keep=(Span("holding", 40052, 1),))])
    assert _registers(kept)[52] == 0x4131 and kept["anonymization"]["state"] == "unchecked"


def test_a_dropped_capture_is_not_in_the_file_and_does_not_make_it_unchecked():
    captures = [_sunspec(), _modbus([7])]
    doc = _build(captures, edits=[draft.Edit(), draft.Edit(drop=True)])
    assert len(doc["snapshots"]) == 1 and doc["anonymization"]["state"] == "checked"
    assert loads(dumps(doc)) == doc


def test_words_go_from_texts_and_answers():
    body = '{"zimmer": "Mueller Keller", "v": 230}'
    data = {"responses": [{"path": "/mueller", "status": 200, "body": body, "error": None}]}
    capture = draft.Capture(
        "t",
        "bei Mueller",
        (("Zähler Mueller", "230,2", "V", "other"), ("Ort", "Mueller", "", "other")),
        (data, "checked", []),
    )
    facts = {
        **FACTS,
        "note": "von mueller",
        "document_title": "Mueller",
        "document_url": "https://example.org/mueller.pdf",
    }
    doc = _build([capture], "http", facts, words=["Mueller"])
    assert "mueller" not in dumps(doc).decode().lower()
    assert "words" in doc["anonymization"]["replaced"]
    assert doc["snapshots"][0]["readings"][0]["value"] == "230,2"
    assert data["responses"][0]["body"] == body  # the draft itself stays


def test_a_word_that_is_nowhere_is_not_reported():
    doc = _build([_modbus([1])], words=["Nirgends"])
    assert "words" not in doc["anonymization"]["replaced"]


def test_the_facts_are_scrubbed_and_the_document_checked():
    doc = _build([], "other", {**FACTS, "note": "unter 192.168.1.9"})
    assert "192.168" not in doc["note"] and doc["documents"] == []
    linked = _build([], "other", {**FACTS, "document_url": "https://example.org/a.pdf"})
    assert linked["documents"] == [{"title": "Anleitung", "url": "https://example.org/a.pdf"}]
    private = {**FACTS, "document_url": "http://nas/a.pdf"}
    assert _code(lambda: _build([], "other", private)) == "document_not_public"


@pytest.mark.parametrize(
    "edit", [draft.Edit(blank=(Span("holding", 0, 1),)), draft.Edit(keep=(Span("holding", 0, 1),))]
)
def test_registers_can_only_be_redacted_where_there_are_some(edit):
    capture = draft.Capture("t", "", (), ({"responses": []}, "checked", []))
    assert _code(lambda: _build([capture], "http", edits=[edit])) == "no_registers"


def test_the_view_shows_every_register():
    assert "17254" in view(_build([_modbus([17254])]))


def test_words_that_hit_the_marker_cannot_grow_a_text_without_limit():
    words = ["aaa", "ent", "fer", "rnt", "ntf", "tfe", "ern"]
    note = "aaaent" * 50
    doc = _build([], "other", {**FACTS, "note": note}, words=words)
    assert len(doc["note"]) <= 4 * len(note)
    assert "aaa" not in doc["note"]


def test_overlapping_words_are_both_removed_whole():
    doc = _build([], "other", {**FACTS, "note": "bei Hans Meier."}, words=["Hans M", "s meier"])
    assert doc["note"] == "bei [entfernt]."


def _answer(body, words):
    data = {"responses": [{"path": "/", "status": 200, "body": body, "error": None}]}
    doc = _build([draft.Capture("t", "", (), (data, "checked", []))], "http", words=words)
    return doc["snapshots"][0]["data"]["responses"][0]["body"]


def test_a_json_answer_stays_json_and_keeps_its_values():
    body = '{"on": true, "p": 12305.50, "e": "2305.5", "meter": 230, "room": "Keller 230"}'
    redacted = _answer(body, ["true", "230", "Keller"])
    assert redacted == (
        '{"on": true, "p": 12305.50, "e": "2305.5", "meter": "[entfernt]", '
        '"room": "[entfernt] [entfernt]"}'
    )


def test_a_text_answer_loses_the_word_everywhere():
    assert _answer("meter 12305 in Keller", ["230", "Keller"]) == "meter 1[entfernt]5 in [entfernt]"
