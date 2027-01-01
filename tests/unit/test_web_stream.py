import asyncio
import json
from decimal import Decimal

import pytest
from web_fakes import T0, FakeProvider, request

from confluxius.core.events import (
    ActiveSourceChanged,
    GroupFailed,
    PlatformStopping,
    PluginStateChanged,
    StateChanged,
)
from confluxius.core.state import State
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api.vocabulary import Quality
from confluxius.web.api import create_app
from confluxius.web.stream import MAX_BATCH, SlotStreamingResponse, StreamLimiter, event_stream

TIMEOUT = 5


def state(uid, value):
    return State(
        entity_uid=uid,
        value=Decimal(value),
        measured_at=T0,
        received_at=T0,
        quality=Quality.VALID,
    )


def parse(chunk: bytes):
    lines = chunk.decode().strip().split("\n")
    assert lines[0].startswith("event: ") and lines[1].startswith("data: "), chunk
    return lines[0][len("event: ") :], json.loads(lines[1][len("data: ") :])


async def nxt(stream):
    return await asyncio.wait_for(anext(stream), TIMEOUT)


def test_snapshot_first_then_state_events():
    provider = FakeProvider(state_records=[state("a", "1")])

    async def scenario():
        stream = event_stream(provider, keepalive=5)
        assert await nxt(stream) == b"retry: 5000\n\n"
        event, data = parse(await nxt(stream))
        assert event == "snapshot" and data["items"][0]["value"] == "1"
        provider.bus.publish(StateChanged(state=state("a", "2")))
        event, data = parse(await nxt(stream))
        assert (event, data["value"]) == ("state", "2")
        await stream.aclose()

    asyncio.run(scenario())


def test_other_events_are_mapped():
    provider = FakeProvider()

    async def scenario():
        stream = event_stream(provider, keepalive=5)
        await nxt(stream)
        await nxt(stream)
        provider.bus.publish(ActiveSourceChanged(role="grid", entity_uid="x:1"))
        assert parse(await nxt(stream)) == ("source", {"role": "grid", "entity_uid": "x:1"})
        provider.bus.publish(PluginStateChanged(instance="i", plugin="p", state="failed", code="c"))
        assert parse(await nxt(stream)) == (
            "plugin",
            {"instance": "i", "plugin": "p", "state": "failed", "code": "c"},
        )
        await stream.aclose()

    asyncio.run(scenario())


def test_keepalive_when_idle():
    async def scenario():
        stream = event_stream(FakeProvider(), keepalive=0.05)
        await nxt(stream)
        await nxt(stream)
        assert await nxt(stream) == b": keepalive\n\n"
        await stream.aclose()

    asyncio.run(scenario())


def values_of(chunk: bytes):
    """The values of the state events in one chunk, in order."""
    blocks = [parse(block) for block in chunk.split(b"\n\n") if block]
    assert {event for event, _ in blocks} == {"state"}
    return [data["value"] for _, data in blocks]


def test_waiting_events_are_sent_together_in_their_order():
    provider = FakeProvider()

    async def scenario():
        stream = event_stream(provider, keepalive=5)
        await nxt(stream)
        await nxt(stream)
        for n in range(3):
            provider.bus.publish(StateChanged(state=state("a", str(n))))
        assert values_of(await nxt(stream)) == ["0", "1", "2"]
        await stream.aclose()

    asyncio.run(scenario())


def test_one_sending_is_bounded_and_nothing_is_left_out():
    provider = FakeProvider()
    wanted = [str(n) for n in range(MAX_BATCH + 5)]

    async def scenario():
        stream = event_stream(provider, keepalive=5)
        await nxt(stream)
        await nxt(stream)
        for value in wanted:
            provider.bus.publish(StateChanged(state=state("a", value)))
        first, second = values_of(await nxt(stream)), values_of(await nxt(stream))
        assert len(first) == MAX_BATCH
        assert first + second == wanted
        await stream.aclose()

    asyncio.run(scenario())


def test_events_before_the_stop_are_sent_and_the_stream_ends():
    provider = FakeProvider()

    async def scenario():
        stream = event_stream(provider, keepalive=5)
        await nxt(stream)
        await nxt(stream)
        provider.bus.publish(StateChanged(state=state("a", "1")))
        provider.bus.publish(PlatformStopping())
        provider.bus.publish(StateChanged(state=state("a", "2")))
        rest = b"".join([chunk async for chunk in stream])
        assert [parse(block)[0] for block in rest.split(b"\n\n") if block] == [
            "state",
            "stopping",
        ]

    asyncio.run(scenario())


def test_slow_client_gets_a_new_snapshot_after_drops():
    provider = FakeProvider(state_records=[state("a", "1")])

    async def scenario():
        stream = event_stream(provider, queue_size=3)
        await nxt(stream)
        await nxt(stream)
        for n in range(3):
            provider.bus.publish(StateChanged(state=state("a", str(n))))
        provider.bus.publish(PluginStateChanged(instance="i", plugin="p", state="failed", code="c"))
        provider.bus.publish(StateChanged(state=state("a", "3")))  # queue now: 2, plugin, 3
        event, _ = parse(await nxt(stream))
        assert event == "snapshot"
        provider.bus.publish(StateChanged(state=state("a", "10")))
        # the queued state events are covered by the snapshot and not sent again; the plugin
        # event that sat in the queue is still delivered, before the live event
        assert parse(await nxt(stream)) == (
            "plugin",
            {"instance": "i", "plugin": "p", "state": "failed", "code": "c"},
        )
        event, data = parse(await nxt(stream))
        assert (event, data["value"]) == ("state", "10")
        await stream.aclose()

    asyncio.run(scenario())


