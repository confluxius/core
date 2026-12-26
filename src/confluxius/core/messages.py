"""Broker session: one persistent connection per broker, fan-out to subscribers with bounded
queues, keepalive, acknowledgement deadlines and resubscription after every reconnect (plan 4c
D6, D8 to D13, D15). The packet formats stay in the protocol plugin; this module only sees the
neutral events of `confluxius.plugin_api`."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from typing import Self

from confluxius.core.clock import Clock, extra_time, within
from confluxius.core.health import Availability, DeviceHealth
from confluxius.core.transport import Transport
from confluxius.plugin_api import (
    Acknowledged,
    BrokerEvent,
    BrokerProtocol,
    CommunicationError,
    Connected,
    Delivered,
    Message,
    Refused,
    Skipped,
    Subscription,
)

SUBSCRIBER_QUEUE = 256  # messages kept per subscriber; the oldest is dropped beyond that
READ_SLICE = 1.0  # longest single wait inside the read loop, in seconds
HELD_MESSAGES = 1024  # kept during a handshake, and not more bytes than this:
HELD_BYTES = 4 * 1024 * 1024
SEEN_TOPICS = 4096  # topics remembered per subscriber, to know a repeated retained message
SUBACK_REFUSED = 0x80


class BrokerRefused(Exception):
    """The broker answered CONNECT with a return code other than 0. Carries only the code."""

    def __init__(self, reason: int) -> None:
        super().__init__(reason)
        self.reason = reason

    def __str__(self) -> str:
        return f"refused {self.reason}"


class _Subscriber:
    """The state of one subscriber: a bounded queue the read loop fills without ever waiting."""

    def __init__(self, owner: BrokerSession, topic_filter: str) -> None:
        self.owner = owner
        self.topic_filter = topic_filter
        self.queue: deque[Message] = deque()
        self.arrived = asyncio.Event()
        self.released = False
        self.failure: str | None = None  # communication code a refused filter ends the stream with
        self.asked = False  # the broker got a SUBSCRIBE since this subscriber came
        self._seen: set[str] = set()  # topics it got a message of on this connection
        self._repeats: dict[str, int] = {}  # topic -> retained messages that come once more

    def new_connection(self) -> None:
        self.asked = False
        self._seen.clear()
        self._repeats.clear()

    def expect_repeats(self, filters: list[str], matches: Callable[[str, str], bool]) -> None:
        """A SUBSCRIBE for `filters` goes out: the broker answers it with the retained messages,
        also of topics this subscriber has something of already, maybe something newer."""
        for topic in self._seen:
            count = sum(matches(topic_filter, topic) for topic_filter in filters)
            if count:
                self._repeats[topic] = count

    def push(self, message: Message) -> None:
        if message.retain and self._repeats.get(message.topic):
            self._repeats[message.topic] -= 1
            return
        if len(self._seen) < SEEN_TOPICS:
            self._seen.add(message.topic)
        if len(self.queue) >= SUBSCRIBER_QUEUE:
            self.queue.popleft()
            self.owner.dropped += 1
        self.queue.append(message)
        self.arrived.set()

    async def next(self) -> Message:
        while True:
            if self.released:
                raise StopAsyncIteration
            if self.queue:
                return self.queue.popleft()
            if self.failure is not None:
                raise CommunicationError(self.failure)
            if self.owner.closed:
                raise CommunicationError("closed")
            self.arrived.clear()
            await self.arrived.wait()


class _Subscription:
    """The handle a caller gets. The session holds the `_Subscriber`, not the handle, so that a
    dropped handle is noticed by `__del__` (backstop only; `async with` releases cleanly)."""

    def __init__(self, subscriber: _Subscriber) -> None:
        self._subscriber = subscriber

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> Message:
        return await self._subscriber.next()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Release the subscription; messages still buffered are discarded and an iteration in
        progress ends. The UNSUBSCRIBE goes out in the background, no wire work happens here."""
        subscriber = self._subscriber
        if not subscriber.released:
            subscriber.owner._release(subscriber)

    def __del__(self) -> None:
        try:
            if not self._subscriber.released:
                self._subscriber.owner._release(self._subscriber)
        except Exception:  # noqa: BLE001, S110 - e.g. the event loop is already closed
            pass


