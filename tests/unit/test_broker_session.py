import asyncio

import pytest
from broker_fakes import ScriptedProtocol, SplitWrite, bench, settle

from confluxius.core.clock import FakeClock
from confluxius.core.messages import BrokerRefused
from confluxius.plugin_api import CommunicationError, Message
from confluxius.transports.memory import MemoryTransport


async def connected(clock, *filters, transport_class=MemoryTransport):
    """A started and running session with one subscription per filter."""
    session, broker, errors = bench(clock, transport_class=transport_class)
    subs = [session.subscribe(f) for f in filters]
    starting = asyncio.ensure_future(session.start())
    await settle()
    assert await broker.read_some(0.0) == b"C;"
    await broker.write(b"c;")
    await settle()
    if filters:
        assert await broker.read_some(0.0) == b"S" + ",".join(filters).encode() + b";"
        await broker.write(b"a1;")
    await starting
    runner = asyncio.ensure_future(session.run())
    await settle()
    return session, broker, errors, subs, runner


async def shutdown(session, runner, *subs):
    session.close()
    for sub in subs:
        await sub.aclose()
    await asyncio.gather(runner, return_exceptions=True)


async def ready(sub):
    """The next message if one is queued, else None."""
    task = asyncio.ensure_future(sub.__anext__())
    await settle()
    if task.done():
        return task.result()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return None


def test_start_sends_connect_then_one_subscribe_for_all_filters():
    async def main():
        clock = FakeClock()
        session, broker, _errors = bench(clock)
        first, second = session.subscribe("a/#"), session.subscribe("b/c")
        starting = asyncio.ensure_future(session.start())
        await settle()
        assert await broker.read_some(0.0) == b"C;"
        await broker.write(b"c;")
        await settle()
        assert await broker.read_some(0.0) == b"Sa/#,b/c;"
        await broker.write(b"a1;")
        await starting
        await first.aclose()
        await second.aclose()
        session.close()

    asyncio.run(main())


def test_refused_connect_raises_without_text():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock)
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"r4;")
        with pytest.raises(BrokerRefused) as raised:
            await starting
        assert raised.value.reason == 4
        assert str(raised.value) == "refused 4"
        session.close()

    asyncio.run(main())


def test_missing_connack_times_out_after_response_timeout():
    async def main():
        clock = FakeClock()
        session, _, _ = bench(clock)
        starting = asyncio.ensure_future(session.start())
        await settle()
        await clock.advance(4.0)
        assert not starting.done()
        await clock.advance(1.0)
        with pytest.raises(TimeoutError):
            await starting
        session.close()

    asyncio.run(main())


def test_missing_suback_times_out_after_response_timeout():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock)
        sub = session.subscribe("a")
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await settle()
        await clock.advance(5.0)
        with pytest.raises(TimeoutError):
            await starting
        await sub.aclose()
        session.close()

    asyncio.run(main())


def test_messages_reach_every_matching_subscriber_once():
    async def main():
        clock = FakeClock()
        session, broker, errors, subs, runner = await connected(clock, "a/#", "a/b", "c")
        await broker.write(b"ma/b;")
        await settle()
        first, second, third = subs
        assert (await ready(first)).topic == "a/b"
        assert (await ready(second)).topic == "a/b"
        assert await ready(first) is None and await ready(second) is None
        assert await ready(third) is None
        assert session.messages == 1 and session.dropped == 0 and errors == []
        await shutdown(session, runner, *subs)

    asyncio.run(main())


def test_slow_subscriber_drops_oldest_and_others_get_everything():
    async def main():
        clock = FakeClock()
        session, broker, _, subs, runner = await connected(clock, "a/#")
        slow = subs[0]
        fast = session.subscribe("a/#")  # same filter: no second SUBSCRIBE
        seen = []
        for batch in range(30):
            await broker.write(b"".join(b"ma/%d;" % (batch * 10 + i) for i in range(10)))
            await settle()
            while (message := await ready(fast)) is not None:
                seen.append(message.topic)
        assert len(seen) == 300  # the read loop was never held up by the slow one
        kept = []
        while (message := await ready(slow)) is not None:
            kept.append(message.topic)
        assert len(kept) == 256
        assert kept[0] == "a/44" and kept[-1] == "a/299"
        assert session.dropped == 44 and session.messages == 300
        await shutdown(session, runner, slow, fast)

    asyncio.run(main())


