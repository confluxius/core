import pytest

from confluxius.integrations.mqtt.codec import encode_length
from confluxius.integrations.mqtt.protocol import MAX_PACKET, MqttProtocol
from confluxius.plugin_api import (
    Acknowledged,
    BrokerSettings,
    CommunicationError,
    Connected,
    Credentials,
    Delivered,
    Message,
    Pong,
    Refused,
    Skipped,
)


def proto(credentials=None):
    return MqttProtocol(BrokerSettings("cfx", 60, credentials))


def test_connect_without_login():
    assert proto().connect().hex() == "100f00044d5154540402003c0003636678"


def test_connect_with_login():
    packet = proto(Credentials("u", "p")).connect()
    assert packet.hex() == "101500044d51545404c2003c0003636678000175000170"


def test_connect_with_username_only():
    packet = proto(Credentials("u", "")).connect()
    assert packet.hex() == "101200044d5154540482003c00036366780001" + "75"


def test_connack_accepted_and_refused():
    p = proto()
    assert p.receive(bytes.fromhex("20020000")) == [Connected()]
    assert p.receive(bytes.fromhex("20020004")) == [Refused(4)]


def test_subscribe_asks_for_qos1_and_counts_packet_ids():
    p = proto()
    token, packet = p.subscribe(["a/+"])
    assert (token, packet.hex()) == (1, "820800010003612f2b01")
    assert p.subscribe(["b"])[0] == 2


def test_suback_reports_granted_qos():
    p = proto()
    p.subscribe(["a/+"])
    assert p.receive(bytes.fromhex("9003000101")) == [Acknowledged(1, (1,))]
    p.subscribe(["x"])
    assert p.receive(bytes.fromhex("9003000280")) == [Acknowledged(2, (0x80,))]


def test_suback_with_a_wrong_number_of_codes_is_frame_error():
    for body in ("9003000101", "900400010101"):
        p = proto()
        if body.startswith("9004"):
            p.subscribe(["a"])  # one filter, two codes
        else:
            p.subscribe(["a", "b"])  # two filters, one code
        with pytest.raises(CommunicationError) as raised:
            p.receive(bytes.fromhex(body))
        assert raised.value.code == "frame_error"


def test_unsubscribe_and_unsuback():
    p = proto()
    p.subscribe(["a/+"])
    token, packet = p.unsubscribe(["a/+"])
    assert (token, packet.hex()) == (2, "a20700020003612f2b")
    assert p.receive(bytes.fromhex("b0020002")) == [Acknowledged(2, ())]


def test_publish_qos0_and_qos1():
    p = proto()
    assert p.publish(Message("a/b", b"hi")) == (None, bytes.fromhex("30070003612f626869"))
    token, packet = p.publish(Message("a/b", b"hi", qos=1))
    assert packet.hex() == f"32090003612f62{token:04x}6869"


def test_retain_flag_on_publish():
    assert proto().publish(Message("a/b", b"hi", retain=True))[1].hex() == "31070003612f626869"


def test_incoming_qos0_and_qos1_with_puback():
    p = proto()
    assert p.receive(bytes.fromhex("30070003612f626869")) == [Delivered(Message("a/b", b"hi"), b"")]
    assert p.receive(bytes.fromhex("32090003612f6200056869")) == [
        Delivered(Message("a/b", b"hi", qos=1), bytes.fromhex("40020005"))
    ]


def test_retained_incoming_keeps_the_flag():
    [event] = proto().receive(bytes.fromhex("31070003612f626869"))
    assert event.message.retain is True


def test_packets_split_and_joined_across_calls():
    p = proto()
    data = bytes.fromhex("30070003612f626869" + "d000")
    assert p.receive(data[:4]) == []
    assert p.receive(data[4:]) == [Delivered(Message("a/b", b"hi"), b""), Pong()]


def test_puback_acknowledges_a_qos1_publish():
    p = proto()
    token, _ = p.publish(Message("t", b"", qos=1))
    assert p.receive(bytes([0x40, 0x02]) + token.to_bytes(2, "big")) == [Acknowledged(token, ())]


def test_ping_and_disconnect():
    assert proto().ping().hex() == "c000"
    assert proto().disconnect().hex() == "e000"


def test_invalid_utf8_topic_is_frame_error():
    expect_frame_error(bytes.fromhex("30050002c328") + b"x")


def test_wildcard_in_incoming_topic_is_frame_error():
    expect_frame_error(bytes.fromhex("30060003612f2b") + b"x")


