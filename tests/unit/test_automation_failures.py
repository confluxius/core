"""What the automation engine does when something around it fails, and conditions of
several parts: one bad reading, rule or message must never stop the engine."""

import asyncio
from datetime import time, timedelta
from decimal import Decimal

import pytest
from test_automation_engine import NOON, START, Rig, act, go, go_with, make_rule, soc_below, timed
from test_automation_messages import MessageRig
from test_automation_messages import run as go_messages

from confluxius.core.automation_rules import (
    All,
    AnyOf,
    MqttAction,
    Not,
    NotifyAction,
    SunIs,
    TimeBetween,
    ValueCond,
)

D = Decimal
SOC_HIGH = ValueCond("soc", D(50), None, None)
GONE = ValueCond("gone", D(50), None, None)


def fired_with(condition, *, soc=None, night=None):
    """The result of a rule with this condition once its time comes."""

    async def scenario(rig):
        rig.engine._night = lambda: night
        if soc is not None:
            rig.readings.values["soc"] = D(soc)
        await rig.start(make_rule(condition=condition))
        await rig.clock.advance(31)
        return len(rig.submitter.calls), rig.status().reason, rig.status().incomplete

    return go(scenario)


# --- conditions of several parts ----------------------------------------------------------


@pytest.mark.parametrize("wrap", [lambda c: All((SOC_HIGH, c)), lambda c: AnyOf((c,)), Not])
def test_a_vanished_entity_deep_in_a_condition_is_incomplete(wrap):
    assert fired_with(wrap(GONE), soc=80) == (0, "incomplete", ("entity_unknown",))


@pytest.mark.parametrize(
    ("condition", "soc", "reason"),
    [
        (All((SOC_HIGH, Not(SunIs(night=True)))), 80, None),
        (All((SOC_HIGH, Not(SunIs(night=True)))), 20, "condition_false"),
        (AnyOf((SOC_HIGH, SunIs(night=True))), 20, "condition_false"),
        (AnyOf((SOC_HIGH, SunIs(night=False))), 20, None),
    ],
)
def test_conditions_of_several_parts_by_day(condition, soc, reason):
    calls, found, incomplete = fired_with(condition, soc=soc, night=False)
    assert (calls, found, incomplete) == (0 if reason else 1, reason, ())


def test_without_a_place_day_and_night_are_unknown_and_nothing_is_switched():
    assert fired_with(SunIs(night=False), night=None) == (0, "value_unavailable", ())


@pytest.mark.parametrize(
    ("start", "end", "calls"),
    [
        (time(12, 30), time(13, 30), 1),
        (time(11, 30), time(12, 30), 0),  # would hold if the time were taken in UTC
    ],
)
def test_a_time_of_day_is_the_one_at_the_place(start, end, calls):
    assert fired_with(TimeBetween(start, end))[0] == calls


# --- something around the engine fails ----------------------------------------------------


def test_a_reading_that_fails_while_the_rules_are_loaded_stops_no_rule(caplog):
    async def scenario(rig):
        real, rig.readings.value = rig.readings.value, None  # calling None raises
        rig.engine.load([make_rule(triggers=(soc_below(), NOON))])
        rig.readings.value = real
        rig.task = asyncio.create_task(rig.engine.run())
        await rig.clock.advance(31)
        return len(rig.submitter.calls)

    assert go(scenario) == 1
    assert "reading failed at load: TypeError" in caplog.text


def test_a_reading_that_fails_once_does_not_end_the_value_triggers(caplog):
    async def scenario(rig):
        rig.readings.values["soc"] = D(50)
        await rig.start(make_rule(triggers=(soc_below(),)))
        real, rig.readings.value = rig.readings.value, None
        await rig.publish("soc", D(30))
        rig.readings.value = real
        await rig.publish("soc", D(10))
        return len(rig.submitter.calls)

    assert go(scenario) == 1
    assert "event failed: TypeError" in caplog.text


def test_a_condition_that_fails_is_reported_and_the_rule_can_fire_again(caplog):
    async def scenario(rig):
        await rig.start(make_rule(condition=SunIs(night=False), min_interval_seconds=0))
        rig.engine._night = None  # calling None raises
        await rig.clock.advance(31)
        first = rig.status()
        rig.engine._night = lambda: False
        await rig.clock.advance(86400)
        return first, rig.status()

    first, second = go(scenario)
    assert (first.result, first.reason, first.fired) == ("failed", "internal_error", 0)
    assert (second.result, second.reason, second.fired) == ("ok", None, 1)
    assert "automation r failed: TypeError" in caplog.text