def test_new_filter_sends_subscribe_and_last_leaver_sends_unsubscribe():
    async def main():
        clock = FakeClock()
        session, broker, errors, _subs, runner = await connected(clock)
        first = session.subscribe("x")
        await settle()
        assert await broker.read_some(0.0) == b"Sx;"
        await broker.write(b"a1;")
        second = session.subscribe("x")
        await settle()
        assert await broker.read_some(0.0) == b"Sx;"  # for the retained messages
        await broker.write(b"a2;")
        await settle()
        assert await broker.read_some(0.0) == b""  # once
        await first.aclose()
        await settle()
        assert await broker.read_some(0.0) == b""
        await second.aclose()
        assert await broker.read_some(0.0) == b""  # aclose does no wire work itself
        await settle()
        assert await broker.read_some(0.0) == b"Ux;"
        await broker.write(b"a3;")
        await settle()
        assert errors == []
        await shutdown(session, runner)

    asyncio.run(main())


def test_a_second_subscriber_of_a_refused_filter_does_not_ask_again():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        first = session.subscribe("x")
        await settle()
        assert await broker.read_some(0.0) == b"Sx;"
        await broker.write(b"x1;")
        await settle()
        second = session.subscribe("x")
        await settle()
        assert await broker.read_some(0.0) == b""
        with pytest.raises(CommunicationError):
            await second.__anext__()
        assert errors == []
        await shutdown(session, runner, first, second)

    asyncio.run(main())


def test_filter_added_during_the_handshake_goes_out_after_it():
    async def main():
        clock = FakeClock()
        session, broker, errors = bench(clock)
        first = session.subscribe("a")
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await settle()
        assert await broker.read_some(0.0) == b"C;Sa;"
        late = session.subscribe("late")
        await broker.write(b"a1;")
        await starting
        runner = asyncio.ensure_future(session.run())
        await settle()
        assert await broker.read_some(0.0) == b"Slate;"
        assert errors == []
        await shutdown(session, runner, first, late)

    asyncio.run(main())


def test_dropped_subscription_is_released_by_the_backstop():
    async def main():
        clock = FakeClock()
        session, broker, _, _subs, runner = await connected(clock)
        stray = session.subscribe("x")
        await settle()
        assert await broker.read_some(0.0) == b"Sx;"
        await broker.write(b"a1;")
        await settle()
        del stray  # never closed
        await settle()
        assert await broker.read_some(0.0) == b"Ux;"
        await broker.write(b"a2;")
        await shutdown(session, runner)

    asyncio.run(main())


def test_refused_filter_ends_its_subscribers_with_subscription_refused():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        sub = session.subscribe("x")
        await settle()
        assert await broker.read_some(0.0) == b"Sx;"
        await broker.write(b"x1;")
        await settle()
        with pytest.raises(CommunicationError) as raised:
            await sub.__anext__()
        assert raised.value.code == "subscription_refused"
        assert errors == []  # the connection is fine
        await shutdown(session, runner, sub)

    asyncio.run(main())


def test_qos1_publish_waits_for_its_acknowledgement():
    async def main():
        clock = FakeClock()
        session, broker, _, _, runner = await connected(clock)
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        assert await broker.read_some(0.0) == b"Mt;"
        assert not publishing.done()
        await broker.write(b"a1;")
        await settle()
        assert publishing.done() and publishing.result() is None
        await shutdown(session, runner)

    asyncio.run(main())


def test_qos0_publish_returns_after_the_write():
    async def main():
        clock = FakeClock()
        session, broker, _, _, runner = await connected(clock)
        await session.publish(Message("t", b"v"))
        assert await broker.read_some(0.0) == b"Mt;"
        await shutdown(session, runner)

    asyncio.run(main())


