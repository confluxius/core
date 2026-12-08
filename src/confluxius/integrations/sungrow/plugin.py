"""Device plugin for Sungrow SH hybrid inverters over Modbus (network or RS485), read only.

Everything the plugin knows about a device comes from its profile; the plugin only names the device
and offers the ways of connecting."""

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

INTERVAL_SECONDS = 30  # a cycle is many small reads with the pause the protocol asks for
MIN_INTERVAL_SECONDS = 20


class Sungrow(DeviceIntegration):
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="modbus_rtu",
            shared=True,
            tcp_modes=(
                TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502),
                TcpMode("rtu_over_tcp", "modbus_rtu", True, "mode.rtu_over_tcp", 502),
            ),
        ),
        ("connection", "address", "test", "name"),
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
