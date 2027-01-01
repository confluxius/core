import pytest

from confluxius.plugin_api import (
    API_VERSION,
    COMMUNICATION_CODES,
    Acknowledged,
    BrokerSettings,
    CommunicationError,
    Connected,
    Credentials,
    Delivered,
    HttpResponse,
    Message,
    Pong,
    Priority,
    ProtocolAdapter,
    Refused,
    Secret,
    Skipped,
)


def test_api_version():
    assert API_VERSION == "0.33.4"


def test_codes_include_the_broker_codes():
    assert {"not_a_broker", "subscription_refused"} <= COMMUNICATION_CODES
    assert len(COMMUNICATION_CODES) == 22


def test_message_hides_its_payload_in_repr():
    message = Message("a/b", b"secret-payload", qos=1, retain=True)
    assert "secret-payload" not in repr(message)
    assert message.topic == "a/b" and message.qos == 1 and message.retain


def test_broker_settings_hide_credentials():
    settings = BrokerSettings("cid", 60, Credentials("user", "pw"))
    assert "user" not in repr(settings) and "pw" not in repr(settings)


def test_events_are_plain_values():
    message = Message("t", b"x")
    delivered = Delivered(message, b"")
    assert Delivered(message, b"") == delivered
    assert Acknowledged(3, (1, 0x80)).granted == (1, 0x80)
    assert Refused(5).reason == 5
    assert Connected() == Connected() and Pong() == Pong() and Skipped() == Skipped()


def test_protocol_adapter_broker_is_optional():
    class OnlyTransactions(ProtocolAdapter):
        def client(self, adapter, link):
            return object()

    try:
        OnlyTransactions().broker("x", BrokerSettings("c", 60, None))
    except NotImplementedError:
        pass
    else:
        raise AssertionError("broker() must raise NotImplementedError by default")


def test_new_codes_are_known():
    for code in ("connection_closed", "response_too_large"):
        assert CommunicationError(code).code == code


def test_credentials_hide_the_password():
    credentials = Credentials("admin", Secret("geheim"))
    assert "geheim" not in repr(credentials)
    assert "admin" not in repr(credentials)
    assert credentials.password.reveal() == "geheim"


def test_http_response_header_and_json():
    response = HttpResponse(200, "OK", (("content-type", "application/json"),), b'{"a": 1}')
    assert response.header("Content-Type") == "application/json"
    assert response.header("x-missing") is None
    assert response.json() == {"a": 1}


def test_http_response_json_rejects_invalid_json():
    with pytest.raises(ValueError):
        HttpResponse(200, "OK", (), b"<html>").json()


def test_http_response_header_values_keeps_all_lines_and_repr_hides_the_body():
    response = HttpResponse(
        401,
        "Unauthorized",
        (("www-authenticate", "Basic"), ("www-authenticate", "Digest")),
        b"geheim",
    )
    assert response.header_values("WWW-Authenticate") == ("Basic", "Digest")
    assert "geheim" not in repr(response)
    assert "Digest" not in repr(response)


def test_priorities_order_control_first():
    assert sorted(Priority) == [
        Priority.CONTROL,
        Priority.MANUAL,
        Priority.SCHEDULED,
        Priority.MAINTENANCE,
    ]
    assert int(Priority.CONTROL) == 0 and int(Priority.MAINTENANCE) == 3


def test_communication_error_carries_code_and_params_only():
    error = CommunicationError("device_blocked", retry_in=10.0)
    assert error.code == "device_blocked" and error.params == {"retry_in": 10.0}
    assert str(error) == "device_blocked {'retry_in': 10.0}"


def test_unknown_communication_code_is_rejected():
    with pytest.raises(ValueError):
        CommunicationError("something_else")


def test_codes_are_exactly_the_planned_ones():
    assert COMMUNICATION_CODES == {
        "auth_failed",
        "auth_required",
        "closed",
        "connect_failed",
        "connection_closed",
        "device_blocked",
        "device_exception",
        "device_not_found",
        "frame_error",
        "invalid_address",
        "not_a_broker",
        "not_a_stream",
        "not_multicast",
        "not_transactional",
        "overdue",
        "queue_timeout",
        "resource_unavailable",
        "response_timeout",
        "response_too_large",
        "stream_busy",
        "subscription_refused",
        "transaction_limit",
    }


def test_protocol_adapter_needs_client_but_not_setup():
    class Incomplete(ProtocolAdapter):
        pass

    class Complete(ProtocolAdapter):
        def client(self, adapter, link):
            return link

    with pytest.raises(TypeError):
        Incomplete()
    assert Complete().client("x", "link") == "link"
