"""Device plugin for Carlo Gavazzi energy meters over Modbus TCP (read only).

Everything the plugin knows about a meter comes from its profile (one profile per model); the
plugin only names the device and offers the way of connecting. The EM24 E1 speaks Modbus TCP at
its own Ethernet port, so there is only the network."""

from confluxius.plugin_api import (
    MODBUS_TCP,
    Attachment,
    ProfileDevice,
    Setup,
)


class CarloGavazzi(ProfileDevice):
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            adapter="modbus_tcp",
            tcp_modes=(MODBUS_TCP,),
        ),
        ("connection", "address", "test", "name"),
    )
