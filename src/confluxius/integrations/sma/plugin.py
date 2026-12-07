"""Device plugin for SMA inverters over Modbus TCP (read only).

Everything the plugin knows about a device comes from its profile (one profile per family); the
plugin only names the device and offers the way of connecting. The RS485 port of these devices
does not speak Modbus, so there is only the network."""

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

INTERVAL_SECONDS = 30  # a cycle is several small reads with a pause between them
MIN_INTERVAL_SECONDS = 20  # a cycle takes about 12 s; shorter intervals only lose due times


class SMA(DeviceIntegration):
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            adapter="modbus_tcp",
            tcp_modes=(TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502),),
        ),
        ("profile", "connection", "address", "test", "name"),
    )

    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": Field(
                kind="number",
                minimum=MIN_INTERVAL_SECONDS,
                maximum=86400,
                default=INTERVAL_SECONDS,
                label_key="settings.interval_seconds.label",
                help_key="settings.interval_seconds.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context

    async def discover(self) -> Discovery:
        # Every instance has exactly one unit id on its connection: the instance is the stable
        # key of the device (the serial number is read later, as part of the identity).
        key = self.context.instance_id
        profile, variant = self.context.profile, self.context.variant
        if profile is None or variant is None:
            return Discovery(device_key=key, name=key)
        return discovery_from_profile(
            profile,
            variant,
            device_key=key,
            interval_seconds=float(self.context.settings.get("interval_seconds", INTERVAL_SECONDS)),
        )