def test_qos1_publish_without_ack_is_response_timeout_and_connection_stays():
    async def main():
        clock = FakeClock()
        session, _broker, errors, _, runner = await connected(clock)
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        await clock.advance(5.0)
        with pytest.raises(CommunicationError) as raised:
            await publishing
        assert raised.value.code == "response_timeout"
        assert errors == [] and not runner.done()
        await session.publish(Message("t", b"v"))  # still usable
        await shutdown(session, runner)

    asyncio.run(main())


def test_concurrent_publishes_never_interleave():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock, transport_class=SplitWrite)
        await clock.advance(59.5)
        await broker.read_some(0.0)
        tasks = [asyncio.ensure_future(session.publish(Message(f"t{i}", b"v"))) for i in range(20)]
        await clock.advance(0.5)  # the PINGREQ falls due while the publications are written
        await settle()
        await asyncio.gather(*tasks)
        await settle()
        wire = await broker.read_some(0.0)
        parts = wire.split(b";")
        assert parts.pop() == b""
        assert sorted(parts) == sorted([b"P"] + [b"Mt%d" % i for i in range(20)])
        assert errors == []
        await shutdown(session, runner)

    asyncio.run(main())


@pytest.mark.parametrize("transport_class", [MemoryTransport, SplitWrite])
def test_cancelled_publisher_does_not_fail_the_connection(transport_class):
    async def main():
        clock = FakeClock()
        loop = asyncio.get_running_loop()
        problems = []
        loop.set_exception_handler(lambda _loop, context: problems.append(context))
        session, broker, errors, _, runner = await connected(clock, transport_class=transport_class)
        task = asyncio.ensure_future(session.publish(Message("t", b"v")))
        for _ in range(3):
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await settle()
        assert errors == [] and not runner.done()
        assert await broker.read_some(0.0) == b"Mt;"  # the packet is complete on the wire
        await session.publish(Message("u", b"v"))  # and the connection is still usable
        assert await broker.read_some(0.0) == b"Mu;"
        await shutdown(session, runner)
        await settle()
        assert errors == [] and problems == []

    asyncio.run(main())


def test_cancelled_publisher_does_not_release_the_write_lock_early():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock, transport_class=SplitWrite)
        first = asyncio.ensure_future(session.publish(Message("a", b"v")))
        second = asyncio.ensure_future(session.publish(Message("b", b"v")))
        for _ in range(3):
            await asyncio.sleep(0)
        first.cancel()  # while its first half is written
        await asyncio.gather(first, return_exceptions=True)
        await asyncio.gather(second)
        await settle()
        assert await broker.read_some(0.0) == b"Ma;Mb;"
        assert errors == []
        await shutdown(session, runner)

    asyncio.run(main())


def test_write_error_still_fails_the_connection_and_reaches_the_caller():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        broker.break_link()
        with pytest.raises(CommunicationError) as raised:
            await session.publish(Message("t", b"v"))
        assert raised.value.code == "connection_closed"
        await settle()
        assert errors == ["OSError"]
        await shutdown(session, runner)

    asyncio.run(main())


def test_close_ends_a_write_in_flight_without_error_or_dangling_task():
    async def main():
        clock = FakeClock()
        session, _broker, errors, _, runner = await connected(clock, transport_class=SplitWrite)
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v")))
        for _ in range(3):
            await asyncio.sleep(0)
        session.close()
        await asyncio.gather(publishing, return_exceptions=True)
        await asyncio.gather(runner, return_exceptions=True)
        await settle()
        assert errors == []
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []

    asyncio.run(main())


class ExhaustedProtocol(ScriptedProtocol):
    """Every packet that needs an identifier fails like the real one with all ids in use."""

    exhausted = False

    def publish(self, message):
        if self.exhausted and message.qos == 1:
            raise RuntimeError("no free packet identifier")
        return super().publish(message)

    def subscribe(self, filters):
        if self.exhausted:
            raise RuntimeError("no free packet identifier")
        return super().subscribe(filters)


def exhausting_factory(made):
    def factory():
        proto = ExhaustedProtocol()
        made.append(proto)
        return proto

    return factory


