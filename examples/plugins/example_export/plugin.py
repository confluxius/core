"""Export plugin that counts the states it receives."""

import asyncio

from confluxius.plugin_api import ExportIntegration, PluginContext

REPORT_SECONDS = 60


class ExampleExport(ExportIntegration):
    async def setup(self, context: PluginContext) -> None:
        self.context = context
        self.feed = context.subscribe_states()
        self.received = 0

    async def _count(self) -> None:
        async for _state in self.feed:
            self.received += 1

    async def run(self) -> None:
        counter = asyncio.create_task(self._count())
        try:
            while True:
                await self.context.sleep(REPORT_SECONDS)
                self.context.log.debug("received %d states", self.received)
        finally:
            counter.cancel()
