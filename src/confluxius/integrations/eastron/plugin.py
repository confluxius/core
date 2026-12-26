"""Device plugin for Eastron SDM energy meters over Modbus (RS485, Modbus TCP, or RTU over TCP).

Everything the plugin knows about a meter comes from its profile (one profile per model); the
plugin only names the device and offers the ways of connecting. It reads, it never writes."""

from confluxius.plugin_api import (
    MODBUS_TCP,
    RTU_OVER_TCP,
    Attachment,
    ProfileDevice,
    Setup,
)


class Eastron(ProfileDevice):
    # not every model has a documented serial number: the instance stays the key of the device

    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="modbus_rtu",
            shared=True,
            tcp_modes=(MODBUS_TCP, RTU_OVER_TCP),
        ),
        ("profile", "connection", "address", "test", "name"),
    )
