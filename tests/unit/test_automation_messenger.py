import asyncio
from types import SimpleNamespace

from confluxius.automation_adapters import AutomationMessenger
from confluxius.config.notifications import (
    NO_TELEGRAM,
    NotificationSettings,
    NtfyTarget,
    TelegramTarget,
)
from confluxius.core.resources import ResourceError, ResourceKind
from confluxius.notify_ntfy import SendError
from confluxius.plugin_api import CommunicationError


def settings(enabled=True):
    return NotificationSettings(
        enabled, 15, frozenset(), NtfyTarget("https://ntfy.sh", "thema"), telegram=NO_TELEGRAM
    )


class Sender:
    def __init__(self, error=None):
        self.sent, self.error = [], error

    async def send(self, target, message):
        if self.error:
            raise self.error
        self.sent.append((target.topic, message.title, message.body))


class Broker:
    def __init__(self, error=None):
        self.messages, self.error = [], error

    async def publish(self, message):
        if self.error:
            raise self.error
        self.messages.append(message)


class Resources:
    def __init__(self, broker):
        self._broker = broker

    def broker(self, name):
        if name != "broker":
            raise ResourceError("unknown_resource")
        return self._broker

    def spec(self, name):
        if name == "seriell":
            return SimpleNamespace(kind=ResourceKind.SERIAL)
        if name != "broker":
            raise ResourceError("unknown_resource")
        return SimpleNamespace(kind=ResourceKind.MQTT)

    def info(self):
        return [
            SimpleNamespace(id="broker", kind="mqtt"),
            SimpleNamespace(id="seriell", kind="serial"),
        ]

    def broker_connected(self, name):
        return name == "broker"


class Registry:
    def entity_by_id(self, entity_id):
        return SimpleNamespace(description=SimpleNamespace(unit="W"))


def messenger(sender=None, broker=None, notify=True, resources=True):
    return AutomationMessenger(
        Registry(),
        lambda: settings(notify),
        sender or Sender(),
        lambda: Resources(broker or Broker()) if resources else None,
    )


def test_a_message_goes_over_the_way_of_the_notifications():
    sender = Sender()
    assert asyncio.run(messenger(sender).notify("Titel", "Text")) is None
    assert sender.sent == [("thema", "Titel", "Text")]


def test_without_notifications_or_with_a_refusal_the_reason_is_named():
    assert asyncio.run(messenger(notify=False).notify("t", "x")) == "notifications_off"
    refused = messenger(Sender(SendError("rejected", False)))
    assert asyncio.run(refused.notify("t", "x")) == "message_failed"


def test_an_mqtt_message_goes_to_the_broker_of_the_resource():
    broker = Broker()
    found = asyncio.run(messenger(broker=broker).publish("broker", "a/b", b"1", qos=1, retain=True))
    assert found is None
    (message,) = broker.messages
    assert (message.topic, message.payload, message.qos, message.retain) == ("a/b", b"1", 1, True)


def test_mqtt_problems_have_their_reasons():
    gone = messenger(broker=Broker(CommunicationError("resource_unavailable")))
    assert (
        asyncio.run(gone.publish("broker", "a", b"", qos=0, retain=False)) == "broker_unavailable"
    )
    wrong = messenger(broker=Broker(ValueError("invalid topic")))
    assert (
        asyncio.run(wrong.publish("broker", "a", b"", qos=0, retain=False)) == "mqtt_topic_invalid"
    )
    assert asyncio.run(messenger().publish("x", "a", b"", qos=0, retain=False)) == "broker_unknown"
    none = messenger(resources=False)
    assert asyncio.run(none.publish("broker", "a", b"", qos=0, retain=False)) == "broker_unknown"


def test_the_editor_learns_the_brokers_and_whether_messages_can_go():
    found = messenger()
    assert found.brokers() == [{"id": "broker", "connected": True}]
    assert found.broker_known("broker") and not found.broker_known("seriell")
    assert found.notify_available() is True
    assert messenger(notify=False).notify_available() is False
    assert found.unit("sensor.x") == "W"


def test_with_telegram_chosen_the_message_goes_there():
    chosen = NotificationSettings(
        True,
        15,
        frozenset(),
        NtfyTarget("https://ntfy.sh", "thema"),
        channel="telegram",
        telegram=TelegramTarget("token", "42", "Ich"),
    )
    targets = []

    class Remember:
        async def send(self, target, message):
            targets.append(target)

    found = AutomationMessenger(Registry(), lambda: chosen, Remember(), lambda: None)
    assert asyncio.run(found.notify("t", "x")) is None
    assert targets == [chosen.telegram]
