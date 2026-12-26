"""Device plugin for SMA inverters over Modbus TCP (read only).

Everything the plugin knows about a device comes from its profile (one profile per family); the
plugin only names the device and offers the way of connecting. The RS485 port of these devices
does not speak Modbus, so there is only the network."""

from confluxius.plugin_api import (
    MODBUS_TCP,
    Attachment,
    Field,
    ProfileDevice,
    Setup,
    interval_field,
)

INTERVAL_SECONDS = 30  # a cycle is several small reads with a pause between them
MIN_INTERVAL_SECONDS = 20  # a cycle takes about 12 s; shorter intervals only lose due times


class SMA(ProfileDevice):
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            adapter="modbus_tcp",
            tcp_modes=(MODBUS_TCP,),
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
