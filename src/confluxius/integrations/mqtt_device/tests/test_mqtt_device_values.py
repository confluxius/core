from decimal import Decimal

import pytest

from confluxius.integrations.mqtt_device.values import Definition, ValueBook, extract


@pytest.mark.parametrize(
    ("payload", "path", "type", "expected"),
    [
        (b"1250", "", "number", (Decimal(1250), None)),
        (b" 41.5\n", "", "number", (Decimal("41.5"), None)),
        (b"heizen", "", "text", ("heizen", None)),
        (b'{"a":{"b":2}}', "a.b", "number", (Decimal(2), None)),
        (b'{"on":true}', "on", "text", ("true", None)),
        (b'{"temp":"41.5"}', "temp", "number", (Decimal("41.5"), None)),
        (b'{"temp":41.50}', "temp", "text", ("41.50", None)),
        (b"21,5", "", "number", (None, "not_a_number")),
        (b"1_000", "", "number", (None, "not_a_number")),
        (b"true", "", "number", (None, "not_a_number")),
        (b"NaN", "", "number", (None, "not_a_number")),
        (b"Infinity", "", "number", (None, "not_a_number")),
        (b'{"a":NaN}', "a", "number", (None, "not_a_number")),
        (b"1e1000000", "", "number", (None, "not_a_number")),
        (b'{"a":1e1000000}', "a", "number", (None, "not_a_number")),
        (b"9" * 5000, "", "number", (None, "not_a_number")),
        (b'{"a":' + b"9" * 5000 + b"}", "a", "number", (None, "not_json")),
        (b"\xff\xfe", "", "text", (None, "not_text")),
        (b"x", "a", "text", (None, "not_json")),
        (b"[" * 60000, "a", "text", (None, "not_json")),
        (b'{"a":1}', "b", "number", (None, "field_missing")),
        (b"[1]", "a", "number", (None, "field_missing")),
        (b'{"a":[1]}', "a", "number", (None, "not_a_number")),
        (b'{"a":{"b":1}}', "a", "text", (None, "field_missing")),
        (b'{"a":null}', "a", "text", (None, "field_missing")),
        (b"x" * 65537, "", "text", (None, "too_large")),
        (b"y" * 200, "", "text", ("y" * 128, None)),
    ],
)
def test_extract(payload, path, type, expected):
    assert extract(payload, path, type) == expected


def definition(key: str, timeout_minutes: int = 0) -> Definition:
    return Definition(key, key.upper(), f"t/{key}", "", "number", "", timeout_minutes)


def book(*definitions: Definition) -> ValueBook:
    return ValueBook(definitions or (definition("a"), definition("b", 1)))


def test_the_first_value_goes_out_at_once_and_an_equal_one_does_not():
    values = book()
    assert values.offer("a", 1, 0.0) is True
    assert values.current("a") == 1
    assert values.offer("a", 1, 5.0) is False


def test_a_change_within_a_second_waits_for_the_second_to_end():
    values = book()
    values.offer("a", 1, 0.0)
    assert values.offer("a", 2, 0.2) is False
    assert values.next_deadline() == 1.0
    assert values.due(0.9) == []
    assert values.due(1.0) == [("a", 2)]
    assert values.current("a") == 2
    assert values.next_deadline() is None


def test_only_the_last_of_several_changes_goes_out():
    values = book()
    values.offer("a", 1, 0.0)
    values.offer("a", 2, 0.2)
    values.offer("a", 3, 0.4)
    assert values.due(1.0) == [("a", 3)]


def test_a_value_that_returns_within_the_second_is_not_sent_again():
    values = book()
    values.offer("a", 1, 0.0)
    values.offer("a", 2, 0.2)
    values.offer("a", 1, 0.4)
    assert values.due(1.0) == []


def test_a_silent_value_runs_out():
    values = book()
    values.offer("b", 1, 0.0)
    assert values.next_deadline() == 60.0
    assert values.due(59.0) == []
    assert values.due(60.0) == [("b", None)]
    assert values.due(61.0) == []


def test_an_equal_message_starts_the_time_again():
    values = book()
    values.offer("b", 1, 0.0)
    values.offer("b", 1, 30.0)
    assert values.due(60.0) == []
    assert values.due(90.0) == [("b", None)]


def test_after_a_reset_the_same_value_goes_out_at_once():
    values = book()
    values.offer("a", 1, 0.0)
    values.offer("b", 1, 0.0)
    values.reset()
    assert values.next_deadline() is None
    assert values.current("a") is None
    assert values.offer("a", 1, 0.1) is True


@pytest.mark.parametrize("type", ["text", "number"])
def test_a_text_that_cannot_be_written_as_utf8_is_no_value(type):
    assert extract(rb'{"a":"\ud800"}', "a", type) == (None, "not_text")


@pytest.mark.parametrize("payload", [b"1." + b"0" * 60000, b"9" * 65])
def test_an_endless_number_is_no_value(payload):
    assert extract(payload, "", "number") == (None, "not_a_number")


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
def test_what_counts_as_a_number(text, number):
    assert (extract(text.encode(), "", "number")[0] is not None) == number
