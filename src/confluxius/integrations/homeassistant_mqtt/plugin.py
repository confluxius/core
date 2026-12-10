"""Announces the selected entities to Home Assistant by MQTT discovery and sends their values
with availability. Descriptions go out retained before the values after every connection and
after Home Assistant comes online again; entities that go away get an "offline" value and keep
their description: the plugin never removes anything in Home Assistant."""

from __future__ import annotations

import asyncio
import random
import re
from collections.abc import Callable, Iterator, Mapping
from importlib import metadata
from typing import Any

from confluxius.integrations.homeassistant_mqtt.format import (
    OFFLINE,
    Topics,
    config_payload,
    described,
    ident,
    state_payload,
)
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    Connection,
    EntityInfo,
    ExportIntegration,
    Field,
    Form,
    FormStep,
    Message,
    PluginContext,
    PluginError,
    Setup,
    StateView,
)
from confluxius.plugin_api.export import SELECTION_SCHEMA, ExportRunner, Selection

FEED_SIZE = 1000  # states buffered between the event bus and this exporter
BIRTH_PAUSE = 15.0  # longest random pause after Home Assistant came online
RESUBSCRIBE_PAUSE = 30.0  # after a refused or ended subscription
SWEEP_SECONDS = 30.0  # how long retained descriptions are read after each connection
OWNER_GRACE = 300.0  # how long a retained entity may wait for its owner before it gets offline
_TOPIC = r"[^+#\x00]{0,200}[^+#\x00/]"  # a topic without wildcards and without "/" at the end
_NOT_NODE = re.compile(r"[^a-zA-Z0-9_-]")


def _platform_version() -> str:
    """The installed confluxius version for `origin`; empty when run from the sources."""
    try:
        return metadata.version("confluxius")
    except metadata.PackageNotFoundError:
        return ""


