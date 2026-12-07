"""Test plugin for the loop watchdog: blocks the event loop on purpose. Never run it in production."""

import time

from confluxius.plugin_api import Field, PluginContext, ServiceIntegration


class StallTest(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "after_seconds": Field(
                kind="number",
                minimum=0,
                maximum=3600,
                default=10,
                label_key="settings.after_seconds.label",
            ),
            "block_seconds": Field(
                kind="number",
                minimum=0,
                maximum=3600,
                default=120,
                label_key="settings.block_seconds.label",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context

    async def run(self) -> None:
        await self.context.sleep(float(self.context.settings["after_seconds"]))
        time.sleep(float(self.context.settings["block_seconds"]))  # noqa: ASYNC251 - blocks on purpose
        await self.context.sleep(1)
