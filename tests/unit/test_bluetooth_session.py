"""One battery at a time over one radio: connect, ask, always disconnect."""

import asyncio
import contextlib
import logging

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.log_subject import SUBJECT
from confluxius.core.resources import ResourceManager, ResourceStatus
from confluxius.plugin_api import CommunicationError, Priority
from confluxius.transports import resource_spec
from confluxius.transports.memory_radio import MemoryDevice, MemoryRadio

A, B, C, E = (f"AA:BB:CC:DD:EE:0{n}" for n in range(1, 5))
ENTRY = {"id": "radio", "kind": "bluetooth", "adapter": "x"}


def spec():
    from confluxius.config.validation import RESOURCE_SCHEMA
    from confluxius.plugin_api.schema import validate

    entry, issues = validate(RESOURCE_SCHEMA, ENTRY)
    assert not issues
    return resource_spec(entry)


def echo(_characteristic, data):
    return [data[:1], data[1:]]


class Rig:
    def __init__(self, **devices):
        self.clock = FakeClock()
        names = {"a": A, "b": B, "c": C, "e": E}
        self.radio = MemoryRadio(
            self.clock, {names[k]: v for k, v in (devices or {"a": battery()}).items()}
        )
        self.manager = ResourceManager(self.clock, EventBus())
        self.manager.register(spec(), self.radio)

    async def start(self):
        await self.manager.open_all()
        self.run = asyncio.create_task(self.manager.run())
        await self.clock.advance(0)
        self.session = self.manager.session("radio")
        return self

    async def stop(self):
        self.run.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.run

    async def pass_time(self, seconds):
        """In small steps: a long chain of tasks needs more turns of the loop than one step
        of the clock gives it."""
        for _ in range(int(seconds * 4)):
            await self.clock.advance(0.25)

    async def ask(self, address=A, priority=Priority.SCHEDULED, max_wait=None):
        wait = self.manager.spec("radio").queue_timeout if max_wait is None else max_wait
        async with self.session.transaction(address, priority, max_wait=wait) as link:
            await link.subscribe("ffe1")
            await link.write("ffe1", b"abc", response=False)
            got = b""
            while len(got) < 3:
                got += await link.receive_some()
            return got

    async def ask_twice(self, address=A):
        """As a plugin that asks again after a failed connection, in the same transaction."""
        async with self.session.transaction(address, Priority.MANUAL) as link:
            for last in (False, True):
                try:
                    await link.subscribe("ffe1")
                    await link.write("ffe1", b"abc", response=False)
                    return await link.receive_some()
                except CommunicationError as error:
                    if last or error.code != "connect_failed":
                        raise

    async def outcome(self, seconds, *args, **kwargs):
        """The answer or the code, and how long it took."""
        started = self.clock.monotonic()
        task = asyncio.create_task(self.ask(*args, **kwargs))
        task.add_done_callback(lambda _: setattr(self, "took", self.clock.monotonic() - started))
        await self.clock.advance(seconds)
        assert task.done()
        error = task.exception()
        return error.code if isinstance(error, CommunicationError) else task.result()


def battery(**kwargs):
    return MemoryDevice("P-24100BNN160-1", echo, **kwargs)


def play(rig, scenario):
    async def main():
        await rig.start()
        try:
            return await scenario(rig)
        finally:
            await rig.stop()

    return asyncio.run(main())


def test_a_transaction_connects_reads_and_disconnects():
    async def scenario(rig):
        async with rig.session.transaction(A, Priority.MANUAL) as link:
            assert link.address == A
            assert rig.radio.connects == 0  # not before it is needed
        assert await rig.outcome(5) == b"abc"
        return rig.radio

    radio = play(Rig(), scenario)
    assert (radio.connects, radio.disconnects, radio.connected) == (1, 1, set())
    assert radio.devices[A].written == [("ffe1", b"abc", False)]


def test_an_address_in_small_letters_is_the_same_device():
    async def scenario(rig):
        return await rig.outcome(5, A.lower())

    assert play(Rig(), scenario) == b"abc"


def test_settle_waits_before_the_request():
    async def scenario(rig):
        async def ask():
            async with rig.session.transaction(A, Priority.MANUAL) as link:
                await link.subscribe("fff1", "fff4", settle=1.0)
                await link.write("fff2", b"x", response=True)

        task = asyncio.create_task(ask())
        await rig.clock.advance(1.5)
        assert rig.radio.devices[A].subscribed == ["fff1", "fff4"]
        assert rig.radio.devices[A].written == []
        await rig.clock.advance(1)
        await task
        return rig.radio.devices[A].written

    assert play(Rig(), scenario) == [("fff2", b"x", True)]


def test_disconnected_after_an_error_of_the_plugin():
    async def scenario(rig):
        async def ask():
            async with rig.session.transaction(A, Priority.MANUAL) as link:
                await link.subscribe("ffe1")
                raise RuntimeError("plugin")

        task = asyncio.create_task(ask())
        await rig.clock.advance(2)
        assert isinstance(task.exception(), RuntimeError)
        return rig.radio.connected

    assert play(Rig(), scenario) == set()


