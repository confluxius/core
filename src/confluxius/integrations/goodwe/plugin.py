"""Device plugin for GoodWe inverters over Modbus (RS485 or a network serial converter), read only.

Everything the plugin knows about a device comes from its profile (one for the inverters without a
battery, one for the hybrids); the plugin only names the device and offers the ways of connecting."""

from confluxius.plugin_api import (
    MODBUS_TCP,
    RTU_OVER_TCP,
    Attachment,
    Field,
    ProfileDevice,
    Setup,
    interval_field,
)

INTERVAL_SECONDS = 10
MIN_INTERVAL_SECONDS = 5


class GoodWe(ProfileDevice):
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="modbus_rtu",
            shared=True,
            tcp_modes=(MODBUS_TCP, RTU_OVER_TCP),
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
