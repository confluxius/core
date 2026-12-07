import asyncio

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.events import DeviceAvailabilityChanged
from confluxius.core.health import Availability, BackoffPolicy, DeviceHealth

POLICY = BackoffPolicy(failures_before_block=3, initial=10.0, maximum=40.0)


def make(clock, window=None):
    bus = EventBus()
    events = bus.subscribe(DeviceAvailabilityChanged, name="test", maxsize=100)
    health = DeviceHealth(clock, bus, "bus1", POLICY)
    if window is not None:
        health.expect_offline("1", window)
    return health, events


def drained(subscription):
    return [(e.device, e.availability) for e in subscription.drain()]


def test_block_after_three_failures_with_growing_delay():
    async def scenario():
        clock = FakeClock()
        health, _ = make(clock)
        health.record("1", False)
        health.record("1", False)
        assert health.blocked_for("1") == 0
        delays = []
        for _ in range(4):
            health.record("1", False)
            delays.append(health.blocked_for("1"))
            await clock.advance(health.blocked_for("1"))
            assert health.blocked_for("1") == 0
        assert delays == [10.0, 20.0, 40.0, 40.0]

    asyncio.run(scenario())


def test_success_lifts_the_block_and_resets_the_delay():
    async def scenario():
        clock = FakeClock()
        health, _ = make(clock)
        for _ in range(4):
            health.record("1", False)
        health.record("1", True)
        assert health.blocked_for("1") == 0
        for _ in range(3):
            health.record("1", False)
        assert health.blocked_for("1") == 10.0

    asyncio.run(scenario())


def test_offline_outside_the_window_is_an_error_event(caplog):
    async def scenario():
        clock = FakeClock()
        health, events = make(clock)
        health.record("1", True)
        for _ in range(3):
            health.record("1", False)
        assert health.availability("1") is Availability.OFFLINE
        assert drained(events) == [("1", "online"), ("1", "offline")]

    asyncio.run(scenario())
    assert "a device on bus1 is offline" in caplog.text


def test_silence_in_the_window_without_earlier_values_is_expected():
    async def scenario():
        clock = FakeClock()
        health, events = make(clock, window=lambda utc: True)
        for _ in range(3):
            health.record("1", False)
        assert health.availability("1") is Availability.EXPECTED_OFFLINE
        assert drained(events) == [("1", "expected_offline")]

    asyncio.run(scenario())


def test_failure_in_window_after_answer_is_expected_offline():
    async def scenario():
        clock = FakeClock()
        health, events = make(clock, window=lambda utc: True)
        health.record("1", True)
        for _ in range(3):
            health.record("1", False)
        assert health.availability("1") is Availability.EXPECTED_OFFLINE
        assert drained(events) == [("1", "online"), ("1", "expected_offline")]

    asyncio.run(scenario())


def test_rule_is_per_device():
    async def scenario():
        clock = FakeClock()
        health, _ = make(clock, window=lambda utc: True)
        for _ in range(3):
            health.record("2", False)
        assert health.offline_expected("1") is True
        assert health.offline_expected("2") is False
        assert health.availability("2") is Availability.OFFLINE

    asyncio.run(scenario())


def test_failure_outside_window_is_offline(caplog):
    async def scenario():
        clock = FakeClock()
        health, _ = make(clock, window=lambda utc: False)
        for _ in range(3):
            health.record("1", False)
        assert health.availability("1") is Availability.OFFLINE

    asyncio.run(scenario())
    assert "a device on bus1 is offline" in caplog.text


def test_rule_can_be_removed():
    clock = FakeClock()
    health, _ = make(clock, window=lambda utc: True)
    health.expect_offline("1", None)
    assert health.offline_expected("1") is False


def test_failing_rule_counts_as_not_expected(caplog):
    clock = FakeClock()
    health, _ = make(clock)
    health.expect_offline("1", lambda utc: 1 / 0)
    assert health.offline_expected("1") is False
    assert health.offline_expected("1") is False
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "ZeroDivisionError" in errors[0].getMessage()
    assert "night rule of a device on bus1 failed" in errors[0].getMessage()


def test_event_only_on_change_and_set_availability_publishes():
    async def scenario():
        clock = FakeClock()
        health, events = make(clock)
        health.record("1", True)
        health.record("1", True)
        for _ in range(5):
            health.record("1", False)
        health.set_availability("", Availability.ONLINE)
        health.set_availability("", Availability.ONLINE)
        assert health.availability("never") is Availability.UNKNOWN
        assert drained(events) == [("1", "online"), ("1", "offline"), ("", "online")]

    asyncio.run(scenario())


def test_block_ends_with_the_night():
    async def scenario():
        clock = FakeClock()
        night = [True]
        health, _ = make(clock, window=lambda utc: night[0])
        for _ in range(3 + 4):
            health.record("1", False)
            await clock.advance(health.blocked_for("1"))
        health.record("1", False)  # the delay has grown to its maximum
        assert health.blocked_for("1") == 40.0
        assert health.availability("1") is Availability.EXPECTED_OFFLINE
        # still night: the block stands
        assert health.blocked_for("1") == 40.0
        # the window ends: the first read may happen right away
        night[0] = False
        assert health.blocked_for("1") == 0.0
        # the backoff and the failures start over
        assert health.availability("1") is Availability.UNKNOWN
        health.record("1", False)
        assert health.blocked_for("1") == 0.0

    asyncio.run(scenario())


def test_device_silent_after_the_night_needs_the_normal_number_of_failures(caplog):
    async def scenario():
        clock = FakeClock()
        night = [True]
        health, events = make(clock, window=lambda utc: night[0])
        for _ in range(3):
            health.record("1", False)
        assert health.availability("1") is Availability.EXPECTED_OFFLINE
        drained(events)
        night[0] = False
        # like the session: ask for the block before every transaction, then record the result
        for _ in range(2):
            assert health.blocked_for("1") == 0.0
            health.record("1", False)
            assert health.availability("1") is not Availability.OFFLINE
        assert "is offline" not in caplog.text
        assert health.blocked_for("1") == 0.0
        health.record("1", False)
        assert health.availability("1") is Availability.OFFLINE
        assert drained(events)[-1] == ("1", "offline")
        assert "a device on bus1 is offline" in caplog.text

    asyncio.run(scenario())


def test_success_after_the_night_is_online():
    async def scenario():
        clock = FakeClock()
        night = [True]
        health, _ = make(clock, window=lambda utc: night[0])
        for _ in range(3):
            health.record("1", False)
        night[0] = False
        assert health.blocked_for("1") == 0.0
        health.record("1", True)
        assert health.availability("1") is Availability.ONLINE

    asyncio.run(scenario())


def test_block_of_an_offline_device_is_not_cleared_by_the_rule():
    async def scenario():
        clock = FakeClock()
        health, _ = make(clock, window=lambda utc: False)
        for _ in range(3):
            health.record("1", False)
        assert health.availability("1") is Availability.OFFLINE
        assert health.blocked_for("1") == 10.0

    asyncio.run(scenario())
