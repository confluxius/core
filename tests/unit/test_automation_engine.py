"""The engine that runs automations (Automationen 2a)."""

import asyncio
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from confluxius.core.automation import AutomationEngine
from confluxius.core.automation_rules import (
    OutputAction,
    Rule,
    TimeTrigger,
    ValueCond,
    ValueTrigger,
)
from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.commands import CommandState, Submission
from confluxius.core.events import StateChanged

ZONE = ZoneInfo("Europe/Berlin")
START = datetime(2026, 11, 29, 11, 59, 30, tzinfo=UTC)  # 12:59:30 in Berlin
NOON = TimeTrigger(time(13, 0), frozenset())  # one minute... 30 s from START
D = Decimal


class Readings:
    def __init__(self, values=None):
        self.values = values or {}

    def value(self, entity_id):
        return self.values.get(entity_id)

    def entity_id(self, uid):
        return uid.removeprefix("uid:")


class Resolver:
    def __init__(self, known=("switch.a", "switch.b", "soc")):
        self.known = set(known)
        self.broken = False

    def resolve(self, device, output, do, value):
        if self.broken:
            raise RuntimeError("hook broke")
        if device != "dev" or f"switch.{output}" not in self.known:
            return None
        return f"switch.{output}", D(1 if do == "on" else 0)

    def entity_known(self, entity_id):
        return entity_id in self.known


class Submitter:
    def __init__(self):
        self.calls = []
        self.reject_from = None  # reject every call from this number on
        self.raises = False
        self.on_submit = None

    async def submit(self, entity_id, setpoint, *, key):
        self.calls.append((entity_id, setpoint, key))
        if self.raises:
            raise RuntimeError("boom")
        if self.reject_from is not None and len(self.calls) >= self.reject_from:
            return Submission(0, CommandState.REJECTED, reason="control_off")
        if self.on_submit:
            self.on_submit(entity_id, setpoint)
        return Submission(len(self.calls), CommandState.QUEUED)


def act(output="a", do="on"):
    return OutputAction("dev", output, do, None)


DEFAULT_ACTIONS = (OutputAction("dev", "a", "on", None),)


def make_rule(rule_id="r", triggers=(NOON,), actions=DEFAULT_ACTIONS, condition=None, **over):
    values = {
        "id": rule_id,
        "name": rule_id,
        "enabled": True,
        "min_interval_seconds": 60,
        "triggers": tuple(triggers),
        "condition": condition,
        "actions": tuple(actions),
    }
    values.update(over)
    return Rule(**values)


