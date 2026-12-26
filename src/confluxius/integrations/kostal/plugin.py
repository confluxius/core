"""Device plugin for Kostal devices over Modbus TCP (read only).

Everything the plugin knows about a device comes from its profile: one per byte order of the PIKO
IQ and PLENTICORE, one for the PIKO CI, one for the Smart Energy Meter. The profile also names
the TCP port, which differs between inverters and meter."""

from confluxius.plugin_api import (
    MODBUS_TCP,
    Attachment,
    Field,
    ProfileDevice,
    Setup,
    interval_field,
)

INTERVAL_SECONDS = 10
MIN_INTERVAL_SECONDS = 5


class Kostal(ProfileDevice):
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
