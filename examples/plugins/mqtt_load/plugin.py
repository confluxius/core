"""Load generator for MQTT resources: counts the messages of one topic filter and publishes
the count at a fixed rate. No model for real plugins; topics and payloads belong to the
integrations."""

import asyncio
from decimal import Decimal

from confluxius.plugin_api import (
    CommunicationError,
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    PluginContext,
    PluginError,
    ServiceIntegration,
)

POINT = "received"
RESUBSCRIBE_PAUSE = 2.0


def _valid_topic(topic: str) -> bool:
    """A topic name for publishing: not empty, no wildcards, no NUL, at most 65535 bytes."""
    return (
        0 < len(topic.encode("utf-8", "surrogatepass")) <= 65535
        and "+" not in topic
        and "#" not in topic
        and "\x00" not in topic
    )


def _valid_filter(topic_filter: str) -> bool:
    """A topic filter: `+` is a whole level, `#` is the whole last level."""
    if not topic_filter or "\x00" in topic_filter:
        return False
    if len(topic_filter.encode("utf-8", "surrogatepass")) > 65535:
        return False
    levels = topic_filter.split("/")
    for index, level in enumerate(levels):
        if "#" in level and (level != "#" or index != len(levels) - 1):
            return False
        if "+" in level and level != "+":
            return False
    return True


class MqttLoad(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "subscribe": Field(kind="string", required=True, label_key="settings.subscribe.label"),
            "publish_topic": Field(
                kind="string", default="", label_key="settings.publish_topic.label"
            ),
            "interval_seconds": Field(
                kind="number",
                minimum=0.1,
                maximum=3600,
                default=5,
                label_key="settings.interval_seconds.label",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        settings = context.settings
        self.topic_filter = str(settings["subscribe"])
        self.publish_topic = str(settings.get("publish_topic", ""))
        self.interval = float(settings["interval_seconds"])
        if not _valid_filter(self.topic_filter):
            raise PluginError("invalid_subscribe")
        if self.publish_topic and not _valid_topic(self.publish_topic):
            raise PluginError("invalid_publish_topic")
        self.received = 0
        # one device per instance, so that two instances keep separate counters
        self.device_key = context.instance_id
        context.register_device(
            Discovery(
                device_key=self.device_key,
                name="MQTT load",
                entities=(
                    EntityDescription(
                        point=POINT,
                        name="Received",
                        entity_type=EntityType.SENSOR,
                        measurement_class="other",
                        unit=None,
                    ),
                ),
            )
        )

    async def run(self) -> None:
        context = self.context
        connection = context.connection()
        counting = asyncio.ensure_future(self._count(connection))
        try:
            next_round = context.monotonic()
            while True:
                context.publish(self.device_key, POINT, Decimal(self.received))
                if self.publish_topic:
                    await self._send(connection)
                # fixed rate, not a fixed pause; a round that overran skips the missed rounds
                next_round += self.interval
                now = context.monotonic()
                if next_round <= now:
                    missed = int((now - next_round) / self.interval) + 1
                    next_round += missed * self.interval
                await context.sleep(next_round - now)
        finally:
            counting.cancel()
            await asyncio.gather(counting, return_exceptions=True)

    async def _send(self, connection) -> None:
        try:
            await connection.publish(self.publish_topic, str(self.received).encode(), qos=1)
        except CommunicationError as error:
            self.context.log.debug(error.code)

    async def _count(self, connection) -> None:
        """Count the messages; after a failed or ended subscription, pause and subscribe again."""
        while True:
            try:
                async with connection.subscribe(self.topic_filter) as messages:
                    async for _ in messages:
                        self.received += 1
            except CommunicationError as error:
                self.context.log.debug(error.code)
            await self.context.sleep(RESUBSCRIBE_PAUSE)