class HomeAssistantMqtt(ExportIntegration):
    wizard = Setup(
        Attachment(kinds=("broker",), adapter="mqtt", default_port=1883, auth=True),
        steps=("connection", "test", "name"),
    )
    form = Form(
        steps=(
            FormStep(key="target", title_key="form.target.title", fields=("base_topic",)),
            FormStep(
                key="advanced",
                title_key="form.advanced.title",
                fields=("discovery_prefix", "birth_topic", "node_id", "retain", "qos"),
            ),
        ),
        hidden=("include", "exclude"),
    )
    settings_schema = Field(
        kind="object",
        fields={
            "discovery_prefix": Field(
                kind="string",
                default="homeassistant",
                pattern=_TOPIC,
                label_key="settings.discovery_prefix.label",
                help_key="settings.discovery_prefix.help",
            ),
            "base_topic": Field(
                kind="string",
                default="confluxius/ha",
                pattern=_TOPIC,
                label_key="settings.base_topic.label",
                help_key="settings.base_topic.help",
            ),
            "birth_topic": Field(
                kind="string",
                default="homeassistant/status",
                pattern=_TOPIC,
                label_key="settings.birth_topic.label",
                help_key="settings.birth_topic.help",
            ),
            # empty: confluxius_<instance id>
            "node_id": Field(
                kind="string",
                default="",
                pattern=r"[a-zA-Z0-9_-]{0,64}",
                label_key="settings.node_id.label",
                help_key="settings.node_id.help",
            ),
            "retain": Field(
                kind="boolean",
                default=True,
                label_key="settings.retain.label",
                help_key="settings.retain.help",
            ),
            "qos": Field(
                kind="integer",
                minimum=0,
                maximum=1,
                default=0,
                label_key="settings.qos.label",
                option_keys={"0": "settings.qos.option.0", "1": "settings.qos.option.1"},
            ),
            "include": SELECTION_SCHEMA,
            "exclude": SELECTION_SCHEMA,
        },
    )
    uniform = staticmethod(random.uniform)  # the pause after a birth; replaceable in tests

    async def setup(self, context: PluginContext) -> None:
        settings: Mapping[str, Any] = context.settings
        self._context = context
        base = settings["base_topic"]
        connection: Connection = context.connection()
        if not connection.status_topic:
            raise PluginError("status_topic_required", expected=f"{base}/status")
        self._connection = connection
        self.node_id = settings["node_id"] or "confluxius_" + _NOT_NODE.sub(
            "_", context.instance_id
        )
        self._topics = Topics(settings["discovery_prefix"], base, self.node_id)
        self._birth_topic = settings["birth_topic"]
        self._qos = settings["qos"]
        self._retain = settings["retain"]
        self._status = (
            connection.status_topic,
            connection.status_online,
            connection.status_offline,
        )
        self._selection = Selection.from_settings(settings["include"], settings["exclude"])
        self._infos: dict[str, EntityInfo] = {}  # described entities by uid
        self._payloads: dict[str, bytes] = {}  # their description as last built, by uid
        self._objects: set[str] = set()  # their object ids
        self._waiting: set[str] = set()  # object ids of entities waiting for their owner
        self._deferred: set[str] = set()  # retained ones left alone because they were waiting
        self._grace_over = False  # after OWNER_GRACE a missing owner no longer holds back
        self._sweep: asyncio.Task[None] | None = None
        self._marked: set[str] = set()  # object ids sent as offline and not described since
        self._descriptions = 0
        self._unavailable = 0
        self._birth: asyncio.Task[None] | None = None
        self._version = _platform_version()
        self._update()
        self._runner = ExportRunner(
            context,
            connection,
            self._selection,
            self._encode,
            on_connected=self._burst,
            feed_size=FEED_SIZE,
        )

    def counters(self) -> Mapping[str, int]:
        return {
            **self._runner.counters(),
            "descriptions": self._descriptions,
            "unavailable": self._unavailable,
        }

    async def run(self) -> None:
        helpers = [
            asyncio.create_task(self._watch_registry()),
            asyncio.create_task(self._subscribed(self._birth_topic, self._on_birth)),
            asyncio.create_task(self._end_grace()),
        ]
        try:
            await self._runner.run()
        finally:
            for task in (self._birth, self._sweep):
                if task is not None:
                    helpers.append(task)
            for task in helpers:
                task.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)

    # --- what is described ------------------------------------------------------------------

    def _selected(self, info: EntityInfo) -> bool:
        if self._selection.owner_needed(info):
            return False  # wait for the device instance: a registry change follows
        return described(info) and self._selection.selects(info)

    def _update(self) -> tuple[list[EntityInfo], list[EntityInfo], list[str]]:
        """Read the descriptions anew: (new, changed, gone uids). An entity counts as changed
        only when its description would read differently (not when, say, its owner became
        known)."""
        infos = self._context.describe_entities()
        current = {info.entity_uid: info for info in infos if self._selected(info)}
        self._waiting = {
            ident(info.entity_uid) for info in infos if self._selection.owner_needed(info)
        }
        new = [info for uid, info in current.items() if uid not in self._infos]
        changed = [
            info
            for uid, info in current.items()
            if uid in self._infos and self._payloads.get(uid) != self._payload(info)
        ]
        gone = [uid for uid in self._infos if uid not in current]
        self._infos = current
        self._payloads = {uid: self._payloads[uid] for uid in current if uid in self._payloads}
        self._objects = {ident(uid) for uid in current}
        self._marked -= self._objects
        return new, changed, gone

    def _payload(self, info: EntityInfo) -> bytes:
        return config_payload(
            info, self._topics, node_id=self.node_id, status=self._status, version=self._version
        )

    def _config(self, info: EntityInfo) -> Message:
        self._descriptions += 1
        payload = self._payloads[info.entity_uid] = self._payload(info)
        return Message(self._topics.config(ident(info.entity_uid)), payload, self._qos, True)

    def _offline(self, object_id: str) -> Message:
        self._marked.add(object_id)
        self._unavailable += 1
        return Message(self._topics.state(object_id), OFFLINE, self._qos, True)

    def _burst(self) -> Iterator[Message]:
        """The descriptions of all described entities, each built from what is known when it
        is drawn. Starts reading the retained descriptions for a while (see `_sweep_retained`)."""
        if self._sweep is None or self._sweep.done():
            self._sweep = asyncio.create_task(self._sweep_retained())
        for uid in list(self._infos):
            info = self._infos.get(uid)
            if info is not None:
                yield self._config(info)

    def _encode(self, view: StateView) -> Message | None:
        info = self._infos.get(view.entity_uid)
        if info is None:
            return None
        topic = self._topics.state(ident(view.entity_uid))
        return Message(topic, state_payload(view, info.entity_type), self._qos, self._retain)

    # --- helpers ----------------------------------------------------------------------------

    async def _watch_registry(self) -> None:
        revision = 0
        while True:
            revision = await self._context.wait_registry_change(revision)
            new, changed, gone = self._update()
            messages = [self._config(info) for info in (*new, *changed)]
            if new:
                messages.extend(self._current_states({info.entity_uid for info in new}))
            messages.extend(self._offline(ident(uid)) for uid in gone)
            messages.extend(self._offline(oid) for oid in self._settle_deferred())
            if messages:
                self._runner.push(messages)

    def _current_states(self, fresh: set[str]) -> list[Message]:
        """The state messages of these entities as they are now."""
        messages: list[Message] = []
        for view in self._context.snapshot_states():
            if view.entity_uid in fresh:
                message = self._encode(view)
                if message is not None:
                    messages.append(message)
        return messages

    async def _subscribed(self, topic_filter: str, handle: Callable[[Message], None]) -> None:
        """Feed every message of `topic_filter` to `handle`; subscribe again after a pause
        when the subscription is refused or ends. The same code again is no news (a refusing
        broker would otherwise write a warning every pause); a message in between makes it news."""
        logged: str | None = None
        while True:
            try:
                async with self._connection.subscribe(topic_filter) as messages:
                    async for message in messages:
                        logged = None
                        handle(message)
            except CommunicationError as error:
                if error.code != logged:
                    logged = error.code
                    self._context.log.warning(
                        "subscription to %s ended: %s", topic_filter, error.code
                    )
            await self._context.sleep(RESUBSCRIBE_PAUSE)

    def _settle_deferred(self) -> list[str]:
        """The deferred object ids to mark offline now: no longer waiting (or the grace is
        over) and not described."""
        due = [
            oid
            for oid in self._deferred
            if oid not in self._objects and (self._grace_over or oid not in self._waiting)
        ]
        self._deferred -= {oid for oid in self._deferred if oid not in self._waiting}
        if self._grace_over:
            self._deferred.clear()
        return sorted(due)

    async def _end_grace(self) -> None:
        """An owner that has not registered within OWNER_GRACE (instance removed, disabled or
        failed) holds back no longer: its retained entities get offline."""
        await self._context.sleep(OWNER_GRACE)
        self._grace_over = True
        offline = [self._offline(oid) for oid in self._settle_deferred()]
        if offline:
            self._runner.push(offline)

    async def _sweep_retained(self) -> None:
        """Read the retained descriptions of this node for `SWEEP_SECONDS` after a connection:
        the broker sends them right after the subscription. Reading them all the time would
        bring back every description this plugin sends."""
        try:
            async with self._connection.subscribe(self._topics.config_filter) as messages:

                async def read() -> None:
                    async for message in messages:
                        self._on_config(message)

                reader = asyncio.create_task(read())
                try:
                    await self._context.sleep(SWEEP_SECONDS)
                finally:
                    reader.cancel()
                    [ended] = await asyncio.gather(reader, return_exceptions=True)
                if isinstance(ended, CommunicationError):
                    raise ended
        except CommunicationError as error:
            self._context.log.warning("reading retained descriptions ended: %s", error.code)

    def _on_birth(self, message: Message) -> None:
        if message.payload != b"online":
            return
        if self._birth is None or self._birth.done():  # one round per pause
            self._birth = asyncio.create_task(self._after_birth())

    async def _after_birth(self) -> None:
        await self._context.sleep(self.uniform(0.0, BIRTH_PAUSE))
        self._runner.refresh()

    def _on_config(self, message: Message) -> None:
        """A retained description of this node for an entity no longer described: mark its
        value offline. An emptied description (deleted in Home Assistant) stays alone."""
        object_id = self._topics.object_of(message.topic)
        if object_id is None or not message.payload:
            return
        if object_id in self._objects or object_id in self._marked:
            return  # described or already offline
        if object_id in self._waiting and not self._grace_over:
            self._deferred.add(object_id)  # decided when the owner is known or the grace ends
            return
        self._runner.push([self._offline(object_id)])
