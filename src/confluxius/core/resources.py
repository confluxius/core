"""Resource manager: one or more transports (connections) per communication resource,
uniqueness of endpoints, failure of a resource as a whole, reopen with growing delay, and
bounded shutdown (D10, D11, D14; plan 4b D6)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Coroutine, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast

from confluxius.core.bluetooth import BluetoothSession
from confluxius.core.bus import EventBus
from confluxius.core.clock import CANCEL_GRACE, Clock, abandon, wait_tasks, within
from confluxius.core.datagrams import DatagramHub, Datagrams
from confluxius.core.events import ResourceStateChanged
from confluxius.core.health import Availability, BackoffPolicy, DeviceHealth
from confluxius.core.messages import BrokerRefused, BrokerSession
from confluxius.core.radio import RadioUnavailable
from confluxius.core.request_queue import RequestQueue
from confluxius.core.session import Exchange, Session, SessionLimits
from confluxius.core.streams import StreamReceiver
from confluxius.core.transport import DatagramTransport, Transport
from confluxius.plugin_api import BrokerProtocol, CommunicationError, Credentials, Priority, Stream

log = logging.getLogger(__name__)

OPEN_TIMEOUT = 10.0  # seconds one call of Transport.open() may take
REOPEN_CLOSE_TIMEOUT = 1.0  # seconds the old transport gets before a reopen
MAX_CLOSE_TIMEOUT = 3.0  # upper bound per transport when the manager closes: a worker that
# has not ended shortly after cancel_read() will not end at all
CLOSE_MARGIN = 0.2  # what the outer bound of a close may exceed the transport's own timeout by
AFTER_OPEN_CLOSE_TIMEOUT = 0.5
BROKER_STOP_TIMEOUT = 1.0  # seconds a DISCONNECT may take when the manager closes


class ResourceKind(StrEnum):
    SERIAL = "serial"
    SERIAL_STREAM = "serial_stream"
    TCP = "tcp"
    HTTP = "http"
    MQTT = "mqtt"
    MULTICAST = "multicast"
    BLUETOOTH = "bluetooth"


class ResourceStatus(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    FAILED = "failed"


@dataclass(frozen=True, slots=True, kw_only=True)
class ResourceSpec:
    id: str
    kind: ResourceKind
    adapter: str
    limits: SessionLimits
    queue_timeout: float = 30.0
    # frozen, safe to share
    backoff: BackoffPolicy = BackoffPolicy()  # noqa: RUF009
    reopen_initial: float = 5.0
    reopen_max: float = 300.0
    absence: float = 30.0
    peer: str = ""  # `host` or `host:port` of a network resource, for the plugins
    credentials: Credentials | None = None
    client_id: str = ""  # empty: the broker session draws one at start
    keepalive: int = 60  # MQTT keepalive in seconds
    status: tuple[str, str, str] | None = None  # MQTT status topic, online and offline text


class ResourceError(Exception):
    """Misuse of the manager; carries a code and parameters, never OS text."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code, params)
        self.code = code
        self.params = params

    def __str__(self) -> str:
        return f"{self.code} {self.params}"


@dataclass(frozen=True, slots=True)
class ResourceInfo:
    id: str
    kind: str
    status: str
    waiting: int
    dropped_overdue: int
    transactions: int
    dropped: int  # chunks a slow receiver lost (Task 7); 0 for transactional resources
    connections: int = 1
    messages: int = 0  # publications an `mqtt` resource received; chunks of a data stream
    sent: int = 0  # publications an `mqtt` resource sent


class _Resource:
    def __init__(
        self,
        spec: ResourceSpec,
        transports: list[Transport | DatagramTransport],
        queue: RequestQueue | None,
        health: DeviceHealth,
    ) -> None:
        self.spec = spec
        self.transports = transports
        self.queue = queue
        self.health = health
        self.session: Session | None = None
        self.receiver: StreamReceiver | None = None
        self.hub: DatagramHub | None = None
        self.broker: BrokerSession | None = None
        self.status = ResourceStatus.CLOSED