def test_exhausted_packet_ids_fail_the_session_and_the_caller_gets_connection_closed():
    async def main():
        clock = FakeClock()
        made = []
        session, broker, errors = bench(clock, protocol_factory=exhausting_factory(made))
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await starting
        runner = asyncio.ensure_future(session.run())
        await settle()
        made[-1].exhausted = True
        with pytest.raises(CommunicationError) as raised:
            await session.publish(Message("t", b"v", qos=1))
        assert raised.value.code == "connection_closed"  # not a ValueError
        await settle()
        assert errors == ["RuntimeError"]
        await shutdown(session, runner)

    asyncio.run(main())


def test_exhausted_packet_ids_on_subscribe_fail_the_session():
    async def main():
        clock = FakeClock()
        made = []
        session, broker, errors = bench(clock, protocol_factory=exhausting_factory(made))
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await starting
        runner = asyncio.ensure_future(session.run())
        await settle()
        made[-1].exhausted = True
        sub = session.subscribe("a")
        await settle()
        assert errors == ["RuntimeError"]
        await shutdown(session, runner, sub)

    asyncio.run(main())


class BrokenProtocol(ScriptedProtocol):
    broken = False

    def subscribe(self, filters):
        if self.broken:
            raise CommunicationError("frame_error")
        return super().subscribe(filters)


def test_communication_error_from_plugin_code_in_a_sync_fails_the_session():
    async def main():
        clock = FakeClock()
        made = []

        def factory():
            made.append(BrokenProtocol())
            return made[-1]

        session, broker, errors = bench(clock, protocol_factory=factory)
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await starting
        runner = asyncio.ensure_future(session.run())
        await settle()
        made[-1].broken = True
        sub = session.subscribe("a")
        await settle()
        assert errors == ["frame_error"]
        await shutdown(session, runner, sub)

    asyncio.run(main())


def test_replaced_pending_entry_is_not_removed_by_a_leaving_publisher():
    async def main():
        clock = FakeClock()
        session, _broker, errors, _, runner = await connected(clock)
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        (token,) = session._pending
        other = asyncio.get_running_loop().create_future()
        session._pending[token] = other  # the token now belongs to someone else
        publishing.cancel()
        await asyncio.gather(publishing, return_exceptions=True)
        assert session._pending.get(token) is other
        other.cancel()
        await shutdown(session, runner)
        assert errors == []

    asyncio.run(main())


def test_inbound_qos1_reply_is_written():
    async def main():
        clock = FakeClock()
        session, broker, _, subs, runner = await connected(clock, "a")
        await broker.write(b"qa;")
        await settle()
        assert await broker.read_some(0.0) == b"A;"
        assert (await ready(subs[0])).qos == 1
        await shutdown(session, runner, *subs)

    asyncio.run(main())


def test_skipped_packet_is_counted_as_dropped():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        await broker.write(b"s;")
        await settle()
        assert session.dropped == 1 and session.messages == 0 and errors == []
        await shutdown(session, runner)

    asyncio.run(main())


def test_silent_broker_fails_the_resource_after_keepalive_and_timeout():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        await clock.advance(59.0)
        assert await broker.read_some(0.0) == b""
        await clock.advance(1.0)
        assert await broker.read_some(0.0) == b"P;"
        await clock.advance(4.0)
        assert errors == [] and not runner.done()
        await clock.advance(1.0)
        assert errors == ["response_timeout"]
        assert runner.done()
        await shutdown(session, runner)

    asyncio.run(main())


def test_silent_broker_is_detected_while_publishing():
    async def main():
        clock = FakeClock()
        session, _broker, errors, _, runner = await connected(clock)
        results = []
        for _ in range(12):
            results.append(asyncio.ensure_future(session.publish(Message("t", b"v", qos=1))))
            await clock.advance(5.0)
        await clock.advance(4.0)
        assert errors == []
        await clock.advance(1.0)
        assert errors == ["response_timeout"]
        outcomes = await asyncio.gather(*results, return_exceptions=True)
        assert all(isinstance(o, CommunicationError) for o in outcomes)
        await shutdown(session, runner)

    asyncio.run(main())


def test_any_inbound_byte_answers_the_ping():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        await clock.advance(60.0)
        assert await broker.read_some(0.0) == b"P;"
        await broker.write(b"ma;")  # a publication instead of PINGRESP
        await settle()
        await clock.advance(5.0)
        assert errors == [] and not runner.done()
        await shutdown(session, runner)

    asyncio.run(main())