def test_stopping_after_drops_still_ends_the_stream():
    provider = FakeProvider(state_records=[state("a", "1")])

    async def scenario():
        stream = event_stream(provider, queue_size=1)
        await nxt(stream)
        await nxt(stream)
        provider.bus.publish(StateChanged(state=state("a", "0")))
        provider.bus.publish(PlatformStopping())  # the only queued event, and it revealed a drop
        assert parse(await nxt(stream))[0] == "stopping"
        with pytest.raises(StopAsyncIteration):
            await nxt(stream)
        assert not provider.bus._subscriptions

    asyncio.run(scenario())


def test_stopping_ends_the_stream():
    async def scenario():
        provider = FakeProvider()
        stream = event_stream(provider, keepalive=5)
        await nxt(stream)
        await nxt(stream)
        provider.bus.publish(PlatformStopping())
        assert parse(await nxt(stream))[0] == "stopping"
        with pytest.raises(StopAsyncIteration):
            await nxt(stream)
        assert not provider.bus._subscriptions

    asyncio.run(scenario())


def test_closed_subscription_ends_the_stream():
    async def scenario():
        provider = FakeProvider()
        stream = event_stream(provider, keepalive=5)
        await nxt(stream)
        await nxt(stream)
        provider.bus._subscriptions[0].close()
        with pytest.raises(StopAsyncIteration):
            await nxt(stream)

    asyncio.run(scenario())


def test_closing_the_stream_removes_the_subscription():
    async def scenario():
        provider = FakeProvider()
        before = len(provider.bus._subscriptions)
        stream = event_stream(provider)
        await nxt(stream)
        await stream.aclose()
        assert len(provider.bus._subscriptions) == before

    asyncio.run(scenario())


def test_group_failed_carries_no_exception_text():
    async def scenario():
        provider = FakeProvider()
        stream = event_stream(provider, keepalive=5)
        await nxt(stream)
        await nxt(stream)
        provider.bus.publish(GroupFailed(group="plugin:x", error="ValueError"))
        assert parse(await nxt(stream)) == (
            "group_failed",
            {"group": "plugin:x", "error": "ValueError"},
        )
        await stream.aclose()

    asyncio.run(scenario())


def test_stream_limit():
    limiter = StreamLimiter(1)
    assert limiter.try_acquire() and not limiter.try_acquire()
    limiter.release()
    assert limiter.try_acquire()
    assert limiter.active == 1


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def test_too_many_streams_is_503(translator):
    app = create_app(FakeProvider(), translator, streams=StreamLimiter(0))
    response = asyncio.run(asyncio.wait_for(request(app, "/api/v1/events"), TIMEOUT))
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "too_many_streams" and error["params"] == {"limit": 0}


def test_endpoint_streams_and_releases_the_slot(translator):
    limiter = StreamLimiter(1)
    provider = FakeProvider(state_records=[state("a", "1")])
    app = create_app(provider, translator, streams=limiter)

    async def scenario():
        sent = []
        disconnected = asyncio.Event()

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/events",
            "query_string": b"",
            "headers": [(b"host", b"127.0.0.1:8470")],
        }
        task = asyncio.create_task(app(scope, receive, send))
        for _ in range(100):
            if any(m["type"] == "http.response.body" and b"snapshot" in m["body"] for m in sent):
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("no snapshot arrived")
        start = sent[0]
        headers = dict(start["headers"])
        assert headers[b"content-type"].startswith(b"text/event-stream")
        assert headers[b"cache-control"] == b"no-store"
        assert headers[b"x-accel-buffering"] == b"no"
        assert limiter.active == 1
        disconnected.set()
        await asyncio.wait_for(task, TIMEOUT)
        assert limiter.active == 0
        assert not provider.bus._subscriptions

    asyncio.run(scenario())


def test_slot_and_subscription_are_freed_when_the_client_leaves_early(translator):
    limiter = StreamLimiter(1)
    provider = FakeProvider()
    app = create_app(provider, translator, streams=limiter)

    async def scenario():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                raise OSError("client gone")

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/events",
            "query_string": b"",
            "headers": [(b"host", b"127.0.0.1:8470")],
        }
        await asyncio.wait_for(app(scope, receive, send), TIMEOUT)
        assert limiter.active == 0
        assert not provider.bus._subscriptions

    asyncio.run(scenario())


def test_never_started_stream_frees_slot_and_leaves_no_subscription():
    limiter = StreamLimiter(1)
    assert limiter.try_acquire()
    provider = FakeProvider()
    response = SlotStreamingResponse(event_stream(provider), limiter)

    async def scenario():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                raise OSError("client gone")

        scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
        with pytest.raises(OSError):
            await asyncio.wait_for(response(scope, receive, send), TIMEOUT)
        assert limiter.active == 0
        assert not provider.bus._subscriptions

    asyncio.run(scenario())


def test_head_on_events_answers_without_a_stream_or_a_slot(translator):
    limiter = StreamLimiter(1)
    provider = FakeProvider()
    app = create_app(provider, translator, streams=limiter)

    async def scenario():
        before = len(provider.bus._subscriptions)
        response = await request(app, "/api/v1/events", method="HEAD")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        assert response.content == b""
        assert limiter.active == 0
        assert len(provider.bus._subscriptions) == before

    asyncio.run(asyncio.wait_for(scenario(), TIMEOUT))


def test_slot_is_released_when_response_construction_fails(translator, monkeypatch):
    limiter = StreamLimiter(1)
    app = create_app(FakeProvider(), translator, streams=limiter)

    def broken(self, *args, **kwargs):
        raise RuntimeError("no response")

    monkeypatch.setattr(SlotStreamingResponse, "__init__", broken)
    response = asyncio.run(asyncio.wait_for(request(app, "/api/v1/events"), TIMEOUT))
    assert response.status_code == 500
    assert limiter.active == 0