class BrokerSession:
    def __init__(
        self,
        clock: Clock,
        transport: Transport,
        protocol_factory: Callable[[], BrokerProtocol],
        health: DeviceHealth,
        response_timeout: float,
        keepalive: int,
        *,
        on_io_error: Callable[[str], None],
        status: tuple[str, str, str] | None = None,
    ) -> None:
        self._clock = clock
        self._transport = transport
        self._factory = protocol_factory
        self._health = health
        self._response_timeout = response_timeout
        self._keepalive = keepalive
        self._on_io_error = on_io_error
        self._checker: BrokerProtocol | None = None  # stateless questions: filters, matching
        self._proto: BrokerProtocol | None = None  # the state machine of the current connection
        self._subs: dict[str, set[_Subscriber]] = {}
        self._subscribed: set[str] = set()  # filters sent on the current connection
        self._refused: set[str] = set()
        self._pending: dict[int, asyncio.Future[tuple[int, ...]]] = {}
        self._write_lock = asyncio.Lock()
        self._writes: set[asyncio.Future[None]] = set()  # writes in flight; close() ends them
        self._generation = 0  # counts the connections; a write belongs to one of them
        self._kick = asyncio.Event()  # the filters changed
        self._down = asyncio.Event()  # the connection failed
        self._failure: str | None = None
        self._connected = False  # the handshake is complete: publications are accepted
        self._link = False  # CONNACK received on this connection: DISCONNECT makes sense
        self._last_sent = 0.0
        self._last_received = 0.0
        self._ping_at: float | None = None  # when the unanswered PINGREQ went out
        self._closed = False
        self._status = status  # (topic, online, offline): retained after each connect and stop
        self._wake = asyncio.Event()  # replaced on every connection and on close
        self.messages = 0
        self.sent = 0  # publications written (QoS 0) or acknowledged (QoS 1)
        self.dropped = 0
        self.connections = 0  # completed handshakes, the status included
        # messages that came during the handshake: handed out once it is complete, so that
        # a receiver that checks `connected` does not take them for those of a lost line
        self._held: deque[Message] = deque()
        self._held_bytes = 0

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def connected(self) -> bool:
        """The broker took the login and the connection did not fail since."""
        return self._connected and not self._closed

    @property
    def status_topic(self) -> str:
        return self._status[0] if self._status is not None else ""

    @property
    def status_online(self) -> str:
        return self._status[1] if self._status is not None else ""

    @property
    def status_offline(self) -> str:
        return self._status[2] if self._status is not None else ""

    async def wait_connected(self, after: int = 0) -> int:
        """Return the number of connections once connected with more than `after` of them;
        `closed` once the session has ended."""
        while True:
            if self._closed:
                raise CommunicationError("closed")
            if self._connected and self.connections > after:
                return self.connections
            await self._wake.wait()

    async def wait_disconnected(self, connection: int) -> None:
        """Return once the connection with this number is gone; `closed` once the session has
        ended."""
        while True:
            if self._closed:
                raise CommunicationError("closed")
            if not self._connected or self.connections != connection:
                return
            await self._wake.wait()

    def _notify(self) -> None:
        wake, self._wake = self._wake, asyncio.Event()
        wake.set()

    # --- subscribers -------------------------------------------------------------------------

    def subscribe(self, topic_filter: str) -> Subscription:
        """Register a subscriber; the SUBSCRIBE goes out in the background (D10)."""
        try:
            valid = self._check_protocol().valid_filter(topic_filter)
        except Exception as error:  # noqa: BLE001 - plugin code: the resource fails
            self._fail(type(error).__name__)
            raise CommunicationError("resource_unavailable") from None
        if not valid:
            raise ValueError("invalid topic filter")
        subscriber = _Subscriber(self, topic_filter)
        if topic_filter in self._refused:
            subscriber.failure = "subscription_refused"
            subscriber.asked = True  # the answer is known until the next connection
        self._subs.setdefault(topic_filter, set()).add(subscriber)
        self._kick.set()
        return _Subscription(subscriber)

    def _release(self, subscriber: _Subscriber) -> None:
        subscriber.released = True
        subscriber.queue.clear()
        subscriber.arrived.set()  # a pending __anext__ ends
        subscribers = self._subs.get(subscriber.topic_filter)
        if subscribers is not None:
            subscribers.discard(subscriber)
            if not subscribers:
                del self._subs[subscriber.topic_filter]
        self._kick.set()

    async def _sync_filters(self) -> None:
        """Bring the filters of the broker in line with the subscribers: one SUBSCRIBE for the
        new filters, one UNSUBSCRIBE for those nobody wants any more, each answered within
        `response_timeout`. A filter with a new subscriber is subscribed again: only that makes
        the broker send its retained messages once more. Only the control loop calls this. If it
        ends early (cancelled, failed) the bookkeeping is rolled back, so the next connection or
        loop starts from the truth."""
        proto = self._proto
        if not self._connected or self._closed or proto is None:
            return
        new = [
            f
            for f, subscribers in self._subs.items()
            if f not in self._subscribed or not all(s.asked for s in subscribers)
        ]
        gone = [f for f in self._subscribed if f not in self._subs]
        done = False
        try:
            if new:
                token, packet = proto.subscribe(new)
                self._subscribed.update(new)
                self._note_subscribe(new, proto)
                granted = await self._exchange(token, packet)
                self._apply_grants(new, granted)
                new = []
            if gone:
                wire = [f for f in gone if f not in self._refused]
                self._subscribed.difference_update(gone)
                self._refused.difference_update(gone)
                if wire:
                    token, packet = proto.unsubscribe(wire)
                    await self._exchange(token, packet)
                gone = []
            done = True
        except TimeoutError:
            self._fail("response_timeout")
        except CommunicationError as error:
            if not (self._failure or self._closed):  # not the end of the connection: plugin code
                self._fail(error.code)
        except OSError as error:
            self._fail(type(error).__name__)
        except Exception as error:  # noqa: BLE001 - plugin code: the resource fails
            self._fail(type(error).__name__)
        finally:
            if not done:  # whatever is left was not (fully) done
                self._subscribed.difference_update(new)
                self._subscribed.update(gone)

    def _note_subscribe(self, filters: list[str], proto: BrokerProtocol) -> None:
        for topic_filter, subscribers in self._subs.items():
            for subscriber in subscribers:
                subscriber.expect_repeats(filters, proto.matches)
                subscriber.asked = subscriber.asked or topic_filter in filters

    async def _exchange(self, token: int, packet: bytes) -> tuple[int, ...]:
        """Send a packet and wait for its acknowledgement; TimeoutError if it does not come."""
        future = self._expect(token)
        try:
            await self._send(packet)
            return await within(self._clock, future, self._response_timeout)
        finally:
            if self._pending.get(token) is future:
                del self._pending[token]

    def _apply_grants(self, filters: list[str], granted: tuple[int, ...]) -> None:
        for topic_filter, code in zip(filters, granted, strict=False):
            subscribers = self._subs.get(topic_filter, ())
            if code == SUBACK_REFUSED:
                self._refused.add(topic_filter)
                for subscriber in subscribers:
                    subscriber.failure = "subscription_refused"
                    subscriber.arrived.set()
            else:
                self._refused.discard(topic_filter)
                for subscriber in subscribers:
                    subscriber.failure = None

    # --- connecting --------------------------------------------------------------------------

    async def start(self) -> None:
        """CONNECT, wait for CONNACK, then one SUBSCRIBE for all filters and wait for SUBACK.
        Raises BrokerRefused, TimeoutError or OSError (or what plugin code raises)."""
        self._reset()
        self._proto = self._factory()  # a fresh state machine: packet ids and buffers are empty
        proto = self._proto
        try:
            deadline = self._clock.monotonic() + self._response_timeout
            await self._send(proto.connect())
            await self._pump(lambda: self._link, deadline)
            filters = list(self._subs)
            if filters:
                token, packet = proto.subscribe(filters)
                future = self._expect(token)
                self._subscribed = set(filters)
                self._note_subscribe(filters, proto)
                deadline = self._clock.monotonic() + self._response_timeout
                try:
                    await self._send(packet)
                    await self._pump(future.done, deadline)
                finally:
                    self._pending.pop(token, None)
                self._apply_grants(filters, future.result())
            if self._status is not None:
                await self._send_status(proto, self._status[1])
            self._connected = not self._closed
            if self._connected:
                self.connections += 1
                self._notify()
                # plugin code (`matches`): a failure here fails the start like any other
                self._hand_out_held()
        except BaseException:
            self._connected = False
            self._link = False
            self._end_pending()
            self._health.set_availability("", Availability.OFFLINE)
            self._notify()
            raise
        self._kick.set()  # filters that arrived during the handshake go out first

    async def _send_status(self, proto: BrokerProtocol, text: str) -> None:
        """The status PUBLISH inside the handshake: `publish()` refuses before `_connected`,
        and its PUBACK can only be read here, the read loop of `run()` has not started."""
        assert self._status is not None
        token, packet = proto.publish(Message(self._status[0], text.encode(), 1, True))
        if token is None:
            await self._send(packet)
            return
        future = self._expect(token)
        deadline = self._clock.monotonic() + self._response_timeout
        try:
            await self._send(packet)
            await self._pump(future.done, deadline)
        finally:
            self._pending.pop(token, None)
        future.result()

    def _reset(self) -> None:
        self._generation += 1
        self._connected = False
        self._link = False
        self._failure = None
        self._held.clear()
        self._held_bytes = 0
        self._down.clear()
        self._end_pending()
        self._notify()
        self._subscribed = set()
        self._refused = set()
        for subscribers in self._subs.values():
            for subscriber in subscribers:
                subscriber.new_connection()
        now = self._clock.monotonic()
        self._last_sent = self._last_received = now
        self._ping_at = None

    async def _pump(self, done: Callable[[], bool], deadline: float) -> None:
        """Read and handle events until `done()`, at most until `deadline`."""
        while not done():
            remaining = deadline - self._clock.monotonic()
            if remaining <= 0:
                remaining = extra_time(self._clock, deadline, self._response_timeout)
                if remaining <= 0:
                    raise TimeoutError
                deadline = self._clock.monotonic() + remaining
            data = await self._transport.read_some(min(READ_SLICE, remaining))
            if data:
                self._last_received = self._clock.monotonic()
                await self._consume(data)

    # --- running -----------------------------------------------------------------------------

    async def run(self) -> None:
        """Read, keep alive and keep the filters in line until an error (reported through
        `on_io_error`, then return) or cancellation."""
        reader = asyncio.ensure_future(self._read_loop())
        control = asyncio.ensure_future(self._control_loop())
        down = asyncio.ensure_future(self._down.wait())
        tasks = (reader, control, down)
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        failure = self._failure
        if failure is not None and not self._closed:
            self._on_io_error(failure)

    async def _read_loop(self) -> None:
        try:
            while not self._closed and self._failure is None:
                now = self._clock.monotonic()
                wait = await self._keepalive_step(now)
                if wait is None:
                    return  # failed
                data = await self._transport.read_some(wait)
                if data:
                    self._last_received = self._clock.monotonic()
                    self._ping_at = None  # any byte shows that the broker is there
                    await self._consume(data)
        except CommunicationError as error:
            self._fail(error.code)
        # OSError, TimeoutError and plugin code alike
        except Exception as error:  # noqa: BLE001
            self._fail(type(error).__name__)

    async def _keepalive_step(self, now: float) -> float | None:
        """Send a PINGREQ when one is due and return how long the read may wait; None once the
        broker has not answered a ping in time."""
        if self._ping_at is not None:
            deadline = self._ping_at + self._response_timeout
            if now >= deadline:
                extra = extra_time(self._clock, deadline, self._response_timeout)
                if extra <= 0:
                    self._fail("response_timeout")
                    return None
                self._ping_at += extra + now - deadline  # an answer may wait to be read
                return min(READ_SLICE, extra)
            return min(READ_SLICE, deadline - now)
        due = min(self._last_sent, self._last_received) + self._keepalive
        if now >= due:
            assert self._proto is not None
            await self._send(self._proto.ping())
            self._ping_at = self._clock.monotonic()
            return min(READ_SLICE, self._response_timeout)
        return min(READ_SLICE, due - now)

    async def _control_loop(self) -> None:
        try:
            while not self._closed and self._failure is None:
                self._kick.clear()
                await self._sync_filters()
                await self._kick.wait()
        except Exception as error:  # noqa: BLE001 - only the type is reported
            self._fail(type(error).__name__)

    async def _consume(self, data: bytes) -> None:
        """Handle what arrived. Never waits for a subscriber: it only fills their queues."""
        proto = self._proto
        if proto is None:
            return
        for event in proto.receive(data):
            await self._handle(event)

    async def _handle(self, event: BrokerEvent) -> None:
        if isinstance(event, Delivered):
            self.messages += 1
            if self._connected:
                self._dispatch(event.message)
            else:
                self._hold(event.message)
            if event.reply:
                await self._send(event.reply)
        elif isinstance(event, Acknowledged):
            future = self._pending.pop(event.token, None)
            if future is not None and not future.done():
                future.set_result(event.granted)
        elif isinstance(event, Connected):
            self._link = True
            self._health.set_availability("", Availability.ONLINE)
        elif isinstance(event, Refused):
            raise BrokerRefused(event.reason)
        elif isinstance(event, Skipped):
            self.dropped += 1
            if event.reply:
                await self._send(event.reply)
        # a Pong needs no answer: it only shows that the line is alive

    def _hold(self, message: Message) -> None:
        self._held.append(message)
        self._held_bytes += len(message.payload)
        while len(self._held) > HELD_MESSAGES or self._held_bytes > HELD_BYTES:
            self._held_bytes -= len(self._held.popleft().payload)
            self.dropped += 1

    def _hand_out_held(self) -> None:
        while self._held:
            self._dispatch(self._held.popleft())
        self._held_bytes = 0

    def _dispatch(self, message: Message) -> None:
        checker = self._check_protocol()
        for topic_filter, subscribers in self._subs.items():
            if checker.matches(topic_filter, message.topic):
                for subscriber in subscribers:
                    subscriber.push(message)

    # --- publishing --------------------------------------------------------------------------

    async def publish(self, message: Message) -> None:
        """Send a publication; QoS 1 returns after the PUBACK (D9). A PUBACK that never comes is
        `response_timeout` and leaves the connection alone; one lost with the connection is
        `connection_closed` and is not sent again (D6)."""
        try:
            valid = self._check_protocol().valid_topic(message.topic)
        except Exception as error:  # noqa: BLE001 - plugin code: the resource fails
            self._fail(type(error).__name__)
            raise CommunicationError("resource_unavailable") from None
        if not valid:
            raise ValueError("invalid topic")
        if message.qos not in (0, 1):
            raise ValueError("unsupported qos")
        proto = self._proto
        if not self._connected or proto is None:
            raise CommunicationError("resource_unavailable")
        try:
            token, packet = proto.publish(message)
        except ValueError:
            raise  # a message the protocol cannot send (for example too large)
        except Exception as error:  # noqa: BLE001 - plugin code: the resource fails
            self._fail(type(error).__name__)
            raise CommunicationError("connection_closed") from None
        future = self._expect(token) if token is not None else None
        try:
            try:
                await self._send(packet)
            except OSError as error:
                self._fail(type(error).__name__)
                raise CommunicationError("connection_closed") from None
            if future is None:
                self.sent += 1
                return
            try:
                await within(self._clock, future, self._response_timeout)
            except TimeoutError:
                self._release_id(proto, token)
                raise CommunicationError("response_timeout") from None
            self.sent += 1
        finally:
            if token is not None and self._pending.get(token) is future:
                del self._pending[token]

    def _release_id(self, proto: BrokerProtocol, token: int) -> None:
        """Give the identifier of an unanswered publication back, if the protocol can."""
        release = getattr(proto, "release", None)
        if release is None:
            return
        try:
            release(token)
        except Exception as error:  # noqa: BLE001 - plugin code: the resource fails
            self._fail(type(error).__name__)

    # --- writing -----------------------------------------------------------------------------

    async def _send(self, data: bytes, *, final: bool = False) -> None:
        """Write under the lock, so that packets are never written into each other (D13). The
        lock and the write run in a task of their own that the caller only waits for: a caller
        that is cancelled neither fails the connection nor releases the lock before the write
        has ended. A write that fails or times out leaves half a packet: the connection fails."""
        task = asyncio.ensure_future(self._locked_write(data, final))
        task.add_done_callback(_retrieve)
        if not final:
            self._writes.add(task)
            task.add_done_callback(self._writes.discard)
        await asyncio.shield(task)

    async def _locked_write(self, data: bytes, final: bool) -> None:
        generation = self._generation
        async with self._write_lock:
            if (self._closed and not final) or self._failure is not None:
                raise CommunicationError("connection_closed")  # nothing is written any more
            if generation != self._generation:
                raise CommunicationError("connection_closed")
            try:
                await within(self._clock, self._transport.write(data), self._response_timeout)
            except Exception as error:
                self._fail(type(error).__name__)
                raise
            self._last_sent = self._clock.monotonic()

    def _expect(self, token: int) -> asyncio.Future[tuple[int, ...]]:
        future: asyncio.Future[tuple[int, ...]] = asyncio.get_running_loop().create_future()
        self._pending[token] = future
        return future

    def _end_pending(self) -> None:
        pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(CommunicationError("connection_closed"))
                future.exception()  # retrieved: a waiter that has left is not an error

    def _check_protocol(self) -> BrokerProtocol:
        if self._checker is None:
            self._checker = self._factory()
        return self._checker

    def _fail(self, code: str) -> None:
        """Record the failure of the connection once; `run` reports it."""
        if self._closed or self._failure is not None:
            return
        self._failure = code
        self._connected = False
        self._link = False
        self._end_pending()
        self._health.set_availability("", Availability.OFFLINE)
        self._down.set()
        self._notify()

    # --- ending ------------------------------------------------------------------------------

    def close(self) -> None:
        """End for good: waiting subscribers get `closed`, waiting publications
        `connection_closed`."""
        self._closed = True
        self._connected = False
        self._end_pending()
        for write in self._writes:
            write.cancel()  # nothing is written to a closed session any more
        for subscribers in self._subs.values():
            for subscriber in subscribers:
                subscriber.arrived.set()
        self._kick.set()
        self._down.set()
        self._notify()

    async def stop(self, timeout: float) -> None:
        """The offline status (with a status topic), then DISCONNECT, best effort within
        `timeout`; never raises. A DISCONNECT makes the broker discard the will, so the offline
        status is sent here; the broker handles it before the DISCONNECT behind it."""
        proto = self._proto
        if not self._link or proto is None or timeout <= 0:
            return
        self._link = False
        packet = proto.disconnect()
        try:
            if self._status is not None:
                topic, _online, offline = self._status
                _token, status = proto.publish(Message(topic, offline.encode(), 1, True))
                packet = status + packet
            await within(self._clock, self._send(packet, final=True), timeout)
        except Exception:  # noqa: BLE001, S110 - best effort
            pass


def _retrieve(task: asyncio.Future[None]) -> None:
    """Mark the outcome of a write as seen, also when its caller has left."""
    if not task.cancelled():
        task.exception()