class Rig:
    def __init__(self, *, control=True, readings=None, run_id="t", time=None):
        self.clock = FakeClock(START)
        self.bus = EventBus()
        self.readings = readings or Readings()
        self.resolver = Resolver()
        self.submitter = Submitter()
        self.control = control
        self.time = time
        self.engine = AutomationEngine(
            clock=self.clock,
            bus=self.bus,
            readings=self.readings,
            resolver=self.resolver,
            submitter=self.submitter,
            calendar=lambda: None,
            zone=lambda: ZONE,
            control_active=lambda: self.control,
            night=lambda: None,
            run_id=run_id,
            time=time,
        )
        self.task = None

    async def start(self, *rules):
        self.engine.load(rules)
        self.task = asyncio.create_task(self.engine.run())
        await self.clock.advance(0)

    async def stop(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def publish(self, entity, value):
        self.readings.values[entity] = value
        self.bus.publish(StateChanged(state=SimpleNamespace(entity_uid=f"uid:{entity}")))
        await self.clock.advance(0)

    def status(self, rule_id="r"):
        return next(s for s in self.engine.status() if s.id == rule_id)


def go(scenario):
    async def main():
        rig = Rig()
        try:
            return await scenario(rig)
        finally:
            if rig.task is not None:
                await rig.stop()

    return asyncio.run(main())


def go_with(rig_factory, scenario):
    async def main():
        rig = rig_factory()
        try:
            return await scenario(rig)
        finally:
            if rig.task is not None:
                await rig.stop()

    return asyncio.run(main())


def soc_below(limit=20, minutes=0):
    return ValueTrigger("soc", None, D(limit), None, minutes)


def test_time_trigger_runs_its_actions_in_order():
    async def scenario(rig):
        await rig.start(make_rule(actions=(act("a", "on"), act("b", "off"))))
        assert rig.submitter.calls == []
        await rig.clock.advance(31)
        return rig.submitter.calls, rig.status()

    calls, status = go(scenario)
    assert calls == [("switch.a", D(1), "auto:r:t-1:1"), ("switch.b", D(0), "auto:r:t-1:2")]
    assert (status.result, status.reason, status.fired) == ("ok", None, 1)
    assert status.last_fired is not None


def test_condition_false_skips():
    async def scenario(rig):
        rig.readings.values["soc"] = D(5)
        cond = ValueCond("soc", D(50), None, None)
        await rig.start(make_rule(condition=cond))
        await rig.clock.advance(31)
        return rig.submitter.calls, rig.status()

    calls, status = go(scenario)
    assert calls == []
    assert (status.result, status.reason, status.fired) == ("skipped", "condition_false", 0)


def test_unknown_value_in_the_condition_skips_with_value_unavailable():
    async def scenario(rig):
        await rig.start(make_rule(condition=ValueCond("soc", D(50), None, None)))
        await rig.clock.advance(31)
        return rig.status()

    status = go(scenario)
    assert (status.result, status.reason) == ("skipped", "value_unavailable")


def test_control_off_skips_and_does_not_queue():
    async def scenario(rig):
        rig.control = False
        await rig.start(make_rule())
        await rig.clock.advance(31)
        first = (rig.submitter.calls, rig.status().reason)
        rig.control = True
        await rig.clock.advance(5)
        return first, rig.submitter.calls

    (calls, reason), after = go(scenario)
    assert calls == [] and reason == "control_off"
    assert after == []  # nothing is made up for later


def test_disabled_rule_does_nothing():
    async def scenario(rig):
        await rig.start(make_rule(enabled=False))
        await rig.clock.advance(31)
        return rig.submitter.calls, rig.status()

    calls, status = go(scenario)
    assert calls == [] and (status.result, status.reason) == ("skipped", "disabled")


def test_min_interval_drops_a_second_fire():
    async def scenario(rig):
        triggers = (NOON, TimeTrigger(time(13, 0, 0), frozenset()))
        await rig.start(make_rule(triggers=triggers))
        await rig.clock.advance(31)
        return rig.submitter.calls, rig.status()

    calls, status = go(scenario)
    assert len(calls) == 1
    assert (status.result, status.reason, status.fired) == ("skipped", "too_soon", 1)


def test_the_interval_runs_from_the_last_start_and_ends():
    async def scenario(rig):
        rule = make_rule(triggers=(soc_below(20),), min_interval_seconds=100)
        rig.readings.values["soc"] = D(50)
        await rig.start(rule)
        await rig.publish("soc", D(10))
        await rig.publish("soc", D(50))
        await rig.clock.advance(50)
        await rig.publish("soc", D(10))  # too soon
        reason = rig.status().reason
        await rig.publish("soc", D(50))
        await rig.clock.advance(60)
        await rig.publish("soc", D(10))  # 110 s after the first start
        return len(rig.submitter.calls), reason

    assert go(scenario) == (2, "too_soon")


def test_a_rejected_action_does_not_stop_the_rest():
    async def scenario(rig):
        await rig.start(make_rule(actions=(act("a"), act("b"))))
        rig.submitter.reject_from = 1
        await rig.clock.advance(31)
        return rig.submitter.calls, rig.status()

    calls, status = go(scenario)
    assert len(calls) == 2
    assert (status.result, status.reason) == ("failed", "control_off")


def test_a_partly_rejected_sequence_is_partial():
    async def scenario(rig):
        await rig.start(make_rule(actions=(act("a"), act("b"))))
        rig.submitter.reject_from = 2
        await rig.clock.advance(31)
        return rig.status()

    status = go(scenario)
    assert (status.result, status.reason) == ("partial", "control_off")


def test_all_rejected_is_failed():
    async def scenario(rig):
        await rig.start(make_rule(actions=(act("a"),)))
        rig.submitter.reject_from = 1
        await rig.clock.advance(31)
        return rig.status()

    assert go(scenario).result == "failed"


def test_value_trigger_fires_on_the_transition_only():
    async def scenario(rig):
        rig.readings.values["soc"] = D(50)
        await rig.start(make_rule(triggers=(soc_below(20),), min_interval_seconds=10))
        await rig.publish("soc", D(15))
        await rig.publish("soc", D(14))
        first = len(rig.submitter.calls)
        await rig.publish("soc", D(60))
        await rig.clock.advance(20)
        await rig.publish("soc", D(10))
        return first, len(rig.submitter.calls)

    assert go(scenario) == (1, 2)


def test_value_trigger_with_for_minutes():
    async def scenario(rig):
        rig.readings.values["soc"] = D(50)
        await rig.start(make_rule(triggers=(soc_below(20, 5),)))
        await rig.publish("soc", D(15))
        await rig.clock.advance(299)
        early = len(rig.submitter.calls)
        await rig.clock.advance(2)
        return early, len(rig.submitter.calls)

    assert go(scenario) == (0, 1)


def test_start_with_a_satisfied_value_does_not_fire():
    async def scenario(rig):
        rig.readings.values["soc"] = D(10)
        await rig.start(make_rule(triggers=(soc_below(20),)))
        await rig.publish("soc", D(9))
        return rig.submitter.calls

    assert go(scenario) == []


def test_value_trigger_with_for_minutes_waits_again_after_a_gap_and_fires_once():
    async def scenario(rig):
        rig.readings.values["soc"] = D(30)
        await rig.start(make_rule(triggers=(soc_below(minutes=5),)))
        await rig.publish("soc", D(10))
        await rig.clock.advance(200)
        await rig.publish("soc", None)
        await rig.clock.advance(400)
        assert rig.submitter.calls == []
        await rig.publish("soc", D(10))
        await rig.clock.advance(299)
        assert rig.submitter.calls == []
        await rig.clock.advance(2)
        assert len(rig.submitter.calls) == 1
        await rig.publish("soc", None)
        await rig.publish("soc", D(10))
        await rig.clock.advance(400)
        return len(rig.submitter.calls)

    assert go(scenario) == 1


def test_load_keeps_a_running_for_minutes_of_a_rule_whose_triggers_did_not_change():
    async def scenario(rig):
        rig.readings.values["soc"] = D(50)
        rule = make_rule(triggers=(soc_below(20, 5),))
        await rig.start(rule)
        await rig.publish("soc", D(15))
        await rig.clock.advance(200)
        # an unrelated change (the name, another rule, the master switch) loads again
        rig.engine.load([make_rule(triggers=(soc_below(20, 5),), name="other"), make_rule("x")])
        await rig.clock.advance(101)
        return len(rig.submitter.calls)

    assert go(scenario) == 1


def test_load_resets_a_running_for_minutes_when_the_trigger_changed():
    async def scenario(rig):
        rig.readings.values["soc"] = D(50)
        await rig.start(make_rule(triggers=(soc_below(20, 5),)))
        await rig.publish("soc", D(15))
        await rig.clock.advance(200)
        rig.engine.load([make_rule(triggers=(soc_below(25, 5),))])  # a different trigger
        await rig.clock.advance(400)
        return rig.submitter.calls

    assert go(scenario) == []


def test_rule_pointing_at_a_vanished_entity_is_incomplete_and_does_not_fire():
    async def scenario(rig):
        await rig.start(make_rule(actions=(act("gone"),)))
        before = rig.status().incomplete
        await rig.clock.advance(31)
        return before, rig.submitter.calls, rig.status()

    before, calls, status = go(scenario)
    assert before == ("output_unknown",)
    assert calls == [] and (status.result, status.reason) == ("skipped", "incomplete")


def test_a_vanished_entity_in_a_condition_is_incomplete():
    async def scenario(rig):
        rig.resolver.known.discard("soc")
        await rig.start(make_rule(condition=ValueCond("soc", D(1), None, None)))
        return rig.status().incomplete

    assert go(scenario) == ("entity_unknown",)


def test_two_rules_that_switch_each_other_stop_at_the_min_interval():
    async def scenario(rig):
        # a rule on switch.a switches b on, a rule on switch.b switches a off, and so on
        rig.readings.values.update({"switch.a": D(0), "switch.b": D(0)})

        def echo(entity, setpoint):
            rig.readings.values[entity] = setpoint
            rig.bus.publish(StateChanged(state=SimpleNamespace(entity_uid=f"uid:{entity}")))

        rig.submitter.on_submit = echo
        a_on_loop = make_rule(
            "a",
            (ValueTrigger("switch.a", D(0), None, None, 0),),
            (act("b", "on"),),
            min_interval_seconds=30,
        )
        b_on_loop = make_rule(
            "b",
            (ValueTrigger("switch.b", D(0), None, None, 0),),
            (act("a", "off"),),
            min_interval_seconds=30,
        )
        await rig.start(a_on_loop, b_on_loop)
        await rig.publish("switch.a", D(1))  # starts the chain
        for _ in range(10):
            await rig.clock.advance(1)
        return len(rig.submitter.calls)

    assert go(scenario) <= 3  # at most one switching per rule within its interval, plus the first


def test_control_switched_off_in_the_middle_gives_partial():
    async def scenario(rig):
        await rig.start(make_rule(actions=(act("a"), act("b"))))
        rig.submitter.reject_from = 2
        await rig.clock.advance(31)
        return rig.status()

    assert go(scenario).result == "partial"


def test_submit_exception_counts_as_rejected():
    async def scenario(rig):
        await rig.start(make_rule(actions=(act("a"), act("b"))))
        rig.submitter.raises = True
        await rig.clock.advance(31)
        return len(rig.submitter.calls), rig.status()

    count, status = go(scenario)
    assert count == 2
    assert (status.result, status.reason) == ("failed", "submit_failed")


def test_engine_survives_a_bad_rule_hook():
    async def scenario(rig):
        rule_a = make_rule("a", actions=(act("a"),))
        rule_b = make_rule("b", actions=(act("b"),))
        await rig.start(rule_a, rule_b)
        rig.resolver.broken = True
        await rig.clock.advance(31)
        broken = (rig.status("a").reason, rig.status("b").reason)
        rig.resolver.broken = False
        rig.engine.load([rule_a, rule_b])
        return broken, rig.task.done()

    (reason_a, reason_b), done = go(scenario)
    assert reason_a == reason_b == "incomplete"
    assert done is False


def test_the_state_stays_when_the_rule_is_loaded_again():
    async def scenario(rig):
        rule = make_rule()
        await rig.start(rule)
        await rig.clock.advance(31)
        rig.engine.load([rule])
        return rig.status().fired

    assert go(scenario) == 1


class GateSubmitter(Submitter):
    """Holds every submit until the test lets it go."""

    def __init__(self):
        super().__init__()
        self.gate = asyncio.Event()

    async def submit(self, entity_id, setpoint, *, key):
        await self.gate.wait()
        return await super().submit(entity_id, setpoint, key=key)


def test_a_load_while_a_rule_is_firing_does_not_lock_the_rule():
    async def scenario(rig):
        rig.submitter = rig.engine._submitter = GateSubmitter()
        triggers = (NOON, TimeTrigger(time(13, 3), frozenset()))
        rule = make_rule(triggers=triggers, min_interval_seconds=10)
        await rig.start(rule)
        await rig.clock.advance(31)  # fires, waits in submit
        rig.engine.load([rule])  # a new version arrives meanwhile
        rig.submitter.gate.set()
        await rig.clock.advance(1)
        first = rig.status()
        await rig.clock.advance(200)  # the second trigger
        return first, rig.status()

    first, second = go(scenario)
    assert (first.result, first.fired) == ("ok", 1)  # the result is not lost
    assert second.fired == 2  # and the rule is not locked


def test_a_trigger_while_the_rule_runs_is_skipped_as_running():
    # still running and too soon both hold: the more telling reason is that it still runs
    async def scenario(rig):
        rig.submitter = rig.engine._submitter = GateSubmitter()
        triggers = (NOON, TimeTrigger(time(13, 1), frozenset()))
        await rig.start(make_rule(triggers=triggers, min_interval_seconds=600))
        await rig.clock.advance(31)  # fires, waits in submit
        await rig.clock.advance(60)  # the second trigger
        status = rig.status()
        rig.submitter.gate.set()
        await rig.clock.advance(1)
        return status

    status = go(scenario)
    assert (status.result, status.reason, status.fired) == ("skipped", "running", 1)


def test_a_forward_jump_of_the_clock_drops_the_missed_time():
    async def scenario(rig):
        await rig.start(make_rule())
        rig.clock.set_utc(START + timedelta(hours=2))  # 13:00 is long past
        await rig.clock.advance(31)
        return rig.submitter.calls

    assert go(scenario) == []


def test_every_firing_has_its_own_key():
    async def scenario(rig):
        triggers = (NOON, TimeTrigger(time(13, 2), frozenset()))
        await rig.start(make_rule(triggers=triggers, min_interval_seconds=10))
        await rig.clock.advance(31)
        await rig.clock.advance(150)
        return [call[2] for call in rig.submitter.calls]

    assert go(scenario) == ["auto:r:t-1:1", "auto:r:t-2:1"]


def test_a_new_engine_does_not_repeat_the_keys_of_the_last_one():
    # after a restart the command log still holds the keys of the last process
    async def scenario(rig):
        await rig.start(make_rule())
        await rig.clock.advance(31)
        return [call[2] for call in rig.submitter.calls]

    first = go_with(lambda: Rig(run_id=None), scenario)
    second = go_with(lambda: Rig(run_id=None), scenario)
    assert len(first) == len(second) == 1
    assert first != second


def test_a_rule_loaded_again_does_not_repeat_its_keys():
    async def scenario(rig):
        triggers = (NOON, TimeTrigger(time(13, 2), frozenset()))
        rule = make_rule(triggers=triggers, min_interval_seconds=10)
        await rig.start(rule)
        await rig.clock.advance(31)
        rig.engine.load([])  # removed: its counters go
        rig.engine.load([rule])
        await rig.clock.advance(150)
        return [call[2] for call in rig.submitter.calls]

    assert go(scenario) == ["auto:r:t-1:1", "auto:r:t-2:1"]


def test_replan_works_out_the_timers_for_the_new_place():
    async def scenario(rig):
        place = [ZONE]
        rig.engine._zone = lambda: place[0]
        await rig.start(make_rule())  # 13:00 in ZONE, 30 s from the start
        place[0] = ZoneInfo("Europe/London")  # an hour west: 13:00 is an hour and 30 s away
        rig.engine.replan()
        await rig.clock.advance(31)
        early = list(rig.submitter.calls)
        await rig.clock.advance(3600)
        return early, len(rig.submitter.calls)

    early, later = go(scenario)
    assert early == [] and later >= 1


# -- the wall clock is corrected, or cannot be trusted yet ----------------------------------


class Time:
    """What the engine sees of the time watch."""

    def __init__(self, trusted=True):
        self.trusted = trusted
        self.callbacks = []

    def subscribe(self, callback):
        self.callbacks.append(callback)

    def notify(self, delta=0.0):
        for callback in self.callbacks:
            callback(delta)


def timed(trusted=True):
    return lambda: Rig(time=Time(trusted))


def test_a_clock_set_back_does_not_silence_a_daily_time():
    async def scenario(rig):
        right = rig.clock.utc_now()
        rig.clock.set_utc(right + timedelta(days=3))
        await rig.start(make_rule())
        rig.clock.set_utc(right)
        rig.time.notify(-3 * 86400)
        await rig.clock.advance(31)
        return len(rig.submitter.calls)

    assert go_with(timed(), scenario) == 1


def test_a_small_step_back_does_not_repeat_a_time():
    async def scenario(rig):
        await rig.start(make_rule(min_interval_seconds=0))
        await rig.clock.advance(35)
        rig.clock.set_utc(rig.clock.utc_now() - timedelta(seconds=20))
        rig.time.notify(-20)
        await rig.clock.advance(60)
        return len(rig.submitter.calls)

    assert go_with(timed(), scenario) == 1


def test_a_step_forward_over_a_time_still_runs_it():
    async def scenario(rig):
        await rig.start(make_rule())
        rig.clock.set_utc(rig.clock.utc_now() + timedelta(seconds=60))
        rig.time.notify(60)
        await rig.clock.advance(1)
        return len(rig.submitter.calls)

    assert go_with(timed(), scenario) == 1


def test_times_wait_until_the_clock_can_be_trusted():
    async def scenario(rig):
        await rig.start(make_rule())
        await rig.clock.advance(60)
        before = len(rig.submitter.calls)
        rig.clock.set_utc(START + timedelta(hours=3))  # the sync: 13:00 is long over
        rig.time.trusted = True
        rig.time.notify()
        await rig.clock.advance(60)
        late = len(rig.submitter.calls)
        await rig.clock.advance(86400)
        return before, late, len(rig.submitter.calls)

    assert go_with(timed(trusted=False), scenario) == (0, 0, 1)


def test_value_triggers_run_without_a_trusted_clock():
    async def scenario(rig):
        rig.readings.values["soc"] = D(50)
        await rig.start(make_rule(triggers=(soc_below(),)))
        await rig.publish("soc", D(10))
        return len(rig.submitter.calls)

    assert go_with(timed(trusted=False), scenario) == 1
