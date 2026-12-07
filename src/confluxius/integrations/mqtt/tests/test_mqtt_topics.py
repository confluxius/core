import pytest

from confluxius.integrations.mqtt.topics import matches, valid_filter, valid_topic


@pytest.mark.parametrize(
    ("pattern", "topic", "expected"),
    [
        ("sport/tennis/player1/#", "sport/tennis/player1", True),
        ("sport/tennis/player1/#", "sport/tennis/player1/ranking", True),
        ("sport/#", "sport", True),
        ("sport/tennis/+", "sport/tennis/player1", True),
        ("sport/tennis/+", "sport/tennis/player1/ranking", False),
        ("sport/+", "sport", False),
        ("sport/+", "sport/", True),
        ("+/+", "/finance", True),
        ("/+", "/finance", True),
        ("+", "/finance", False),
        ("a/+/c", "a//c", True),
        ("#", "$SYS/broker/load", False),
        ("+/monitor/Clients", "$SYS/monitor/Clients", False),
        ("$SYS/#", "$SYS/broker/load", True),
        ("$SYS/monitor/+", "$SYS/monitor/Clients", True),
        ("a/b", "a/b", True),
        ("a/b", "A/b", False),
    ],
)
def test_matches(pattern, topic, expected):
    assert matches(pattern, topic) is expected


@pytest.mark.parametrize("pattern", ["#", "+", "a/#", "+/b/#", "/", "a//b", "$SYS/#"])
def test_valid_filters(pattern):
    assert valid_filter(pattern)


@pytest.mark.parametrize("pattern", ["", "a/#/b", "a#", "a/b#", "a/b+", "+a", "a\x00b"])
def test_invalid_filters(pattern):
    assert not valid_filter(pattern)


@pytest.mark.parametrize(
    ("topic", "valid"),
    [
        ("a/b", True),
        ("/", True),
        ("", False),
        ("a/+", False),
        ("a/#", False),
        ("a\x00", False),
        ("x" * 65535, True),
        ("x" * 65536, False),
    ],
)
def test_topics(topic, valid):
    assert valid_topic(topic) is valid
