"""Device plugin for Victron systems over the Modbus TCP server of a GX device (read only).

A GX (Cerbo GX, Venus GX, CCGX) is the gateway to the Victron devices behind it. Each of its
services (the system, a solar charger, a battery monitor) answers under its own unit ID, so each is
a device of its own with its own profile; several devices share the one connection to the GX."""

from collections.abc import Sequence

from confluxius.plugin_api import (
    MODBUS_TCP,
    Attachment,
    EntityDescription,
    ProfileDevice,
    Setup,
)

# What the device list shows by default, in this order; each service has only its own points:
# the system its sums, the solar charger its yield, the battery monitor its state of charge.
_SHOWN = (
    "pv_dc_power",
    "battery_power",
    "battery_soc",
    "grid_l1",
    "consumption_l1",
    "pv_power",
    "charge_state",
    "yield_today",
    "soc",
    "current",
    "voltage",
)


class Victron(ProfileDevice):
    # The instance stays the key of the device: only the system service has a serial number (the
    # MAC address of the GX), and it is the same for every service of one GX.
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            adapter="modbus_tcp",
            shared=True,
            tcp_modes=(MODBUS_TCP,),
        ),
        ("profile", "connection", "address", "test", "name"),
    )

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        points = {entity.point for entity in entities}
        return tuple(point for point in _SHOWN if point in points)
