"""Device plugin for Carlo Gavazzi energy meters over Modbus TCP (read only).

Everything the plugin knows about a meter comes from its profile (one profile per model); the
plugin only names the device and offers the way of connecting. The EM24 E1 speaks Modbus TCP at
its own Ethernet port, so there is only the network."""

from confluxius.plugin_api import (
    Attachment,
    DeviceIntegration,
    Discovery,
    Field,
    PluginContext,
    Setup,
    TcpMode,
    discovery_from_profile,
)


class CarloGavazzi(DeviceIntegration):
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            adapter="modbus_tcp",
            tcp_modes=(TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502),),
        ),
        ("connection", "address", "test", "name"),
    )

    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": Field(
                kind="number",
                minimum=1,
                maximum=86400,
                default=10,
                label_key="settings.interval_seconds.label",
                help_key="settings.interval_seconds.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context

    async def discover(self) -> Discovery:
        # The instance is the stable key of the device: the serial number is not read.
        key = self.context.instance_id
        profile, variant = self.context.profile, self.context.variant
        if profile is None or variant is None:
            return Discovery(device_key=key, name=key)
        return discovery_from_profile(
            profile,
            variant,
            device_key=key,
            interval_seconds=float(self.context.settings.get("interval_seconds", 10)),
        )
