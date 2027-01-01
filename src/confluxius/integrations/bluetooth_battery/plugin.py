"""Device plugin for batteries that tell their state over Bluetooth.

Everything the plugin knows about a battery comes from its profile; the platform reads with the
adapter `ble_bms`. The wizard searches for the batteries and takes the profile from the name a
battery sends. It reads, it never writes."""

from __future__ import annotations

from typing import ClassVar

from confluxius.plugin_api import (
    Attachment,
    Field,
    ProfileDevice,
    Recognized,
    Setup,
    interval_field,
)

# the start of the Bluetooth name -> manufacturer and model, profile
_MODELS = {
    "P-24100BNN160-": Recognized("Power Queen P-24100BNN160", "power_queen_p24100bnn160"),
    "HY24314B-": Recognized("Hysincere HY24314B", "hysincere_hy24314b"),
}


def recognize(name: str) -> Recognized | None:
    """The battery behind a Bluetooth name; None for any other device."""
    return next((found for start, found in _MODELS.items() if name.startswith(start)), None)


class BluetoothBattery(ProfileDevice):
    wizard = Setup(
        Attachment(kinds=("bluetooth",), adapter="ble_bms", shared=True),
        ("connection", "detect", "test", "name"),
        recognize=recognize,
    )
    # one radio reads all batteries in turn, and an app can connect only between two readings
    settings_schema: ClassVar[Field] = Field(
        kind="object",
        fields={"interval_seconds": interval_field(minimum=30, maximum=86400, default=120)},
    )
