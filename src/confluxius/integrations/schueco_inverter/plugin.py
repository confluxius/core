"""Device plugin whose device description comes entirely from its profile (adapter "schueco")."""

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


class SchuecoInverter(DeviceIntegration):
    # the line settings (baud rate, parity ...) come from the variant of the profile
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="schueco",
            shared=True,
            # an RS485 bus behind a network adapter: the frames go through it unchanged
            tcp_modes=(TcpMode("rs485_over_tcp", "schueco", True, "mode.rs485_over_tcp", 8899),),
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
        # The inverters report no serial number, and every instance has exactly one bus
        # address: the instance is the stable key of the device.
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
