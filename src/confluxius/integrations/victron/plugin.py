"""Device plugin for Victron systems over the Modbus TCP server of a GX device (read only).

A GX (Cerbo GX, Venus GX, CCGX) is the gateway to the Victron devices behind it. Each of its
services (the system, a solar charger, a battery monitor) answers under its own unit ID, so each is
a device of its own with its own profile; several devices share the one connection to the GX."""

from collections.abc import Sequence

from confluxius.plugin_api import (
    Attachment,
    DeviceIntegration,
    Discovery,
    EntityDescription,
    Field,
    PluginContext,
    Setup,
    TcpMode,
    discovery_from_profile,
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


class Victron(DeviceIntegration):
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            adapter="modbus_tcp",
            shared=True,
            tcp_modes=(TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502),),
        ),
        ("profile", "connection", "address", "test", "name"),
    )

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        points = {entity.point for entity in entities}
        return tuple(point for point in _SHOWN if point in points)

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
        # The instance is the stable key of the device: only the system service has a serial
        # number (the MAC address of the GX), and it is the same for every service of one GX.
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