class LentSession:
    """The session of a running platform's resource as a setup test borrows it: the same queue,
    pauses and connection, but no outcome counts toward the health of any device."""

    def __init__(self, session: Session) -> None:
        self._session = session

    @contextlib.asynccontextmanager
    async def transaction(
        self, address: str, priority: Priority, **options: Any
    ) -> AsyncIterator[Exchange]:
        async with self._session.transaction(
            address, priority, **options, record_health=False
        ) as exchange:
            yield exchange


@dataclass(slots=True)
class _Lent:
    spec: ResourceSpec
    session: LentSession
    health: DeviceHealth


class ResourceManager:
    def __init__(self, clock: Clock, bus: EventBus) -> None:
        self._clock = clock
        self._bus = bus
        self._resources: dict[str, _Resource] = {}
        # borrowed from another manager: used, never opened, watched or closed here
        self._lent: dict[str, _Lent] = {}
        self._tasks: dict[
            tuple[str, str], asyncio.Task[None]
        ] = {}  # (resource, "open"|"read"|"broker")
        self._wake = asyncio.Event()
        self._closed = False

    def register(
        self,
        spec: ResourceSpec,
        transport: Transport | DatagramTransport | Sequence[Transport | DatagramTransport],
        *,
        broker: Callable[[], BrokerProtocol] | None = None,
    ) -> None:
        """Add a resource with one transport per connection. The slots of a resource share their
        keys, so only the keys of the first one count for the uniqueness. An `mqtt` resource
        needs `broker`, the factory of the protocol state machine."""
        transports = list(transport) if isinstance(transport, Sequence) else [transport]
        if not transports:
            raise ResourceError("no_transport")
        if spec.kind is ResourceKind.MQTT and broker is None:
            raise ResourceError("no_broker")
        keys = transports[0].keys
        for other in self._resources.values():
            # several broker resources may use one broker: each is a client of its own
            both_brokers = spec.kind is ResourceKind.MQTT and other.spec.kind is ResourceKind.MQTT
            shared = keys & other.transports[0].keys and not both_brokers
            if spec.id == other.spec.id or shared:
                raise ResourceError("duplicate_resource", other=other.spec.id)
        if spec.id in self._lent:
            raise ResourceError("duplicate_resource", other=spec.id)
        health = DeviceHealth(self._clock, self._bus, spec.id, spec.backoff)
        resource = _Resource(spec, transports, None, health)
        if spec.kind is ResourceKind.SERIAL_STREAM:
            resource.receiver = StreamReceiver(
                self._clock,
                health,
                cast(Transport, transports[0]),
                spec.absence,
                on_io_error=lambda kind, _id=spec.id: self._failed(_id, kind),
            )
        elif spec.kind is ResourceKind.MULTICAST:
            resource.hub = DatagramHub(
                self._clock,
                health,
                cast(DatagramTransport, transports[0]),
                spec.absence,
                on_io_error=lambda kind, _id=spec.id: self._failed(_id, kind),
            )
        elif spec.kind is ResourceKind.MQTT:
            assert broker is not None
            resource.broker = BrokerSession(
                self._clock,
                cast(Transport, transports[0]),
                broker,
                health,
                spec.limits.response_timeout,
                spec.keepalive,
                on_io_error=lambda kind, _id=spec.id: self._failed(_id, kind),
                status=spec.status,
            )
        else:
            self._give_session(resource, health)
        self._resources[spec.id] = resource
        self._wake.set()

    def _give_session(self, resource: _Resource, health: DeviceHealth) -> None:
        """The queue and the session of a resource whose devices are asked in turn."""
        spec = resource.spec
        resource.queue = RequestQueue(self._clock, capacity=len(resource.transports))
        session = BluetoothSession if spec.kind is ResourceKind.BLUETOOTH else Session
        resource.session = session(
            self._clock,
            cast(list[Transport], resource.transports),
            resource.queue,
            spec.limits,
            peer=spec.peer,
            credentials=spec.credentials,
            health=health,
            on_io_error=lambda kind: self._failed(spec.id, kind),
            available=lambda: resource.status is ResourceStatus.OPEN,
        )

    async def add(
        self,
        spec: ResourceSpec,
        transport: Transport | DatagramTransport | Sequence[Transport | DatagramTransport],
        *,
        broker: Callable[[], BrokerProtocol] | None = None,
    ) -> ResourceStatus:
        """Register a resource while the manager runs and open it. A refused resource (same id,
        same port as another) raises `ResourceError` before its port is touched. A failed open
        is not an error: the status is `failed` and `run()` reopens it with the usual delays."""
        self.register(spec, transport, broker=broker)
        resource = self._resources[spec.id]
        await self._open_first(resource)
        return resource.status

    async def remove(self, resource_id: str, timeout: float) -> None:
        """Stop and forget one resource, for example to undo an `add`. The users of the resource
        must be stopped first. An unknown id is not an error."""
        resource = self._resources.pop(resource_id, None)
        if resource is None:
            return
        if resource.session is not None:
            resource.session.close()
        if resource.queue is not None:
            resource.queue.close()
        if resource.receiver is not None:
            resource.receiver.close()
        if resource.hub is not None:
            resource.hub.close()
        if resource.broker is not None:
            resource.broker.close()
        tasks = [t for key, t in self._tasks.items() if key[0] == resource_id]
        for task in tasks:
            task.cancel()
        for task in await wait_tasks(self._clock, tasks, CANCEL_GRACE):
            abandon(task, "resource task")
        if resource.broker is not None:
            await resource.broker.stop(min(BROKER_STOP_TIMEOUT, timeout))
        if not await self._close_transport(resource, min(MAX_CLOSE_TIMEOUT, timeout)):
            log.error("resource %s did not close in time", resource_id)
        self._set_status(resource, ResourceStatus.CLOSED)
        self._wake.set()

    def lend(self, spec: ResourceSpec, session: Session) -> None:
        """Use `session`, the session of another manager's resource, as the resource `spec.id`.
        It stays the other manager's: this one never opens, reopens or closes it, and the
        outcomes of its transactions count toward no health."""
        if spec.id in self._resources or spec.id in self._lent:
            raise ResourceError("duplicate_resource", other=spec.id)
        health = DeviceHealth(self._clock, self._bus, spec.id, spec.backoff)
        self._lent[spec.id] = _Lent(spec, LentSession(session), health)

    def lendable(self, resource_id: str) -> Session | None:
        """The session of an open transactional resource of this manager, else None."""
        resource = self._resources.get(resource_id)
        if resource is None or resource.status is not ResourceStatus.OPEN:
            return None
        return resource.session

    def spec(self, resource_id: str) -> ResourceSpec:
        lent = self._lent.get(resource_id)
        return lent.spec if lent is not None else self._get(resource_id).spec

    def session(self, resource_id: str) -> Session | LentSession:
        lent = self._lent.get(resource_id)
        if lent is not None:
            return lent.session
        session = self._get(resource_id).session
        if session is None:
            raise ResourceError("not_transactional")
        return session

    def stream(self, resource_id: str) -> Stream:
        """Claim the data stream of a `serial_stream` resource (one receiver at a time)."""
        receiver = self._get(resource_id).receiver
        if receiver is None:
            raise ResourceError("not_a_stream")
        return receiver.attach()

    def datagrams(self, resource_id: str) -> Datagrams:
        """Attach a receiver to a `multicast` resource: it gets every datagram from now on."""
        hub = self._get(resource_id).hub
        if hub is None:
            raise ResourceError("not_multicast")
        return hub.attach()

    def broker(self, resource_id: str) -> BrokerSession:
        """The broker session of an `mqtt` resource."""
        broker = self._get(resource_id).broker
        if broker is None:
            raise ResourceError("not_a_broker")
        return broker

    def broker_connected(self, resource_id: str) -> bool | None:
        """Whether the broker connection is up; None for an unknown resource or one that is
        no broker connection."""
        resource = self._resources.get(resource_id)
        if resource is None or resource.broker is None:
            return None
        return resource.broker.connected

    def status_of(self, resource_id: str) -> ResourceStatus:
        """The status of a resource; a lent one is open as long as it is lent."""
        return ResourceStatus.OPEN if resource_id in self._lent else self._get(resource_id).status

    def health(self, resource_id: str) -> DeviceHealth:
        lent = self._lent.get(resource_id)
        return lent.health if lent is not None else self._get(resource_id).health

    def info(self) -> list[ResourceInfo]:
        result = []
        for resource_id in sorted(self._resources):
            resource = self._resources[resource_id]
            stats = resource.queue.stats if resource.queue is not None else None
            session = resource.session
            result.append(
                ResourceInfo(
                    id=resource_id,
                    kind=resource.spec.kind.value,
                    status=resource.status.value,
                    waiting=stats.waiting if stats else 0,
                    dropped_overdue=stats.dropped_overdue if stats else 0,
                    transactions=session.transactions if session else 0,
                    dropped=self._dropped(resource),
                    connections=len(resource.transports),
                    messages=self._messages(resource),
                    sent=resource.broker.sent if resource.broker else 0,
                )
            )
        return result

    async def open_all(self) -> None:
        """Open every transport; a failure marks the resource failed, it never raises."""
        await asyncio.gather(*(self._open_first(r) for r in self._resources.values()))

    async def run(self) -> None:
        """Reopen failed resources and run the read loops of open stream resources, one task
        each. Ends when cancelled or after `close`."""
        try:
            while not self._closed:
                self._wake.clear()
                for resource in self._resources.values():
                    self._start_due(resource)
                await self._wake.wait()
        finally:
            await self._stop_tasks()

    def _start_due(self, resource: _Resource) -> None:
        """Start what a resource needs now and what does not run yet: the reopening of a failed
        one, the read loop or the broker connection of an open one."""
        if resource.status is ResourceStatus.FAILED:
            self._start_once(resource, "open", lambda: self._reopen(resource))
        if resource.status is not ResourceStatus.OPEN:
            return
        receiver, hub, broker = resource.receiver, resource.hub, resource.broker
        if receiver is not None:
            self._start_once(resource, "read", lambda: self._read(resource, receiver))
        if hub is not None:
            self._start_once(resource, "read", lambda: self._read_hub(resource, hub))
        if broker is not None:
            self._start_once(resource, "broker", lambda: self._run_broker(resource, broker))

    def _start_once(
        self,
        resource: _Resource,
        name: str,
        work: Callable[[], Coroutine[object, object, None]],
    ) -> None:
        if (resource.spec.id, name) not in self._tasks:
            self._start(resource.spec.id, name, work())

    def _close_handles(self) -> None:
        for resource in self._resources.values():
            for handle in (
                resource.session,
                resource.queue,
                resource.receiver,
                resource.hub,
                resource.broker,
            ):
                if handle is not None:
                    handle.close()

    async def _wait_sessions_idle(self, deadline: float) -> None:
        """Give running transactions half of the time left to end."""
        sessions = [r.session for r in self._resources.values() if r.session is not None]
        if any(session.active for session in sessions):
            wait = max(0.0, (deadline - self._clock.monotonic()) / 2)
            with contextlib.suppress(TimeoutError):
                await within(self._clock, _all_idle(sessions), wait)

    async def close(self, deadline: float) -> None:
        if self._closed:
            return
        self._closed = True
        self._close_handles()
        self._wake.set()
        await self._stop_tasks()
        brokers = [r.broker for r in self._resources.values() if r.broker is not None]
        if brokers:
            stop = min(BROKER_STOP_TIMEOUT, max(0.0, (deadline - self._clock.monotonic()) / 2))
            await asyncio.gather(*(broker.stop(stop) for broker in brokers))
        await self._wait_sessions_idle(deadline)
        remaining = min(MAX_CLOSE_TIMEOUT, max(0.0, deadline - self._clock.monotonic()))
        resources = list(self._resources.values())
        results = await asyncio.gather(*(self._close_transport(r, remaining) for r in resources))
        for resource, closed in zip(resources, results, strict=True):
            if not closed:
                log.error("resource %s did not close in time", resource.spec.id)
            self._set_status(resource, ResourceStatus.CLOSED)

    def _get(self, resource_id: str) -> _Resource:
        resource = self._resources.get(resource_id)
        if resource is None:
            raise ResourceError("unknown_resource")
        return resource

    def _set_status(self, resource: _Resource, status: ResourceStatus) -> None:
        if resource.status is status:
            return
        resource.status = status
        self._bus.publish(ResourceStateChanged(resource.spec.id, status.value))

    def _failed(self, resource_id: str, kind: str) -> None:
        resource = self._resources.get(resource_id)
        if resource is None:
            return  # removed: a task abandoned on the way out may still report
        if self._closed or resource.status is not ResourceStatus.OPEN:
            return  # shutting down, already failed or closed: effective once per failure
        if resource.queue is not None:
            resource.queue.fail_waiters("resource_unavailable")
        self._set_status(resource, ResourceStatus.FAILED)
        self._stream_offline(resource)
        log.error("resource %s failed: %s", resource_id, kind)
        self._wake.set()

    @staticmethod
    def _messages(resource: _Resource) -> int:
        if resource.receiver is not None:
            return resource.receiver.chunks
        if resource.hub is not None:
            return resource.hub.received
        return resource.broker.messages if resource.broker is not None else 0

    @staticmethod
    def _dropped(resource: _Resource) -> int:
        if resource.receiver is not None:
            return resource.receiver.dropped
        if resource.hub is not None:
            return resource.hub.dropped
        return resource.broker.dropped if resource.broker is not None else 0

    @staticmethod
    def _stream_offline(resource: _Resource) -> None:
        """No read loop runs while a stream resource is failed, so nothing else would notice
        that the meter has gone: it is offline until the next byte after the reopen."""
        if resource.receiver is not None or resource.hub is not None:
            resource.health.set_availability("", Availability.OFFLINE)

    async def _open_one(self, transport: Transport | DatagramTransport) -> str | None:
        """Open once, bounded; the error type name on failure, None on success."""
        try:
            await within(self._clock, transport.open(), OPEN_TIMEOUT)
        except RadioUnavailable as error:
            return error.reason
        except Exception as error:  # noqa: BLE001 - only the type is reported
            if isinstance(error, OSError) and error.errno is not None:
                # some transports (multicast) re-raise without text: the number says why
                return f"{type(error).__name__} errno {error.errno}"
            return type(error).__name__
        return None

    async def _open_transport(self, resource: _Resource) -> str | None:
        """Open all connections at once. If one fails, those that opened are closed again, so
        that the resource is either open as a whole or not at all. Returns the error type name
        of the first failure, None on success (the memo of the plugins starts empty then)."""
        results = await asyncio.gather(*(self._open_one(t) for t in resource.transports))
        error_name = next((name for name in results if name is not None), None)
        if error_name is None and resource.broker is not None:
            error_name = await self._start_broker(resource, resource.broker)
            if error_name is not None:
                results = [None] * len(resource.transports)  # all opened: close them all
        if error_name is not None:
            opened = [t for t, name in zip(resource.transports, results, strict=True) if not name]
            await asyncio.gather(*(self._close_one(t, AFTER_OPEN_CLOSE_TIMEOUT) for t in opened))
            return error_name
        if resource.session is not None:
            resource.session.clear_memo()
        return None

    async def _start_broker(self, resource: _Resource, broker: BrokerSession) -> str | None:
        """CONNECT and SUBSCRIBE on the opened transport; the error type name on failure."""
        try:
            await within(self._clock, broker.start(), OPEN_TIMEOUT)
        except BrokerRefused as error:
            log.error("resource %s refused by broker: %d", resource.spec.id, error.reason)
            return type(error).__name__
        except CommunicationError as error:
            return error.code
        except Exception as error:  # noqa: BLE001 - only the type is reported
            return type(error).__name__
        return None

    async def _open_first(self, resource: _Resource) -> None:
        if self._closed or resource.status is ResourceStatus.OPEN:
            return
        error_name = await self._open_transport(resource)
        if self._closed:
            await self._close_after_open(resource, error_name)
            return
        if error_name is not None:
            log.error("resource %s cannot be opened: %s", resource.spec.id, error_name)
            self._set_status(resource, ResourceStatus.FAILED)
            self._stream_offline(resource)
            self._wake.set()
            return
        self._set_status(resource, ResourceStatus.OPEN)
        self._wake.set()

    async def _reopen(self, resource: _Resource) -> None:
        spec = resource.spec
        delay = spec.reopen_initial
        while not self._closed:
            await self._close_transport(resource, REOPEN_CLOSE_TIMEOUT)
            await self._clock.sleep(delay)
            if self._closed:
                return
            error_name = await self._open_transport(resource)
            if self._closed:
                await self._close_after_open(resource, error_name)
                return
            if error_name is None:
                self._set_status(resource, ResourceStatus.OPEN)
                log.info("resource %s reopened", spec.id)
                self._wake.set()
                return
            delay = min(delay * 2, spec.reopen_max)

    async def _read(self, resource: _Resource, receiver: StreamReceiver) -> None:
        try:
            await receiver.run()
        except Exception as error:  # noqa: BLE001 - only the type is reported
            self._failed(resource.spec.id, type(error).__name__)

    async def _read_hub(self, resource: _Resource, hub: DatagramHub) -> None:
        try:
            await hub.run()
        except Exception as error:  # noqa: BLE001 - only the type is reported
            self._failed(resource.spec.id, type(error).__name__)

    async def _run_broker(self, resource: _Resource, broker: BrokerSession) -> None:
        try:
            await broker.run()
        except Exception as error:  # noqa: BLE001 - only the type is reported
            self._failed(resource.spec.id, type(error).__name__)

    async def _close_after_open(self, resource: _Resource, error_name: str | None) -> None:
        """An open that ended after `close` began must not leave its transport open."""
        if error_name is None:
            await self._close_transport(resource, AFTER_OPEN_CLOSE_TIMEOUT)

    async def _close_transport(self, resource: _Resource, timeout: float) -> bool:
        """Close all connections with a bound each; transports never raise, a hanging one counts
        as not closed."""
        results = await asyncio.gather(*(self._close_one(t, timeout) for t in resource.transports))
        return all(results)

    async def _close_one(self, transport: Transport | DatagramTransport, timeout: float) -> bool:
        try:
            return await within(
                self._clock,
                transport.close(timeout),
                timeout + CLOSE_MARGIN,
                grace=0.0,
            )
        except TimeoutError:
            return False

    def _start(self, resource_id: str, name: str, work: Coroutine[object, object, None]) -> None:
        task = asyncio.ensure_future(work)
        key = (resource_id, name)
        self._tasks[key] = task

        def _done(done: asyncio.Future[None]) -> None:
            if self._tasks.get(key) is done:
                del self._tasks[key]
            if not done.cancelled() and done.exception() is not None:
                log.error(
                    "resource %s task failed: %s", resource_id, type(done.exception()).__name__
                )
            self._wake.set()

        task.add_done_callback(_done)

    async def _stop_tasks(self) -> None:
        tasks: Sequence[asyncio.Task[None]] = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        for task in await wait_tasks(self._clock, tasks, CANCEL_GRACE):
            abandon(task, "resource task")


async def _all_idle(sessions: Sequence[Session]) -> None:
    await asyncio.gather(*(session.wait_idle() for session in sessions))
