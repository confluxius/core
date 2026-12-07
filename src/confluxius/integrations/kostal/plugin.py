"""Device plugin for Kostal devices over Modbus TCP (read only).

Everything the plugin knows about a device comes from its profile: one per byte order of the PIKO
IQ and PLENTICORE, one for the PIKO CI, one for the Smart Energy Meter. The profile also names
the TCP port, which differs between inverters and meter."""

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

INTERVAL_SECONDS = 10
MIN_INTERVAL_SECONDS = 5


class Kostal(DeviceIntegration):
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
