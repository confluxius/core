"""Values from the topics of a broker.

One subscription per topic. A value is only worth something while the connection stands: when
it is lost, every value turns unavailable before anything of a later connection is passed on.
Topics and payloads are never logged."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence

from confluxius.integrations.mqtt_device.values import (
    MAX_PAYLOAD,
    Definition,
    Scalar,
    ValueBook,
    extract,
)
from confluxius.plugin_api import (
    CommunicationError,
    Connection,
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    PluginContext,
    PluginError,
    Quality,
    ServiceIntegration,
)

DEVICE_NAME = "MQTT"
NAME_KEY = "label"  # its text is "{name}": a typed name is never taken for a text key
_RESUBSCRIBE_PAUSE = 2.0
_REFUSED_PAUSE = 60.0  # the broker's rights rarely change


def _text(name: str, **more) -> Field:
    return Field(
        kind="string",
        label_key=f"settings.values.{name}.label",
        help_key=f"settings.values.{name}.help",
        **more,
    )


_VALUE = Field(
    kind="object",
    fields={
        "key": _text("key", required=True, pattern=r"[a-z0-9_]{1,32}"),
        "name": _text("name", required=True, pattern=r".{1,80}"),
        "topic": _text("topic", required=True, pattern=r"[^+#\x00]{1,256}"),
        "path": _text("path", default="", pattern=r".{0,256}"),
        "type": Field(
            kind="choice",
            choices=("number", "text"),
            default="number",
            label_key="settings.values.type.label",
            help_key="settings.values.type.help",
        ),
        "unit": _text("unit", default=""),
        "timeout_minutes": Field(
            kind="integer",
            minimum=0,
            maximum=1440,
            default=0,
            label_key="settings.values.timeout_minutes.label",
            help_key="settings.values.timeout_minutes.help",
        ),
    },
)


def _entity(definition: Definition) -> EntityDescription:
    number = definition.type == "number"
    return EntityDescription(
        point=definition.key,
        name=NAME_KEY,
        name_params={"name": definition.name},
        entity_type=EntityType.SENSOR if number else EntityType.TEXT,
        measurement_class="other",
        unit=(definition.unit or None) if number else None,
    )


class MqttDevice(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "values": Field(
                kind="list",
                item=_VALUE,
                required=True,
                maximum=100,
                label_key="settings.values.label",
                help_key="settings.values.help",
            )
        },
    )

    def __init__(self) -> None:
        self._context: PluginContext | None = None
        self._device = ""
        self._topics: dict[str, list[Definition]] = {}
        self._keys: list[str] = []
        self._book = ValueBook(())
        self._unusable: dict[str, str] = {}  # wrong in the configuration
        self._problems: dict[str, str] = {}  # wrong with what the broker said or did
        self._read: dict[str, tuple[bytes, list]] = {}  # topic -> payload and what it said
        self._epoch = 0  # the connection whose messages count; 0: declared lost
        self._wake = asyncio.Event()  # the deadlines of the book changed

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        # the user picked them to be seen: the first ones in the configured order
        return tuple(entity.point for entity in entities[:5])

    def describe(self) -> Mapping[str, object]:
        return {"problems": {**self._unusable, **self._problems}}

    async def setup(self, context: PluginContext) -> None:
        definitions = [Definition(**entry) for entry in context.settings.get("values") or []]
        if not definitions or len({d.key for d in definitions}) != len(definitions):
            raise PluginError("invalid_settings", reason="values")
        self._context = context
        self._device = context.instance_id
        accepted, entities = [], []
        for definition in definitions:
            entity = _entity(definition)
            refused = context.check_entity(entity)
            if refused is not None:
                self._unusable[definition.key] = refused
                continue
            accepted.append(definition)
            entities.append(entity)
            self._topics.setdefault(definition.topic, []).append(definition)
        self._keys = [d.key for d in accepted]
        self._book = ValueBook(accepted)
        context.register_device(
            Discovery(device_key=self._device, name=DEVICE_NAME, entities=tuple(entities))
        )
        self._all_unavailable()

    async def run(self) -> None:
        assert self._context is not None
        connection = self._context.connection()
        tasks = [asyncio.ensure_future(self._listen(connection, topic)) for topic in self._topics]
        tasks.append(asyncio.ensure_future(self._watch_link(connection)))
        tasks.append(asyncio.ensure_future(self._follow_up(connection)))
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _listen(self, connection: Connection, topic: str) -> None:
        assert self._context is not None
        while True:
            pause = _RESUBSCRIBE_PAUSE
            try:
                async with connection.subscribe(topic) as messages:
                    async for message in messages:
                        self._handle(connection, topic, message.payload)
            except CommunicationError as error:
                self._context.log.debug(error.code)
                if error.code == "subscription_refused":
                    pause = _REFUSED_PAUSE
                    for definition in self._topics[topic]:
                        self._problems[definition.key] = error.code
            await self._context.sleep(pause)

    def _accept(self, connection: Connection) -> bool:
        """Whether a message counts now. The subscription runs on across reconnects, so the
        first message of a new connection makes everything unavailable itself, however far
        the task that watches the connection has got."""
        if not connection.connected:
            return False
        if connection.connections != self._epoch:
            if self._epoch:  # the loss of the one before is not declared yet
                self._all_unavailable(hold=True)
            self._epoch = connection.connections
        return True

    async def _watch_link(self, connection: Connection) -> None:
        seen = 0
        try:
            while True:
                seen = await connection.wait_connected(after=seen)
                self._epoch = self._epoch or seen
                await connection.wait_disconnected(seen)
                if self._epoch == seen:
                    self._all_unavailable(hold=connection.connected)
                    self._epoch = 0
        except CommunicationError:  # the resource has ended
            return

    def _handle(self, connection: Connection, topic: str, payload: bytes) -> None:
        assert self._context is not None
        if not self._accept(connection):
            return
        now = self._context.monotonic()
        for definition, value, reason in self._said(topic, payload):
            if reason is None:
                self._problems.pop(definition.key, None)
            else:
                self._problems[definition.key] = reason
            if self._book.offer(definition.key, value, now):
                self._publish(definition.key, value)
        self._wake.set()

    def _said(self, topic: str, payload: bytes) -> list:
        """What the payload says for each value of the topic; a repeated one is not read
        again."""
        before = self._read.get(topic)
        if before is not None and before[0] == payload:
            return before[1]
        found = [(d, *extract(payload, d.path, d.type)) for d in self._topics[topic]]
        if len(payload) <= MAX_PAYLOAD:
            self._read[topic] = (payload, found)
        return found

    async def _follow_up(self, connection: Connection) -> None:
        """Pass on what falls due without a message: held-back changes and timeouts."""
        assert self._context is not None
        while True:
            self._wake.clear()
            deadline = self._book.next_deadline()
            if deadline is None:
                await self._wake.wait()
                continue
            await self._sleep_or_wake(deadline - self._context.monotonic())
            if connection.connected and connection.connections == self._epoch:
                for key, value in self._book.due(self._context.monotonic()):
                    self._publish(key, value)

    async def _sleep_or_wake(self, seconds: float) -> None:
        assert self._context is not None
        waits = [
            asyncio.ensure_future(self._context.sleep(max(0.0, seconds))),
            asyncio.ensure_future(self._wake.wait()),
        ]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()

    def _all_unavailable(self, hold: bool = False) -> None:
        """`hold`: the next connection stands already. Its values wait a second, so that
        whoever reads the states sees the break and not only the value after it."""
        assert self._context is not None
        self._book.reset(self._context.monotonic() if hold else None)
        self._problems.clear()
        for key in self._keys:
            self._publish(key, None)

    def _publish(self, key: str, value: Scalar | None) -> None:
        assert self._context is not None
        quality = Quality.UNAVAILABLE if value is None else Quality.VALID
        self._context.publish(self._device, key, value, quality=quality)