@pytest.mark.parametrize("after", [0.5, 2.0])  # while connecting, while waiting for the answer
def test_disconnected_after_a_cancellation(after):
    async def scenario(rig):
        task = asyncio.create_task(rig.ask())
        await rig.clock.advance(after)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert rig.radio.connected == set() and not rig.radio.lock.locked()
        rig.radio.devices[A].answer = echo
        return await rig.outcome(5)  # the queue is free again

    assert play(Rig(a=MemoryDevice("x")), scenario) == b"abc"


@pytest.mark.parametrize("after", [0.5, 2.0])
def test_disconnected_when_the_platform_stops(after):
    async def scenario(rig):
        task = asyncio.create_task(rig.ask())
        await rig.clock.advance(after)
        closing = asyncio.create_task(rig.manager.close(rig.clock.monotonic() + 10))
        await rig.clock.advance(0.5)
        assert task.done() and task.exception().code == "closed"
        assert rig.radio.connected == set() and not rig.radio.lock.locked()
        await rig.clock.advance(10)
        await closing

    play(Rig(a=MemoryDevice("x")), scenario)


def test_a_plugin_that_forgets_the_time_loses_the_connection():
    async def scenario(rig):
        never = asyncio.Event()

        async def ask():
            async with rig.session.transaction(A, Priority.MANUAL) as link:
                await link.subscribe("ffe1")
                await never.wait()
                await link.receive_some()

        task = asyncio.create_task(ask())
        await rig.clock.advance(31)
        assert rig.radio.connected == set()
        assert await rig.outcome(5, B) == b"abc"  # the others go on
        never.set()
        with pytest.raises(CommunicationError, match="transaction_limit"):
            await task
        return rig.radio.disconnects

    assert play(Rig(a=battery(), b=battery()), scenario) == 2


def test_one_battery_at_a_time():
    async def scenario(rig):
        tasks = [asyncio.create_task(rig.ask(address)) for address in (A, B, C, E)]
        await rig.pass_time(10)
        return [t.result() for t in tasks]

    rig = Rig(a=battery(), b=battery(), c=battery(), e=battery())
    assert play(rig, scenario) == [b"abc"] * 4
    assert rig.radio.most == 1


def test_a_missing_battery_blocks_only_itself():
    async def scenario(rig):
        for _ in range(3):
            gone = asyncio.create_task(rig.ask(A))
            others = [asyncio.create_task(rig.ask(address)) for address in (B, C, E)]
            await rig.pass_time(35)
            assert gone.exception().code == "device_not_found"
            # they waited behind the missing one for longer than a queue on a cable allows
            assert [t.result() for t in others] == [b"abc"] * 3
        assert await rig.outcome(1, A) == "device_blocked"
        assert await rig.outcome(5, B) == b"abc"
        return rig.manager.status_of("radio")

    rig = Rig(a=battery(present=False), b=battery(), c=battery(), e=battery())
    assert play(rig, scenario) is ResourceStatus.OPEN


def test_a_missing_battery_takes_thirty_seconds_at_most():
    async def scenario(rig):
        code = await rig.outcome(40)
        return code, rig.took

    code, took = play(Rig(a=battery(present=False)), scenario)
    assert code == "device_not_found" and took <= 30.01


def test_no_answer():
    async def scenario(rig):
        return await rig.outcome(20), rig.took, rig.radio.connected

    # one second for the connection, six for the answer
    assert play(Rig(a=MemoryDevice("x")), scenario) == ("response_timeout", 7.0, set())


def test_a_trickle_does_not_stretch_the_answer():
    async def scenario(rig):
        async def ask():
            async with rig.session.transaction(A, Priority.MANUAL) as link:
                await link.subscribe("ffe1")
                await link.write("ffe1", b"abc", response=False)
                await link.receive_some()
                await link.receive_some()
                await rig.clock.sleep(4)
                await link.receive_some()

        task = asyncio.create_task(ask())
        await rig.clock.advance(7.1)
        return task.exception().code

    assert play(Rig(), scenario) == "response_timeout"


@pytest.mark.parametrize("trouble", ["refuses", "drops"])
def test_a_failing_connection(trouble):
    async def scenario(rig):
        code = await rig.outcome(10)
        return code, rig.radio.connected, rig.manager.status_of("radio")

    rig = Rig(a=battery(**{trouble: True}))
    assert play(rig, scenario) == ("connect_failed", set(), ResourceStatus.OPEN)


def test_radio_off_and_on_again(caplog):
    caplog.set_level(logging.INFO)

    async def scenario(rig):
        rig.radio.problem = "bluetooth_off"
        assert await rig.outcome(2) == "resource_unavailable"
        assert rig.manager.status_of("radio") is ResourceStatus.FAILED
        await rig.clock.advance(20)
        assert await rig.outcome(1) == "resource_unavailable"
        rig.radio.problem = ""
        await rig.clock.advance(320)
        assert rig.manager.status_of("radio") is ResourceStatus.OPEN
        return await rig.outcome(5)

    assert play(Rig(), scenario) == b"abc"
    assert "bluetooth_off" in caplog.text and A not in caplog.text


