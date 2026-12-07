"""Protocol plugin that provides the "loopback" adapter."""

from confluxius.plugin_api import Field, Link, PluginContext, ProtocolAdapter


class LoopbackClient:
    """Client of one transaction: sends data and reads the same number of bytes back."""

    def __init__(self, link: Link) -> None:
        self._link = link

    async def echo(self, data: bytes) -> bytes:
        await self._link.send(data)
        return await self._link.receive(len(data))


class ExampleProtocol(ProtocolAdapter):
    settings_schema = Field(
        kind="object",
        fields={
            "timeout_seconds": Field(
                kind="number",
                minimum=0.1,
                maximum=60,
                default=3,
                label_key="settings.timeout_seconds.label",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.settings = context.settings

    def client(self, adapter: str, link: Link) -> LoopbackClient:
        return LoopbackClient(link)
