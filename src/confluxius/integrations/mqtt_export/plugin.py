"""Exports every new value of every selected entity to an MQTT broker, retained under
`<base_topic>/<entity_id>`. The broker resource carries the status topic (online after each
connection, offline as Last Will and at an orderly stop). While the broker is away at most one
value per entity waits; after each connection the current state of all entities goes out.
When the selection of the target drops a value, its retained topic is emptied, so that no old
value stays at the broker looking current."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from confluxius.integrations.mqtt_export.format import payload_for, sendable, topic_for
from confluxius.plugin_api import (
    Attachment,
    Connection,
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


class MqttExport(ExportIntegration):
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
                fields=("payload", "retain", "qos"),
            ),
        ),
        hidden=("include", "exclude"),
    )
    settings_schema = Field(
        kind="object",
        fields={
            # a topic without wildcards and without "/" at the end
            "base_topic": Field(
                kind="string",
                default="confluxius",
                pattern=r"[^+#\x00]{0,200}[^+#\x00/]",
                label_key="settings.base_topic.label",
                help_key="settings.base_topic.help",
            ),
            "payload": Field(
                kind="choice",
                choices=("value", "json"),
                default="value",
                label_key="settings.payload.label",
                option_keys={
                    "value": "settings.payload.option.value",
                    "json": "settings.payload.option.json",
                },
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

    async def setup(self, context: PluginContext) -> None:
        settings: Mapping[str, Any] = context.settings
        self._base = settings["base_topic"]
        self._mode = settings["payload"]
        self._qos = settings["qos"]
        self._retain = settings["retain"]
        connection: Connection = context.connection()
        if not connection.status_topic:
            raise PluginError("status_topic_required", expected=f"{self._base}/status")
        self._context = context
        self._selection = Selection.from_settings(settings["include"], settings["exclude"])
        # by entity uid, the topic of every value this target may get, sent or not yet: a
        # value without a state since the start may still be retained at the broker
        self._topics: dict[str, str] = {}
        self._follow_selection()
        self._runner = ExportRunner(
            context,
            connection,
            self._selection,
            self._encode,
            sendable=lambda view: sendable(view, self._mode),
            feed_size=FEED_SIZE,
        )

    def counters(self) -> Mapping[str, int]:
        return self._runner.counters()

    async def run(self) -> None:
        watcher = asyncio.create_task(self._watch_selection()) if self._retain else None
        try:
            await self._runner.run()
        finally:
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    async def _watch_selection(self) -> None:
        number = 0
        while True:
            number = await self._context.wait_registry_change(number)
            cleared = self._follow_selection()
            if cleared and self._retain:
                self._runner.push([Message(topic, b"", self._qos, True) for topic in cleared])

    def _follow_selection(self) -> list[str]:
        """The topics of the values deselected or renamed since the last call; learns the new
        ones. A removed value is not deselected, so its topic stays. A deselection while the
        instance is stopped cannot be seen: the platform shows it no deselected value."""
        dropped = [uid for uid in self._topics if not self._context.is_exported(uid)]
        cleared = [self._topics.pop(uid) for uid in dropped]
        for info in self._context.describe_entities():
            if not self._selection.owner_needed(info) and self._selection.selects(info):
                topic = topic_for(self._base, info.entity_id)
                old = self._topics.get(info.entity_uid, topic)
                if old != topic:  # renamed: the old topic would keep the last value
                    cleared.append(old)
                self._topics[info.entity_uid] = topic
        return cleared

    def _encode(self, view: StateView) -> Message | None:
        payload = payload_for(view, self._mode)
        if payload is None:
            return None
        return Message(topic_for(self._base, view.entity_id), payload, self._qos, self._retain)