def test_frame_error_fails_the_resource():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        await broker.write(b"!;")
        await settle()
        assert errors == ["frame_error"]
        assert runner.done()
        await shutdown(session, runner)

    asyncio.run(main())


def test_plain_exception_from_plugin_code_fails_the_resource_by_type_name():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        await broker.write(b"?;")
        await settle()
        assert errors == ["UnicodeDecodeError"]
        await shutdown(session, runner)

    asyncio.run(main())


def test_broken_link_fails_the_resource_with_the_error_type():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        broker.break_link()
        await settle()
        assert errors == ["OSError"]
        await shutdown(session, runner)

    asyncio.run(main())


def test_connection_loss_ends_waiting_publications_but_keeps_subscribers():
    async def main():
        clock = FakeClock()
        session, broker, _errors, subs, runner = await connected(clock, "a")
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        broker.break_link()
        await settle()
        with pytest.raises(CommunicationError) as raised:
            await publishing
        assert raised.value.code == "connection_closed"
        assert await ready(subs[0]) is None  # still subscribed, nothing raised
        with pytest.raises(CommunicationError) as unavailable:
            await session.publish(Message("t", b"v"))
        assert unavailable.value.code == "resource_unavailable"
        await shutdown(session, runner, *subs)

    asyncio.run(main())


def test_close_ends_waiting_subscribers_and_publishers():
    async def main():
        clock = FakeClock()
        session, _broker, errors, subs, runner = await connected(clock, "a")
        waiting = asyncio.ensure_future(subs[0].__anext__())
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        session.close()
        await settle()
        with pytest.raises(CommunicationError) as closed:
            await waiting
        assert closed.value.code == "closed"
        with pytest.raises(CommunicationError) as lost:
            await publishing
        assert lost.value.code == "connection_closed"
        await asyncio.gather(runner, return_exceptions=True)
        assert runner.done() and errors == []

    asyncio.run(main())


def test_run_cancelled_leaves_no_task_behind():
    async def main():
        clock = FakeClock()
        session, _, errors, _, runner = await connected(clock)
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await settle()
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []
        assert errors == []
        session.close()

    asyncio.run(main())


def test_stop_sends_disconnect():
    async def main():
        clock = FakeClock()
        session, broker, _, _, runner = await connected(clock)
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await session.stop(1.0)
        assert await broker.read_some(0.0) == b"D;"
        session.close()

    asyncio.run(main())


def test_restart_uses_a_fresh_state_machine():
    async def main():
        clock = FakeClock()
        made = []

        def factory():
            made.append(ScriptedProtocol())
            return made[-1]

        session, broker, _ = bench(clock, protocol_factory=factory)
        sub = session.subscribe("a")
        for _ in range(2):
            starting = asyncio.ensure_future(session.start())
            await settle()
            await broker.write(b"c;")
            await settle()
            assert await broker.read_some(0.0) == b"C;Sa;"
            await broker.write(b"a1;")  # the token restarts at 1 on every connection
            await starting
        session.close()
        await sub.aclose()
        assert len(made) == 3  # one for the questions about filters, one per start

    asyncio.run(main())


def test_publish_while_not_connected_is_resource_unavailable():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock)
        with pytest.raises(CommunicationError) as raised:
            await session.publish(Message("t", b"v"))
        assert raised.value.code == "resource_unavailable"
        assert await broker.read_some(0.0) == b""
        session.close()

    asyncio.run(main())


def test_invalid_filter_and_topic_are_value_errors():
    async def main():
        clock = FakeClock()
        session, broker, _, _, runner = await connected(clock)
        with pytest.raises(ValueError):
            session.subscribe("a/#/b")
        with pytest.raises(ValueError):
            await session.publish(Message("a/+", b""))
        with pytest.raises(ValueError):
            await session.publish(Message("t", b"", qos=2))
        await settle()
        assert await broker.read_some(0.0) == b""
        await shutdown(session, runner)

    asyncio.run(main())


