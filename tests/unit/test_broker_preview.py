"""What is shown of the heard messages, and that the device reads it the same way."""

import pytest

from confluxius.broker_preview import preview
from confluxius.integrations.mqtt_device.values import extract

PAYLOADS = {
    "a/number": b" 41.5\n",
    "a/word": b"heizen",
    "a/json": b'{"t": 1.50, "n": {"on": true, "m": "aus", "s": "12"}, "l": [1], "z": null, "x.y": 1}',
    "a/long": b"y" * 200,
    "a/binary": b"\xff\xfe",
    "a/huge": b"1e1000000",
    "a/list": b"[1, 2]",
}


def shown(topic):
    return next(row for row in preview(heard()) if row["topic"] == topic)


def heard():
    return {topic: (payload, False) for topic, payload in PAYLOADS.items()}


def test_rows_are_sorted_by_topic_and_carry_the_flag():
    rows = preview({"b": (b"1", True), "a": (None, False)})
    assert [(r["topic"], r["retained"]) for r in rows] == [("a", False), ("b", True)]
    assert rows[0] == {"topic": "a", "retained": False, "text": None, "type": None, "fields": []}


@pytest.mark.parametrize(
    ("topic", "text", "type"),
    [
        ("a/number", "41.5", "number"),
        ("a/word", "heizen", "text"),
        ("a/long", "y" * 128, "text"),
        ("a/binary", None, None),
        ("a/huge", "1e1000000", "text"),
    ],
)
def test_the_whole_payload(topic, text, type):
    row = shown(topic)
    assert (row["text"], row["type"], row["fields"]) == (text, type, [])


def test_a_json_object_offers_its_fields():
    row = shown("a/json")
    assert row["type"] is None
    assert row["fields"] == [
        {"path": "t", "value": "1.50", "type": "number"},
        {"path": "n.on", "value": "true", "type": "text"},
        {"path": "n.m", "value": "aus", "type": "text"},
        {"path": "n.s", "value": "12", "type": "number"},
    ]


def test_a_list_offers_nothing_to_take():
    assert (shown("a/list")["type"], shown("a/list")["fields"]) == (None, [])


def test_at_most_fifty_fields_and_no_endless_nesting():
    wide = ("{" + ",".join(f'"f{i}": {i}' for i in range(80)) + "}").encode()
    deep = b'{"a":' * 3000 + b"1" + b"}" * 3000
    rows = preview({"deep": (deep, False), "wide": (wide, False)})
    assert rows[0]["fields"] == []
    assert len(rows[1]["fields"]) == 50


def test_preview_paths_agree_with_the_plugin():
    for row in preview(heard()):
        payload = PAYLOADS[row["topic"]]
        offered = [("", row["text"], row["type"])] if row["type"] else []
        offered += [(f["path"], f["value"], f["type"]) for f in row["fields"]]
        for path, value, type in offered:
            found, reason = extract(payload, path, type)
            assert (str(found), reason) == (value, None), (row["topic"], path)


def test_a_surrogate_is_never_shown():
    payload = rb'{"a":"\ud800","\ud801":1,"b":2}'
    (row,) = preview({"t": (payload, False)})
    assert [f["path"] for f in row["fields"]] == ["b"]


def test_an_endless_number_is_no_number():
    (row,) = preview({"t": (b"1." + b"0" * 60000, False)})
    assert row["type"] == "text" and len(row["text"]) == 128


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("1", True),
        ("-1.5", True),
        ("+.5", True),
        ("2.", True),
        ("1e5", True),
        ("1.5E-3", True),
        ("1e", False),
        ("e5", False),
        ("1e5e5", False),
        ("1e1.5", False),
        (".", False),
        ("1_000", False),
        ("nan", False),
        ("١٢", False),  # digits of another script
    ],
)
def test_what_the_preview_takes_for_a_number(text, number):
    (row,) = preview({"t": (text.encode(), False)})
    assert (row["type"] == "number") == number
