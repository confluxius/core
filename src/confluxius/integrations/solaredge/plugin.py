"""Device plugin for SolarEdge inverters over Modbus (network or RS485), read only.

Everything the plugin knows about a device comes from its profile (with or without a battery); the plugin
only names the device and offers the ways of connecting."""

from confluxius.plugin_api import (
    RTU_OVER_TCP,
    Attachment,
    Field,
    ProfileDevice,
    Setup,
    TcpMode,
    interval_field,
)

INTERVAL_SECONDS = 15
MIN_INTERVAL_SECONDS = 10


class SolarEdge(ProfileDevice):
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="modbus_rtu",
            shared=True,
            tcp_modes=(
                TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 1502),
                RTU_OVER_TCP,
            ),
        ),
        ("profile", "connection", "address", "test", "name"),
    )

    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": interval_field(
                minimum=MIN_INTERVAL_SECONDS, default=INTERVAL_SECONDS
            )
        },
    )