def test_unsubscribe_without_ack_fails_the_resource():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        sub = session.subscribe("x")
        await settle()
        await broker.write(b"a1;")
        await settle()
        await sub.aclose()
        await settle()
        assert await broker.read_some(0.0) == b"Sx;Ux;"
        await clock.advance(5.0)
        assert errors == ["response_timeout"]
        await shutdown(session, runner)

    asyncio.run(main())


def test_cancelled_filter_sync_leaves_consistent_state():
    async def main():
        clock = FakeClock()
        session, broker, _errors, _, runner = await connected(clock)
        sub = session.subscribe("x")
        await settle()
        assert await broker.read_some(0.0) == b"Sx;"  # waiting for the SUBACK
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        runner = asyncio.ensure_future(session.run())
        await settle()
        assert await broker.read_some(0.0) == b"Sx;"  # not forgotten, sent again
        await broker.write(b"x2;")
        await settle()
        with pytest.raises(CommunicationError) as raised:
            await sub.__anext__()
        assert raised.value.code == "subscription_refused"  # the refusal is noticed
        await shutdown(session, runner, sub)

    asyncio.run(main())


def test_writers_waiting_on_the_lock_do_not_write_to_a_failed_connection():
    async def main():
        clock = FakeClock()
        session, broker, errors, _, runner = await connected(clock)
        async with session._write_lock:
            tasks = [
                asyncio.ensure_future(session.publish(Message(f"t{i}", b""))) for i in range(3)
            ]
            await settle()
            session._fail("frame_error")
        await settle()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert [r.code for r in results] == ["connection_closed"] * 3
        assert await broker.read_some(0.0) == b""
        assert errors == ["frame_error"]
        await shutdown(session, runner)

    asyncio.run(main())


def test_failing_protocol_factory_fails_the_resource_by_type_name():
    async def main():
        clock = FakeClock()

        def factory():
            raise RuntimeError("secret-looking text")

        session, _, errors = bench(clock, protocol_factory=factory)
        with pytest.raises(CommunicationError) as raised:
            session.subscribe("a")
        assert raised.value.code == "resource_unavailable"
        await session.run()  # reports the failure at once
        assert errors == ["RuntimeError"]
        session.close()

    asyncio.run(main())


def test_skipped_reply_is_written():
    async def main():
        clock = FakeClock()
        session, broker, _, _, runner = await connected(clock)
        await broker.write(b"t;")
        await settle()
        assert await broker.read_some(0.0) == b"A;" and session.dropped == 1
        await shutdown(session, runner)

    asyncio.run(main())


def test_refused_filter_is_retried_on_reconnect_and_works_when_granted():
    async def main():
        clock = FakeClock()
        session, broker, _errors, _, runner = await connected(clock)
        sub = session.subscribe("x")
        await settle()
        await broker.write(b"x1;")
        await settle()
        with pytest.raises(CommunicationError):
            await sub.__anext__()
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        starting = asyncio.ensure_future(session.start())  # a reconnect
        await settle()
        await broker.write(b"c;")
        await settle()
        # the first SUBSCRIBE, then CONNECT and the filter again
        assert await broker.read_some(0.0) == b"Sx;C;Sx;"
        await broker.write(b"a1;")
        await starting
        runner = asyncio.ensure_future(session.run())
        await settle()
        await broker.write(b"mx;")
        await settle()
        assert (await sub.__anext__()).topic == "x"
        await shutdown(session, runner, sub)

    asyncio.run(main())


def test_filter_added_while_failed_is_subscribed_after_the_reopen():
    async def main():
        clock = FakeClock()
        session, broker, errors, subs, runner = await connected(clock, "a")
        broker.break_link()
        await settle()
        assert errors == ["OSError"] and runner.done()
        late = session.subscribe("late")
        broker.repair()
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await settle()
        assert await broker.read_some(0.0) == b"C;Sa,late;"
        await broker.write(b"a1;")
        await starting
        runner = asyncio.ensure_future(session.run())
        await settle()
        await broker.write(b"mlate;")
        await settle()
        assert (await late.__anext__()).topic == "late"
        await shutdown(session, runner, late, *subs)

    asyncio.run(main())


STATUS = ("x/status", "online", "offline")


