"""Device plugin for Peacefair PZEM measuring modules (DC and AC) over Modbus (serial line, Modbus TCP, or RTU over TCP).

Everything the plugin knows about a meter comes from its profile (one profile per model); the
plugin only names the device and offers the ways of connecting. It reads, it never writes."""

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


class Peacefair(DeviceIntegration):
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
        ("profile", "connection", "address", "test", "name"),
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
        # One unit id per instance on its connection: the instance is the stable key of the
        # device (the modules report neither model nor serial number).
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
