"""The submission file: its shape, its limits and what the free text loses."""

import copy
import json

import pytest

from confluxius.submission.format import (
    MAX_FILE_BYTES,
    SubmissionError,
    add_snapshot,
    dumps,
    loads,
    new_submission,
    snapshot,
    suggested_name,
)


def _doc(**changes):
    values = {
        "manufacturer": "Acme",
        "model": "Meter 5",
        "connection": "modbus_tcp",
        "created": "2026-12-05",
        "program_version": "1.0",
    }
    return new_submission(**{**values, **changes})


def _snap(data=None, state="checked", replaced=()):
    return snapshot(
        taken_at="2026-12-05T10:00:00+00:00",
        label="Wasserkocher an",
        readings=[("Zaehler", "12345678", "kWh", "counter")],
        data=data or {},
        state=state,
        replaced=replaced,
    )


def _code(action):
    with pytest.raises(SubmissionError) as error:
        action()
    return error.value.code


def test_round_trip():
    doc = add_snapshot(_doc(documents=[("Anleitung", "https://example.org/a.pdf")]), _snap())
    assert loads(dumps(doc)) == doc


def test_the_state_of_the_file_is_the_worst_of_its_snapshots():
    doc = add_snapshot(_doc(), _snap(replaced=["a"]))
    assert doc["anonymization"] == {"state": "checked", "replaced": ["a"]}
    doc = add_snapshot(doc, _snap(state="unchecked", replaced=["a", "b"]))
    doc = add_snapshot(doc, _snap())
    assert doc["anonymization"] == {"state": "unchecked", "replaced": ["a", "b"]}


def test_a_fourth_snapshot_is_refused():
    doc = _doc()
    for _ in range(3):
        doc = add_snapshot(doc, _snap())
    assert _code(lambda: add_snapshot(doc, _snap())) == "too_many_snapshots"


def test_a_snapshot_that_makes_the_file_too_large_is_refused():
    doc = _doc()
    before = copy.deepcopy(doc)
    assert _code(lambda: add_snapshot(doc, _snap(data={"x": "y" * 3_000_000}))) == "file_too_large"
    assert doc == before


def _broken(change):
    document = json.loads(dumps(add_snapshot(_doc(), _snap())))
    change(document)
    return json.dumps(document).encode()


@pytest.mark.parametrize(
    "data",
    [
        b"x",
        b"[]",
        b"\xff\xfe",
        b"[" * 100_000,
        b" " * (MAX_FILE_BYTES + 1),
        _broken(lambda d: d.update(format_version=2)),
        _broken(lambda d: d.update(format_version=True)),
        _broken(lambda d: d["device"].update(connection="usb")),
        _broken(lambda d: d["device"].pop("model")),
        _broken(lambda d: d.update(snapshots={})),
        _broken(lambda d: d["snapshots"][0].pop("data")),
        _broken(lambda d: d["snapshots"][0]["readings"][0].update(value=5)),
        _broken(lambda d: d["anonymization"].update(state="maybe")),
        _broken(lambda d: d.update(snapshots=d["snapshots"] * 4)),
    ],
)
def test_a_damaged_file_is_refused(data):
    assert _code(lambda: loads(data)) == "invalid_file"


def test_free_text_is_scrubbed_but_numbers_stay():
    doc = _doc(note="unter 10.0.0.5", firmware="1.2.3.4")
    assert doc["note"] == "unter [entfernt]" and doc["device"]["firmware"] == "1.2.3.4"
    snap = snapshot(
        taken_at="t",
        label="an 10.0.0.5",
        readings=[("Zaehler", "12345678", "kWh", "counter"), ("Nr", "AB12345678", "", "other")],
        data={},
        state="checked",
    )
    assert snap["label"] == "an [entfernt]"
    assert [r["value"] for r in snap["readings"]] == ["12345678", "[entfernt]"]


@pytest.mark.parametrize("url", ["ftp://example.org/a", "https://a:b@example.org/x", "a.pdf"])
def test_a_document_link_must_be_a_plain_web_address(url):
    assert _code(lambda: _doc(documents=[("x", url)])) == "invalid_file"


@pytest.mark.parametrize("kind", ["", "watt"])
def test_an_unknown_reading_kind_is_refused(kind):
    assert (
        _code(
            lambda: snapshot(
                taken_at="t", label="", readings=[("a", "1", "", kind)], data={}, state="checked"
            )
        )
        == "invalid_file"
    )


def test_the_suggested_name_keeps_letters_and_digits_only():
    doc = _doc(manufacturer="Sch/üco:", model="..\\X 1")
    assert suggested_name(doc) == "geraet-Schüco-X1.json"


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.178.20/m.pdf",
        "http://[fe80::1]/m.pdf",
        "http://127.0.0.1/m.pdf",
        "http://93.184.216.34/m.pdf",
        "http://nas/m.pdf",
        "http://nas.local/m.pdf",
        "http://wr.fritz.box/m.pdf",
    ],
)
def test_a_document_in_the_home_network_is_refused(url):
    assert _code(lambda: _doc(documents=[("x", url)])) == "document_not_public"


def test_secrets_in_a_document_address_are_masked():
    doc = _doc(documents=[("x", "https://example.org/get?token=abc123&file=m.pdf")])
    assert doc["documents"][0]["url"] == "https://example.org/get?token=XXX&file=m.pdf"


@pytest.mark.parametrize("readings,registers", [(51, 1), (1, 2001)], ids=["readings", "registers"])
def test_a_file_with_more_than_a_capture_can_hold_is_refused(readings, registers):
    reading = {"name": "a", "value": "1", "unit": "", "kind": "other"}
    block = {"table": "input", "start": 0, "count": registers, "registers": [1] * registers}
    doc = add_snapshot(_doc(), _snap())
    doc["snapshots"][0]["readings"] = [reading] * readings
    doc["snapshots"][0]["data"] = {"blocks": [block]}
    assert _code(lambda: loads(dumps(doc))) == "invalid_file"


def test_a_file_of_a_pi_capture_loads():
    answer = {"protocol": "pi30", "command": "QPI", "request": "515049beac0d", "answer": None}
    data = {"answers": [{**answer, "text": None, "checksum": None, "outcome": "no_answer"}]}
    doc = add_snapshot(_doc(connection="pi_query"), _snap(data))
    assert loads(dumps(doc))["device"]["connection"] == "pi_query"


def test_registers_are_written_ten_to_a_line():
    blocks = [{"table": "input", "start": 0, "count": 25, "registers": list(range(25))}]
    doc = add_snapshot(_doc(), _snap({"unit": 1, "blocks": blocks, "sunspec_base": None}))
    text = dumps(doc).decode()
    assert '"registers": [\n' in text
    assert "\n       0, 1, 2, 3, 4, 5, 6, 7, 8, 9,\n" in text
    assert "\n       20, 21, 22, 23, 24\n      ]" in text
    assert loads(dumps(doc)) == doc


def test_other_lists_keep_one_entry_to_a_line():
    doc = add_snapshot(_doc(), _snap({"answers": [1, 2]}))
    assert '"answers": [\n     1,\n     2\n    ]' in dumps(doc).decode()
