import pytest

from confluxius.integrations.mqtt.codec import decode_length, encode_length, encode_string
from confluxius.plugin_api import CommunicationError

VECTORS = [
    (0, "00"),
    (127, "7f"),
    (128, "8001"),
    (16383, "ff7f"),
    (16384, "808001"),
    (2097151, "ffff7f"),
    (2097152, "80808001"),
    (268435455, "ffffff7f"),
]


@pytest.mark.parametrize(("value", "hexa"), VECTORS)
def test_remaining_length_round_trip(value, hexa):
    assert encode_length(value).hex() == hexa
    assert decode_length(bytes.fromhex(hexa), 0) == (value, len(hexa) // 2)


def test_incomplete_length_is_none():
    assert decode_length(bytes.fromhex("8080"), 0) is None


def test_remaining_length_of_five_bytes_is_frame_error():
    with pytest.raises(CommunicationError) as caught:
        decode_length(bytes.fromhex("8080808001"), 0)
    assert caught.value.code == "frame_error"


def test_string_is_length_prefixed_utf8():
    assert encode_string("MQTT").hex() == "00044d515454"
