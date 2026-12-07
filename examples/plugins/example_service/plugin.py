"""Service plugin that reports one simulated outdoor temperature."""

from decimal import Decimal

from confluxius.plugin_api import (
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    Form,
    FormStep,
    PluginContext,
    ServiceIntegration,
)

DEVICE_KEY = "virtual"


class ExampleService(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": Field(
                kind="number",
                minimum=0.1,
                maximum=86400,
                default=60,
                label_key="settings.interval_seconds.label",
                help_key="settings.interval_seconds.help",
            ),
            "token": Field(
                kind="string",
                secret=True,
                label_key="settings.token.label",
                help_key="settings.token.help",
            ),
        },
    )
    form = Form(
        steps=(
            FormStep(key="auth", title_key="form.auth.title", fields=("token",)),
            FormStep(key="site", title_key="form.site.title", fields=("interval_seconds",)),
        )
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        self.interval = float(context.settings["interval_seconds"])
        context.register_device(
            Discovery(
                device_key=DEVICE_KEY,
                name="Virtual weather station",
                entities=(
                    EntityDescription(
                        point="outdoor_temperature",
                        name="entity.outdoor_temperature",
                        entity_type=EntityType.SENSOR,
                        measurement_class="temperature",
                        unit="°C",
                    ),
                ),
                push_interval_seconds=self.interval,
            )
        )

    async def run(self) -> None:
        while True:
            now = self.context.utc_now()
            # a sawtooth between 10.0 and 20.0 degrees that repeats every hour
            seconds = Decimal(now.minute * 60 + now.second)
            value = (Decimal(10) + seconds / Decimal(360)).quantize(Decimal("0.1"))
            self.context.publish(DEVICE_KEY, "outdoor_temperature", value)
            await self.context.sleep(self.interval)
