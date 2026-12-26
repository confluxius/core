"""Device plugin whose device description comes entirely from its profile (adapter "schueco")."""

from confluxius.plugin_api import (
    Attachment,
    ProfileDevice,
    Setup,
    TcpMode,
)


class SchuecoInverter(ProfileDevice):
    # the inverters report no serial number: the instance stays the key of the device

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
