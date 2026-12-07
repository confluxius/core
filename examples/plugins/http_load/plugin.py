"""Load generator for HTTP resources: reads one JSON field from a path at a fixed rate.
No model for real plugins; scheduling and device knowledge belong to the integrations."""

from decimal import Decimal, InvalidOperation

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

DEVICE_KEY = "http_load"
POINT = "value"


class HttpLoad(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "path": Field(kind="string", default="/status", label_key="settings.path.label"),
            "field": Field(kind="string", default="power_w", label_key="settings.field.label"),
            "interval_seconds": Field(
                kind="number",
                minimum=1,
                maximum=3600,
                default=5,
                label_key="settings.interval_seconds.label",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        settings = context.settings
        self.path = str(settings["path"])
        self.field = str(settings["field"])
        self.interval = float(settings["interval_seconds"])
        if not self.path.startswith("/"):
            raise PluginError("invalid_path")
        self.errors = 0
        context.register_device(
            Discovery(
                device_key=DEVICE_KEY,
                name="HTTP load",
                entities=(
                    EntityDescription(
                        point=POINT,
                        name="Value",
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
        next_round = context.monotonic()
        while True:
            self._fail_or_publish(await self._read(connection))
            # fixed rate, not a fixed pause; a round that overran skips the missed rounds
            next_round += self.interval
            now = context.monotonic()
            if next_round <= now:
                missed = int((now - next_round) / self.interval) + 1
                next_round += missed * self.interval
            await context.sleep(next_round - now)

    async def _read(self, connection) -> Decimal | str:
        """The value, or the error code (counted and logged by the caller)."""
        try:
            async with connection.transaction(Priority.SCHEDULED) as http:
                response = await http.get(self.path)
        except CommunicationError as error:
            return error.code
        if response.status != 200:
            return f"status_{response.status}"
        try:
            document = response.json()
            return Decimal(str(document[self.field]))  # type: ignore[index]
        except (ValueError, KeyError, TypeError, InvalidOperation):
            return "missing_field"

    def _fail_or_publish(self, result: Decimal | str) -> None:
        if isinstance(result, str):
            self.errors += 1
            self.context.log.debug(result)
        else:
            self.context.publish(DEVICE_KEY, POINT, result)
