"""Device plugin for Sungrow SH hybrid inverters over Modbus (network or RS485), read only.

Everything the plugin knows about a device comes from its profile; the plugin only names the device
and offers the ways of connecting."""

from confluxius.plugin_api import (
    MODBUS_TCP,
    RTU_OVER_TCP,
    Attachment,
    Field,
    ProfileDevice,
    Setup,
    interval_field,
)

INTERVAL_SECONDS = 30  # a cycle is many small reads with the pause the protocol asks for
MIN_INTERVAL_SECONDS = 20


class Sungrow(ProfileDevice):
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="modbus_rtu",
            shared=True,
            tcp_modes=(MODBUS_TCP, RTU_OVER_TCP),
        ),
        ("connection", "address", "test", "name"),
    )

    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": interval_field(
                minimum=MIN_INTERVAL_SECONDS, default=INTERVAL_SECONDS
            )
        },
    )