async def start_with_status(session, broker, token):
    """One connection of a session with a status topic: CONNECT, then the status PUBLISH."""
    starting = asyncio.ensure_future(session.start())
    await settle()
    assert await broker.read_some(0.0) == b"C;"
    await broker.write(b"c;")
    await settle()
    assert await broker.read_some(0.0) == b"Mx/status;"
    assert not starting.done()  # the PUBACK of the status is awaited inside start()
    await broker.write(f"a{token};".encode())
    await starting


def test_status_is_sent_after_each_connect():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, status=STATUS)
        await start_with_status(session, broker, 1)
        assert session.connections == 1
        await start_with_status(session, broker, 1)  # a fresh state machine counts from 1
        assert session.connections == 2
        session.close()

    asyncio.run(main())


def test_status_comes_after_the_subscribe():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, status=STATUS)
        sub = session.subscribe("a")
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await settle()
        assert await broker.read_some(0.0) == b"C;Sa;"
        await broker.write(b"a1;")
        await settle()
        assert await broker.read_some(0.0) == b"Mx/status;"
        await broker.write(b"a2;")
        await starting
        await sub.aclose()
        session.close()

    asyncio.run(main())


def test_missing_status_ack_fails_the_start():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, status=STATUS)
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await settle()
        await clock.advance(5.0)
        await settle()
        with pytest.raises(TimeoutError):
            await starting
        assert session.connections == 0
        session.close()

    asyncio.run(main())


def test_wait_connected_returns_on_the_next_connection():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, status=STATUS)
        await start_with_status(session, broker, 1)
        assert await session.wait_connected(0) == 1
        waiting = asyncio.ensure_future(session.wait_connected(1))
        await settle()
        assert not waiting.done()
        await start_with_status(session, broker, 1)
        await settle()
        assert waiting.done() and waiting.result() == 2
        session.close()

    asyncio.run(main())


def test_wait_connected_after_close_raises():
    async def main():
        clock = FakeClock()
        session, _broker, _ = bench(clock)
        waiting = asyncio.ensure_future(session.wait_connected())
        await settle()
        session.close()
        await settle()
        with pytest.raises(CommunicationError) as raised:
            await waiting
        assert raised.value.code == "closed"

    asyncio.run(main())


def test_stop_sends_the_offline_status_before_disconnect():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, status=STATUS)
        await start_with_status(session, broker, 1)
        session.close()
        await session.stop(1.0)
        assert await broker.read_some(0.0) == b"Mx/status;D;"

    asyncio.run(main())


def test_sent_counts_publications_that_went_out_and_were_acknowledged():
    async def main():
        clock = FakeClock()
        session, broker, _, _, runner = await connected(clock)
        await session.publish(Message("t", b"v"))  # qos 0: counted after the write
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        waiting = session.sent
        await broker.write(b"a1;")
        await settle()
        await publishing
        lost = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        await clock.advance(5.0)  # no PUBACK: not counted
        with pytest.raises(CommunicationError):
            await lost
        sent = session.sent
        await shutdown(session, runner)
        return waiting, sent

    assert asyncio.run(main()) == (1, 2)


def test_a_timed_out_publication_releases_its_packet_id():
    from broker_fakes import ScriptedProtocol

    released = []

    class Releasing(ScriptedProtocol):
        def release(self, token):
            released.append(token)

    async def main():
        clock = FakeClock()
        session, broker, _errors = bench(clock, protocol_factory=Releasing)
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.read_some(0.0)
        await broker.write(b"c;")
        await starting
        runner = asyncio.ensure_future(session.run())
        await settle()
        publishing = asyncio.ensure_future(session.publish(Message("t", b"v", qos=1)))
        await settle()
        await clock.advance(5.0)
        with pytest.raises(CommunicationError):
            await publishing
        await shutdown(session, runner)

    asyncio.run(main())
    assert released == [1]


def test_wait_disconnected_returns_after_a_drop():
    async def main():
        clock = FakeClock()
        session, _broker, errors, _, runner = await connected(clock)
        waiting = asyncio.ensure_future(session.wait_disconnected(1))
        await settle()
        assert not waiting.done()
        for seconds in (59.0, 1.0, 4.0, 1.0):  # the PINGREQ goes unanswered
            await clock.advance(seconds)
        assert errors == ["response_timeout"]
        await settle()
        assert waiting.done() and waiting.exception() is None
        assert session.connected is False
        await shutdown(session, runner)

    asyncio.run(main())


