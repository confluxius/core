"""Testing a broker and listening to its topics, for the setup of an MQTT device."""

# ruff: noqa: F401, F811 - the imported fixture is meant to be named like that

import asyncio
import logging

import pytest
from test_setup_service import SETTINGS, loaded

from confluxius import setup_service
from confluxius.core.clock import SystemClock
from confluxius.core.tool_errors import ToolError
from confluxius.integrations.mqtt.protocol import MqttProtocol
from confluxius.platform.generic import GenericPlatform
from confluxius.plugin_api import BrokerSettings, Credentials, Secret
from confluxius.setup_service import SetupService
from confluxius.simulator.mqtt import MqttBroker
from confluxius.transports.tcp import TcpTransport

PASSWORD = "sehr-geheim-4711"


@pytest.fixture(autouse=True)
def short(monkeypatch):
    monkeypatch.setattr(setup_service, "LISTEN_SECONDS", 0.5)


def service_with(loaded, tmp_path, **extra):
    candidates, translator = loaded

    async def ports():
        return []

    async def netcheck(host, port, **options):
        if host == "8.8.8.8":
            raise ToolError("address_not_allowed")
        return "127.0.0.1"

    (tmp_path / "config").mkdir(exist_ok=True)
    dial = extra.pop("dial_broker", None)
    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: SETTINGS,
        clock=extra.pop("clock", SystemClock()),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        netcheck=netcheck,
        broker=lambda name, wanted: MqttProtocol(wanted),
        **extra,
    )
    if dial is not None:
        service.dial_broker = dial
    return service


def resource(port, password=PASSWORD):
    return {
        "kind": "mqtt",
        "host": "broker.lan",
        "port": port,
        "username": "u",
        "password": password,
    }


def at_broker(body):
    async def scenario():
        broker = MqttBroker(username="u", password=PASSWORD)
        port = await broker.start("127.0.0.1", 0)
        try:
            return await body(broker, port)
        finally:
            await broker.close()

    return asyncio.run(scenario())


def refused(coroutine):
    with pytest.raises(ToolError) as caught:
        asyncio.run(coroutine)
    return caught.value.code


@pytest.mark.parametrize(("password", "answer"), [(PASSWORD, None), ("falsch", "auth_failed")])
def test_the_connection_test_of_a_broker(loaded, tmp_path, password, answer):
    service = service_with(loaded, tmp_path)

    async def body(broker, port):
        return await service.broker_test({"resource": resource(port, password)})

    assert at_broker(body) == {"ok": answer is None, "problem": answer}


def test_listening_shows_what_arrives_and_logs_none_of_it(loaded, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    service = service_with(loaded, tmp_path)

    async def body(broker, port):
        broker.retained["geheim/thema"] = (b'{"t": 4711}', 0)
        return await service.broker_topics({"filter": "geheim/#", "resource": resource(port)})

    answer = at_broker(body)
    assert (answer["ok"], answer["problem"], answer["truncated"]) == (True, None, False)
    assert answer["topics"] == [
        {
            "topic": "geheim/thema",
            "retained": True,
            "text": '{"t": 4711}',
            "type": None,
            "fields": [{"path": "t", "value": "4711", "type": "number"}],
        }
    ]
    assert "geheim" not in caplog.text and "4711" not in caplog.text


@pytest.mark.parametrize("topic_filter", ["a/#/b", "", "a+", 7, "x" * 257])
def test_an_unusable_filter_is_refused(loaded, tmp_path, topic_filter):
    service = service_with(loaded, tmp_path)
    draft = {"filter": topic_filter, "resource": resource(1883)}
    assert refused(service.broker_topics(draft)) == "invalid_filter"


@pytest.mark.parametrize(
    "draft",
    [
        {},
        {"filter": "a"},
        {"filter": "a", "id": "wp", "resource": {}},
        {"filter": "a", "resource": {"kind": "http", "host": "broker.lan"}},
    ],
)
def test_a_malformed_request_is_refused(loaded, tmp_path, draft):
    service = service_with(loaded, tmp_path)
    assert refused(service.broker_topics(draft)) == "invalid_parameter"


def test_the_address_rules_of_the_connection_test_apply(loaded, tmp_path):
    service = service_with(loaded, tmp_path)
    outside = {"kind": "mqtt", "host": "8.8.8.8"}
    assert refused(service.broker_test({"resource": outside})) == "address_not_allowed"
    draft = {"filter": "#", "resource": outside}
    assert refused(service.broker_topics(draft)) == "address_not_allowed"


def test_one_test_or_listening_at_a_time(loaded, tmp_path):
    service = service_with(loaded, tmp_path)

    async def body(broker, port):
        first = asyncio.ensure_future(
            service.broker_topics({"filter": "#", "resource": resource(port)})
        )
        await asyncio.sleep(0.1)
        assert service.testing
        with pytest.raises(ToolError) as caught:
            await service.broker_test({"resource": resource(port)})
        await first
        assert not service.testing
        return caught.value.code

    assert at_broker(body) == "setup_busy"


def test_an_instance_that_does_not_run_is_not_found(loaded, tmp_path):
    service = service_with(loaded, tmp_path, dial_broker=lambda instance: None)
    assert refused(service.broker_topics({"filter": "#", "id": "wp"})) == "not_found"


def test_an_instance_is_heard_over_a_connection_of_its_own(loaded, tmp_path):
    async def body(broker, port):
        broker.retained["haus/a"] = (b"7", 0)
        clock = SystemClock()

        def dial(instance):
            settings = BrokerSettings("probe", 30, Credentials("u", Secret(PASSWORD)))
            return TcpTransport(clock, "127.0.0.1", port), MqttProtocol(settings), True

        service = service_with(loaded, tmp_path, dial_broker=dial)
        return await service.broker_topics({"filter": "#", "id": "wp"})

    answer = at_broker(body)
    assert answer["ok"] and [t["topic"] for t in answer["topics"]] == ["haus/a"]