def test_a_radio_that_is_off_at_the_start(caplog):
    rig = Rig()
    rig.radio.problem = "bluetooth_off"

    async def scenario(rig):
        return rig.manager.status_of("radio")

    assert play(rig, scenario) is ResourceStatus.FAILED
    assert "cannot be opened: bluetooth_off" in caplog.text


def test_bytes_are_refused():
    async def scenario(rig):
        codes = []
        async with rig.session.transaction(A, Priority.MANUAL) as link:
            for call in (link.send(b"x"), link.receive(1)):
                with pytest.raises(CommunicationError) as caught:
                    await call
                codes.append(caught.value.code)
        return codes

    assert play(Rig(), scenario) == ["not_transactional"] * 2


def test_reading_without_a_connection_is_refused():
    async def scenario(rig):
        async with rig.session.transaction(A, Priority.MANUAL) as link:
            with pytest.raises(CommunicationError, match="connection_closed"):
                await link.receive_some()

    play(Rig(), scenario)


def twice(rig, seconds=20):
    async def scenario(rig):
        started = rig.clock.monotonic()
        task = asyncio.create_task(rig.ask_twice())
        task.add_done_callback(lambda _: setattr(rig, "took", rig.clock.monotonic() - started))
        await rig.pass_time(seconds)
        assert rig.radio.connected == set() and not rig.radio.lock.locked()
        error = task.exception()
        return error.code if error else task.result()

    return play(rig, scenario)


@pytest.mark.parametrize("trouble", ["refusals", "breaks"])
def test_a_second_attempt_in_the_same_transaction(trouble):
    rig = Rig(a=battery(**{trouble: 1}))
    assert twice(rig) == b"a"
    # one second for each connection and one between them
    assert rig.took == pytest.approx(3.0, abs=0.3)
    assert rig.radio.most == 1 and rig.radio.connects == rig.radio.disconnects


def test_the_second_attempt_is_the_last():
    async def scenario(rig):
        async def ask():
            codes = []
            async with rig.session.transaction(A, Priority.MANUAL) as link:
                for _ in range(4):
                    with pytest.raises(CommunicationError) as caught:
                        await link.subscribe("ffe1")
                    codes.append(caught.value.code)
            return codes

        task = asyncio.create_task(ask())
        await rig.pass_time(20)
        return task.result()

    rig = Rig(a=battery(refuses=True))
    assert play(rig, scenario) == ["connect_failed"] * 4
    assert rig.radio.devices[A].attempts == 2


def test_no_second_attempt_without_time_for_it():
    rig = Rig(a=battery(refusals=1))
    rig.radio.connect_time = 26.0
    assert twice(rig, 40) == "connect_failed"
    assert rig.radio.devices[A].attempts == 1


def test_a_missing_battery_gets_no_second_attempt():
    rig = Rig(a=battery(present=False))
    assert twice(rig, 40) == "device_not_found"
    assert rig.took <= 30.3


@pytest.mark.parametrize("after", [1.5, 2.5])  # in the pause, while connecting again
def test_stopping_during_the_second_attempt(after):
    async def scenario(rig):
        task = asyncio.create_task(rig.ask_twice())
        await rig.pass_time(after)
        closing = asyncio.create_task(rig.manager.close(rig.clock.monotonic() + 10))
        await rig.pass_time(1)
        assert task.done() and task.exception().code == "closed"
        assert rig.radio.connected == set() and not rig.radio.lock.locked()
        await rig.clock.advance(10)
        await closing

    play(Rig(a=battery(refusals=1)), scenario)


@pytest.mark.parametrize("after", [1.5, 2.5])
def test_cancelled_during_the_second_attempt(after):
    async def scenario(rig):
        task = asyncio.create_task(rig.ask_twice())
        await rig.pass_time(after)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert rig.radio.connected == set() and not rig.radio.lock.locked()
        return await rig.outcome(5)

    assert play(Rig(a=battery(refusals=1)), scenario) == b"abc"


def test_the_log_names_phase_attempt_and_device(caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(a=battery(breaks=1))
    token = SUBJECT.set("battery_1/main")
    try:
        assert twice(rig) == b"a"
    finally:
        SUBJECT.reset(token)
    lines = [r.getMessage() for r in caplog.records if r.name == "confluxius.core.bluetooth"]
    assert lines == [
        "bluetooth battery_1/main: answer failed, attempt 1, after 1.0 s: broken off",
        "bluetooth battery_1/main: attempt 2 answered",
    ]
    assert A not in caplog.text


def test_a_smooth_reading_logs_nothing(caplog):
    caplog.set_level(logging.INFO)
    assert twice(Rig()) == b"a"
    assert "confluxius.core.bluetooth" not in {r.name for r in caplog.records}
