"""Messages of automations: to a person (ntfy, Telegram) and to an MQTT broker."""

import asyncio
from datetime import time
from decimal import Decimal

import pytest
from test_automation_engine import Rig, act, make_rule

from confluxius.core.automation_rules import (
    MqttAction,
    NotifyAction,
    TimeTrigger,
    parse_rules,
)
from confluxius.core.automation_text import fill, shown

D = Decimal
LATER = TimeTrigger(time(13, 0), frozenset())


class Messenger:
    def __init__(self, brokers=("broker",)):
        self.sent = []
        self.published = []
        self.brokers = set(brokers)
        self.answer = None

    async def notify(self, title, text):
        self.sent.append((title, text))
        return self.answer

    async def publish(self, resource, topic, payload, *, qos, retain):
        self.published.append((resource, topic, payload, qos, retain))
        return self.answer

    def broker_known(self, resource):
        return resource in self.brokers

    def unit(self, entity_id):
        return {"sensor.soc": "%"}.get(entity_id, "")


class MessageRig(Rig):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.messenger = Messenger()
        self.engine._messenger = self.messenger


def run(scenario, **kwargs):
    async def main():
        rig = MessageRig(**kwargs)
        try:
            return await scenario(rig)
        finally:
            if rig.task is not None:
                await rig.stop()

    return asyncio.run(main())


# --- the rules -----------------------------------------------------------------------


def rule_with(*actions):
    return [
        {
            "id": "r",
            "name": "Regel",
            "trigger": [{"time": {"at": "07:00"}}],
            "action": list(actions),
        }
    ]


def test_a_message_and_an_mqtt_message_are_actions():
    rules, issues = parse_rules(
        rule_with(
            {"notify": {"text": "Speicher voll: {sensor.soc}"}},
            {"notify": {"title": " Achtung ", "text": "x"}},
            {"mqtt": {"resource": "broker", "topic": "haus/pumpe", "payload": "ON"}},
            {"mqtt": {"resource": "broker", "topic": "a/b", "retain": True, "qos": 1}},
        )
    )
    assert issues == []
    assert rules[0].actions == (
        NotifyAction("", "Speicher voll: {sensor.soc}"),
        NotifyAction("Achtung", "x"),
        MqttAction("broker", "haus/pumpe", "ON", False, 0),
        MqttAction("broker", "a/b", "", True, 1),
    )


@pytest.mark.parametrize(
    "action",
    [
        {"notify": {"text": ""}},
        {"notify": {"text": "   "}},
        {"notify": {"text": "x" * 1001}},
        {"notify": {"text": "x", "title": "t" * 129}},
        {"notify": {"text": "x", "other": 1}},
        {"mqtt": {"resource": "broker", "topic": "a/+/b"}},
        {"mqtt": {"resource": "broker", "topic": "a/#"}},
        {"mqtt": {"resource": "broker", "topic": "$SYS/x"}},
        {"mqtt": {"resource": "broker", "topic": ""}},
        {"mqtt": {"resource": "a b", "topic": "x"}},
        {"mqtt": {"resource": "broker", "topic": "x", "qos": 2}},
        {"mqtt": {"resource": "broker", "topic": "x", "retain": "ja"}},
        {"mqtt": {"resource": "broker", "topic": "x", "payload": "p" * 1001}},
        {"shell": {"command": "rm"}},
    ],
)
def test_wrong_messages_are_refused(action):
    rules, issues = parse_rules(rule_with(action))
    assert rules == []
    assert issues[0].params == {"reason": "action_invalid"}


# --- the placeholders ----------------------------------------------------------------


def test_placeholders_name_the_rule_the_time_and_values_and_nothing_else():
    from datetime import datetime

    now = datetime(2026, 12, 18, 7, 5)
    values = {"sensor.soc": "95 %"}
    text = fill(
        "{regel} {zeit} {datum}: {sensor.soc}, {sensor.weg}, {x.__class__}, {wert:>9}, {unbekannt}"
        ' {"state": "ON"}',
        rule="Speicher",
        now=now,
        value=values.get,
    )
    assert text == ('Speicher 07:05 18.12.2026: 95 %, –, –, {wert:>9}, {unbekannt} {"state": "ON"}')