def test_qos2_publish_and_broker_only_packets_are_frame_errors():
    expect_frame_error(bytes.fromhex("34090003612f6200056869"))  # QoS 2
    expect_frame_error(bytes.fromhex("820800010003612f2b01"))  # SUBSCRIBE
    expect_frame_error(bytes.fromhex("f000"))  # reserved type 15


def expect_frame_error(data):
    try:
        proto().receive(data)
    except CommunicationError as error:
        assert error.code == "frame_error"
    else:
        raise AssertionError("expected frame_error")


def test_oversized_publish_is_skipped_and_acknowledged():
    p = proto()
    size = MAX_PACKET + 1
    body = bytes.fromhex("000174") + bytes.fromhex("0007")  # Thema "t", Paketkennung 7
    payload = b"x" * (size - len(body))
    events = p.receive(bytes([0x32]) + encode_length(size) + body + payload[:1000])
    events += p.receive(payload[1000:])
    events += p.receive(bytes.fromhex("d000"))
    assert events == [Skipped(bytes.fromhex("40020007")), Pong()]


def test_qos2_publish_request_is_value_error():
    try:
        proto().publish(Message("t", b"", qos=2))
    except ValueError:
        return
    raise AssertionError("qos 2 must be refused")


def test_packet_ids_skip_ids_in_use_and_wrap():
    """after 65535 comes 1; an id that is still pending is skipped"""
    p = proto()
    first, _ = p.publish(Message("t", b"", qos=1))
    assert first == 1
    for expected in range(2, 65536):
        token, _ = p.publish(Message("t", b"", qos=1))
        assert token == expected
        p.receive(bytes([0x40, 0x02]) + token.to_bytes(2, "big"))
    # all but 1 are acknowledged: after 65535 the counter wraps and skips the pending 1
    assert p.subscribe(["a"])[0] == 2
    assert p.unsubscribe(["a"])[0] == 3


def test_oversized_qos0_publish_is_skipped_without_reply():
    p = proto()
    size = MAX_PACKET + 1
    events = p.receive(bytes([0x30]) + encode_length(size) + b"y" * 10)
    events += p.receive(b"y" * (size - 10) + bytes.fromhex("d000"))
    assert events == [Skipped(b""), Pong()]


def test_oversized_non_publish_packet_is_frame_error():
    expect_frame_error(bytes([0x90]) + encode_length(MAX_PACKET + 1))


def test_frame_error_does_not_leak_data():
    with pytest.raises(CommunicationError) as caught:
        proto().receive(bytes.fromhex("30060003612f2b") + b"secret")
    assert caught.value.code == "frame_error"
    assert "secret" not in str(caught.value) and "a/+" not in str(caught.value)


def test_adapter():
    from confluxius.integrations.mqtt.plugin import MqttAdapter

    adapter = MqttAdapter()
    assert isinstance(adapter.broker("mqtt", BrokerSettings("c", 30, None)), MqttProtocol)
    with pytest.raises(ValueError, match="unknown adapter"):
        adapter.broker("x", BrokerSettings("c", 30, None))
    with pytest.raises(CommunicationError) as caught:
        adapter.client("mqtt", None)
    assert caught.value.code == "not_transactional"


@pytest.mark.parametrize(
    "hexa",
    [
        "360a0003612f6200056869",  # QoS 3
        "9103000101",  # SUBACK with wrong flags
        "41020005",  # PUBACK with wrong flags
        "300400ff612f",  # topic length beyond remaining length
        "9003000103",  # SUBACK with invalid granted code
        "32070003612f620000",  # incoming QoS 1 with packet id 0
        "38070003612f626869",  # DUP on a QoS 0 publish
        "2003000000",  # CONNACK with wrong length
    ],
)
def test_malformed_packets_are_frame_errors(hexa):
    expect_frame_error(bytes.fromhex(hexa))


def test_oversized_qos1_skip_with_id_zero_is_frame_error():
    body = bytes.fromhex("0001740000")
    expect_frame_error(bytes([0x32]) + encode_length(MAX_PACKET + 1) + body)


@pytest.mark.parametrize("first", [0x34, 0x36])
def test_oversized_qos2_or_3_publish_is_frame_error(first):
    expect_frame_error(bytes([first]) + encode_length(MAX_PACKET + 1) + b"\x00\x01t")


def test_five_byte_length_through_receive_is_frame_error():
    expect_frame_error(bytes.fromhex("308080808001"))