def test_a_time_that_cannot_be_worked_out_leaves_the_other_rules_running(caplog):
    async def scenario(rig):
        rig.readings.values["soc"] = D(50)
        real, rig.engine._zone = rig.engine._zone, None
        await rig.start(make_rule("noon"), make_rule("low", triggers=(soc_below(),)))
        rig.engine._zone = real
        await rig.publish("soc", D(10))
        await rig.clock.advance(3600)
        fired = [rig.status(name).fired for name in ("noon", "low")]
        await rig.clock.advance(86400)  # the loop has tried again: the time is back
        return fired, rig.status("noon").fired

    fired, later = go(scenario)
    assert fired[1] == 1
    assert later >= 1
    assert "next time failed: TypeError" in caplog.text


def test_a_closed_event_bus_ends_the_value_triggers_but_not_the_times():
    async def scenario(rig):
        await rig.start(make_rule())
        for subscription in list(rig.bus._subscriptions):
            subscription.close()
        await rig.clock.advance(31)
        return len(rig.submitter.calls)

    assert go(scenario) == 1


def test_an_output_that_vanishes_during_the_firing_is_named():
    async def scenario(rig):
        rig.submitter.on_submit = lambda *_: rig.resolver.known.discard("switch.b")
        await rig.start(make_rule(actions=(act("a"), act("b"))))
        await rig.clock.advance(31)
        return rig.submitter.calls, rig.status()

    calls, status = go(scenario)
    assert [call[0] for call in calls] == ["switch.a"]
    assert (status.result, status.reason) == ("partial", "output_unknown")


def test_stopping_the_engine_ends_a_running_firing_and_frees_the_rule():
    async def scenario(rig):
        entered, never = asyncio.Event(), asyncio.Event()

        async def hang(entity_id, setpoint, *, key):
            entered.set()
            await never.wait()

        real, rig.submitter.submit = rig.submitter.submit, hang
        await rig.start(make_rule(min_interval_seconds=0))
        await rig.clock.advance(31)
        await asyncio.wait_for(entered.wait(), 3)
        firing = list(rig.engine._tasks)
        await rig.stop()
        await asyncio.wait(firing, timeout=3)
        ended = [task.cancelled() for task in firing]
        rig.submitter.submit = real
        await rig.start(make_rule(min_interval_seconds=0))
        await rig.clock.advance(86400)
        return ended, len(rig.submitter.calls), rig.status().result

    assert go(scenario) == ([True], 1, "ok")


def test_a_clock_far_in_the_future_that_ran_a_time_does_not_silence_it():
    """The time ran while the clock was days ahead; set right again, it runs the same day."""

    async def scenario(rig):
        rig.clock.set_utc(START + timedelta(days=3))
        await rig.start(make_rule(min_interval_seconds=0))
        await rig.clock.advance(31)
        before = len(rig.submitter.calls)
        rig.clock.set_utc(START)
        rig.time.notify(-3 * 86400)
        await rig.clock.advance(31)
        return before, len(rig.submitter.calls)

    assert go_with(timed(), scenario) == (1, 2)


# --- messages -----------------------------------------------------------------------------

NOTE = NotifyAction("Titel", "Akku {sensor.soc}")
MQTT = MqttAction("broker", "haus/akku", "{sensor.soc}", retain=False, qos=0)


def test_a_messenger_that_raises_does_not_stop_the_output(caplog):
    async def scenario(rig):
        async def broken(title, text):
            raise RuntimeError("secret detail")

        rig.messenger.notify = broken
        await rig.start(make_rule(actions=(NOTE, act())))
        await rig.clock.advance(31)
        return len(rig.submitter.calls), rig.status()

    calls, status = go_messages(scenario)
    assert calls == 1
    assert (status.result, status.reason) == ("partial", "message_failed")
    assert "secret detail" not in caplog.text


def test_a_message_without_a_value_says_so():
    async def scenario(rig):
        await rig.start(make_rule(actions=(NOTE, MQTT)))
        await rig.clock.advance(31)
        return rig.messenger.sent, rig.messenger.published

    sent, published = go_messages(scenario)
    assert sent == [("Titel", "Akku –")]
    assert [entry[2] for entry in published] == [b""]  # nothing a machine would take for a value


def test_without_notifications_the_output_is_switched_all_the_same():
    async def scenario(rig):
        await rig.start(make_rule(actions=(NOTE, act())))
        await rig.clock.advance(31)
        return len(rig.submitter.calls), rig.status()

    calls, status = go_with(Rig, scenario)
    assert calls == 1
    assert (status.result, status.reason) == ("partial", "notifications_off")


def test_a_messenger_that_goes_away_during_the_firing_is_named():
    async def scenario(rig):
        def gone(*_):
            rig.engine._messenger = None

        rig.submitter.on_submit = gone
        await rig.start(make_rule(actions=(act(), MQTT)))
        await rig.clock.advance(31)
        return rig.messenger.published, rig.status()

    published, status = go_with(MessageRig, scenario)
    assert published == []
    assert (status.result, status.reason) == ("partial", "broker_unknown")
