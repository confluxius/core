"""Load generator for the communication layer: reads blocks of holding registers at a fixed
rate. No model for real plugins; scheduling and block building belong to the platform (phase 5)."""

from decimal import Decimal

from confluxius.plugin_api import (
    CommunicationError,
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    PluginContext,
    PluginError,
    Priority,
    ServiceIntegration,
)

DEVICE_KEY = "bus_load"


class BusLoad(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "start": Field(
                kind="integer",
                minimum=0,
                maximum=65535,
                default=0,
                label_key="settings.start.label",
            ),
            "count": Field(
                kind="integer",
                minimum=1,
                maximum=125,
                default=60,
                label_key="settings.count.label",
            ),
            "blocks": Field(
                kind="integer",
                minimum=1,
                maximum=20,
                default=3,
                label_key="settings.blocks.label",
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
        self.start = int(settings["start"])
        self.count = int(settings["count"])
        self.blocks = int(settings["blocks"])
        self.interval = float(settings["interval_seconds"])
        self.errors = 0
        if self.start + self.blocks * self.count > 65536:
            raise PluginError("invalid_range")
        context.register_device(
            Discovery(
                device_key=DEVICE_KEY,
                name="Bus load",
                entities=tuple(
                    EntityDescription(
                        point=f"block_{n}",
                        name=f"Block {n}",
                        entity_type=EntityType.SENSOR,
                        measurement_class="other",
                        unit=None,
                    )
                    for n in range(1, self.blocks + 1)
                ),
            )
        )

    async def run(self) -> None:
        context = self.context
        connection = context.connection()
        next_round = context.monotonic()
        while True:
            for n in range(1, self.blocks + 1):
                try:
                    async with connection.transaction(Priority.SCHEDULED) as modbus:
                        values = await modbus.read_holding_registers(
                            self.start + (n - 1) * self.count, self.count
                        )
                except CommunicationError as error:
                    self.errors += 1
                    context.log.debug(error.code)
                    continue
                context.publish(DEVICE_KEY, f"block_{n}", Decimal(values[0]))
            # fixed rate, not a fixed pause; a round that overran skips the missed rounds
            next_round += self.interval
            now = context.monotonic()
            if next_round <= now:
                missed = int((now - next_round) / self.interval) + 1
                next_round += missed * self.interval
            await context.sleep(next_round - now)