def test_byte_by_byte_stream():
    p = proto()
    stream = bytes.fromhex("20020000" + "30070003612f626869" + "d000" + "32090003612f6200056869")
    events = []
    for byte in stream:
        events += p.receive(bytes([byte]))
    assert events == [
        Connected(),
        Delivered(Message("a/b", b"hi"), b""),
        Pong(),
        Delivered(Message("a/b", b"hi", qos=1), bytes.fromhex("40020005")),
    ]


def test_recovery_after_frame_error():
    p = proto()
    with pytest.raises(CommunicationError):
        p.receive(bytes.fromhex("f000"))
    assert p.receive(bytes.fromhex("d000")) == [Pong()]


def test_all_packet_ids_pending_is_runtime_error_not_value_error():
    p = proto()
    for _ in range(65535):
        p.publish(Message("t", b"", qos=1))
    for call in (
        lambda: p.publish(Message("t", b"", qos=1)),
        lambda: p.subscribe(["a"]),
        lambda: p.unsubscribe(["a"]),
    ):
        with pytest.raises(RuntimeError) as raised:
            call()
        assert not isinstance(raised.value, ValueError)


def test_encode_limits_do_not_consume_ids():
    p = proto()
    with pytest.raises(ValueError):
        p.subscribe(["é" * 32768])
    with pytest.raises(ValueError):
        p.unsubscribe(["é" * 32768])
    with pytest.raises(ValueError):
        p.publish(Message("é" * 32768, b"", qos=1))
    assert p.subscribe(["a"])[0] == 1


def test_connect_validation():
    with pytest.raises(ValueError):
        MqttProtocol(BrokerSettings("c", 70000, None)).connect()
    with pytest.raises(ValueError):
        MqttProtocol(BrokerSettings("c", -1, None)).connect()
    with pytest.raises(ValueError):
        proto(Credentials("u\x00", "p")).connect()
    with pytest.raises(ValueError):
        proto(Credentials("u", "p\x00")).connect()


def test_connect_password_without_username_sets_both_flags():
    packet = proto(Credentials("", "p")).connect()
    assert packet[9] == 0xC2
    assert packet.endswith(bytes.fromhex("0000" + "000170"))


def test_ack_of_the_wrong_kind_is_frame_error():
    p = proto()
    token, _ = p.subscribe(["a"])
    with pytest.raises(CommunicationError) as caught:
        p.receive(bytes([0x40, 0x02]) + token.to_bytes(2, "big"))
    assert caught.value.code == "frame_error"


def test_large_reserved_packet_is_rejected_before_buffering():
    p = proto()
    with pytest.raises(CommunicationError):
        p.receive(bytes([0xF0]) + encode_length(1000) + b"x")
    assert p._buffer == bytearray()


WILL = Message("confluxius/status", b"offline", qos=1, retain=True)


def test_connect_with_will():
    packet = MqttProtocol(BrokerSettings("cfx", 60, None, will=WILL)).connect()
    will = "0011" + b"confluxius/status".hex() + "0007" + b"offline".hex()
    body = "00044d51545404" + "2e" + "003c" + "0003636678" + will
    assert packet.hex() == "10" + encode_length(len(body) // 2).hex() + body


def test_connect_with_will_and_login_puts_the_will_first():
    settings = BrokerSettings("cfx", 60, Credentials("u", "p"), will=WILL)
    packet = MqttProtocol(settings).connect()
    assert packet[9] == 0xEE  # user, password, will retain, will qos 1, will, clean session
    assert packet.endswith(b"offline" + bytes.fromhex("000175000170"))


def test_connect_without_will_is_unchanged():
    assert proto().connect().hex() == "100f00044d5154540402003c0003636678"


def test_will_with_qos2_or_invalid_topic_is_rejected():
    with pytest.raises(ValueError):
        MqttProtocol(BrokerSettings("c", 60, None, will=Message("a", b"x", qos=2))).connect()
    with pytest.raises(ValueError):
        MqttProtocol(BrokerSettings("c", 60, None, will=Message("a/#", b"x"))).connect()


def test_a_released_packet_id_can_be_used_again():
    p = proto()
    first, _ = p.publish(Message("t", b"v", qos=1))
    p.release(first)
    for _ in range(65534):
        token, _ = p.publish(Message("t", b"v", qos=1))
        p.release(token)
    again, _ = p.publish(Message("t", b"v", qos=1))
    assert again == first