def test_wait_disconnected_returns_at_once_for_an_older_connection():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, status=STATUS)
        await start_with_status(session, broker, 1)
        await start_with_status(session, broker, 1)
        assert session.connections == 2 and session.connected
        await asyncio.wait_for(session.wait_disconnected(1), 1)
        waiting = asyncio.ensure_future(session.wait_disconnected(2))
        await settle()
        assert not waiting.done()
        session.close()
        await asyncio.gather(waiting, return_exceptions=True)

    asyncio.run(main())


def test_wait_disconnected_raises_closed_when_the_session_ends():
    async def main():
        clock = FakeClock()
        session, _broker, _, _, runner = await connected(clock)
        waiting = asyncio.ensure_future(session.wait_disconnected(1))
        await settle()
        await shutdown(session, runner)
        await settle()
        with pytest.raises(CommunicationError) as raised:
            await waiting
        assert raised.value.code == "closed"

    asyncio.run(main())


class FailingMatch(ScriptedProtocol):
    def matches(self, topic_filter, topic):
        raise RuntimeError("plugin bug")


def test_a_failure_while_handing_out_held_messages_leaves_the_session_not_connected():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, protocol_factory=FailingMatch)
        sub = session.subscribe("a")
        starting = asyncio.ensure_future(session.start())
        await settle()
        await broker.write(b"c;")
        await settle()
        await broker.write(b"ma;a1;")  # a message during the handshake, then the SUBACK
        with pytest.raises(RuntimeError):
            await starting
        connected = session.connected
        session.close()
        await sub.aclose()
        return connected

    assert asyncio.run(main()) is False


class HeldUp(MemoryTransport):
    """The program is held up right after a write or a read that found nothing: time passes,
    but no task gets its turn."""

    after_write = after_read = 0.0

    def _stand_still(self, seconds):
        self._clock._move_to(self._clock.monotonic() + seconds)

    async def write(self, data):
        await super().write(data)
        seconds, self.after_write = self.after_write, 0.0
        self._stand_still(seconds)

    async def read_some(self, timeout):
        data = await super().read_some(timeout)
        if not data:
            seconds, self.after_read = self.after_read, 0.0
            self._stand_still(seconds)
        return data


def test_a_connack_that_waits_after_a_standstill_is_read():
    async def main():
        clock = FakeClock()
        session, broker, _ = bench(clock, transport_class=HeldUp)
        session._transport.after_write = 6.0  # response timeout: 5 s
        await broker.write(b"c;")
        await session.start()
        assert session.connected
        session.close()

    asyncio.run(main())


def test_a_missing_connack_after_a_standstill_still_fails():
    async def main():
        clock = FakeClock()
        session, _, _ = bench(clock, transport_class=HeldUp)
        session._transport.after_write = 6.0
        starting = asyncio.ensure_future(session.start())
        await clock.advance(5.1)
        with pytest.raises(TimeoutError):
            await starting
        session.close()

    asyncio.run(main())


async def ping_then_standstill():
    """A session whose ping is unanswered when the program is held up beyond the timeout."""
    clock = FakeClock()
    session, broker, errors, _, runner = await connected(clock, transport_class=HeldUp)
    await clock.advance(60.5)  # keepalive: 60 s
    assert await broker.read_some(0.0) == b"P;"
    session._transport.after_read = 6.0
    await clock.advance(1.0)
    return clock, session, broker, errors, runner


def test_a_pong_that_waits_after_a_standstill_keeps_the_connection():
    async def main():
        clock, session, broker, errors, runner = await ping_then_standstill()
        assert errors == []
        await broker.write(b"p;")
        await clock.advance(10.0)
        assert errors == []
        assert session.connected
        await shutdown(session, runner)

    asyncio.run(main())


def test_a_broker_that_stays_silent_after_a_standstill_still_fails():
    async def main():
        clock, session, _, errors, runner = await ping_then_standstill()
        await clock.advance(5.1)
        assert errors == ["response_timeout"]
        await shutdown(session, runner)

    asyncio.run(main())