def test_numbers_lose_trailing_zeros():
    assert shown(D("95.50"), "%") == "95.5 %"
    assert shown(D("100.0"), "") == "100"
    assert shown("an", "") == "an"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("1E+3", "1000"),
        ("-1.5E+3", "-1500"),
        ("33.33333333333333333333333333", "33.333"),
        ("1234.5678", "1234.568"),
        ("0.0004217", "0.000422"),  # a small number keeps three digits
        ("1E-7", "0.0000001"),
        ("-0.0", "0"),
        ("1E+30", "1" + "0" * 30),
        ("NaN", "NaN"),
    ],
)
def test_a_person_reads_a_plain_short_number(value, text):
    assert shown(D(value), "W") == f"{text} W"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("1E+3", "1000"),
        ("95.50", "95.50"),  # measured: as it is
        ("33.33333333333333333333333333", "33.3333333333"),
    ],
)
def test_a_machine_gets_a_number_without_exponent(value, text):
    async def scenario(rig):
        rig.readings.values["sensor.soc"] = D(value)
        action = MqttAction("broker", "a/b", "{sensor.soc}", False, 0)
        await rig.start(make_rule(actions=(action,)))
        await rig.clock.advance(31)
        return rig.messenger.published

    [(_resource, _topic, payload, _qos, _retain)] = run(scenario)
    assert payload == text.encode()


# --- running -------------------------------------------------------------------------


def test_a_rule_sends_its_message_with_values_and_switches_its_output():
    async def scenario(rig):
        rig.readings.values["sensor.soc"] = D("95.0")
        message = NotifyAction("", "Speicher {sensor.soc} um {zeit}")
        await rig.start(make_rule(actions=(message, act())))
        await rig.clock.advance(31)
        return rig.messenger.sent, rig.submitter.calls, rig.status()

    sent, calls, status = run(scenario)
    assert sent == [("r", "Speicher 95 % um 13:00")]
    assert len(calls) == 1
    assert (status.result, status.reason) == ("ok", None)


def test_mqtt_gets_the_plain_value():
    async def scenario(rig):
        rig.readings.values["sensor.soc"] = D("95.0")
        mqtt = MqttAction("broker", "haus/soc", '{"soc": {sensor.soc}}', True, 1)
        await rig.start(make_rule(actions=(mqtt,)))
        await rig.clock.advance(31)
        return rig.messenger.published

    assert run(scenario) == [("broker", "haus/soc", b'{"soc": 95.0}', 1, True)]


def test_with_the_control_off_only_the_message_to_a_person_goes_out():
    async def scenario(rig):
        actions = (NotifyAction("Hinweis", "x"), act(), MqttAction("broker", "t", "1", False, 0))
        await rig.start(make_rule(actions=actions))
        await rig.clock.advance(31)
        return rig.messenger.sent, rig.messenger.published, rig.submitter.calls, rig.status()

    sent, published, calls, status = run(scenario, control=False)
    assert sent == [("Hinweis", "x")]
    assert published == [] and calls == []
    assert (status.result, status.reason) == ("partial", "control_off")


def test_a_rule_of_switching_only_is_skipped_with_the_control_off():
    async def scenario(rig):
        await rig.start(make_rule(actions=(MqttAction("broker", "t", "1", False, 0),)))
        await rig.clock.advance(31)
        return rig.status()

    status = run(scenario, control=False)
    assert (status.result, status.reason) == ("skipped", "control_off")


def test_an_unknown_broker_makes_the_rule_incomplete():
    async def scenario(rig):
        await rig.start(make_rule(actions=(MqttAction("weg", "t", "1", False, 0),)))
        await rig.clock.advance(31)
        return rig.status()

    status = run(scenario)
    assert status.incomplete == ("broker_unknown",)
    assert (status.result, status.reason) == ("skipped", "incomplete")


def test_a_message_that_fails_does_not_stop_the_output():
    async def scenario(rig):
        rig.messenger.answer = "notifications_off"
        await rig.start(make_rule(actions=(NotifyAction("", "x"), act())))
        await rig.clock.advance(31)
        return rig.submitter.calls, rig.status()

    calls, status = run(scenario)
    assert len(calls) == 1
    assert (status.result, status.reason) == ("partial", "notifications_off")


def test_a_rule_sends_at_most_one_message_a_minute():
    async def scenario(rig):
        triggers = (LATER, TimeTrigger(time(13, 0, 30), frozenset()))
        rule = make_rule(
            triggers=triggers, actions=(NotifyAction("", "x"),), min_interval_seconds=10
        )
        await rig.start(rule)
        await rig.clock.advance(31)
        await rig.clock.advance(30)
        return rig.messenger.sent, rig.status()

    sent, status = run(scenario)
    assert len(sent) == 1
    assert (status.result, status.reason) == ("failed", "message_too_soon")


def test_all_messages_of_one_firing_go_out():
    async def scenario(rig):
        await rig.start(make_rule(actions=(NotifyAction("", "a"), NotifyAction("", "b"))))
        await rig.clock.advance(31)
        return rig.messenger.sent, rig.status()

    sent, status = run(scenario)
    assert [text for _, text in sent] == ["a", "b"]
    assert (status.result, status.reason) == ("ok", None)
