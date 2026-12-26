"""Device plugin for the Voltronic inverters with the protocol PI30 (MPP Solar, Axpert, PIP ...).

Everything the plugin knows about a device comes from its profile; the platform reads with the
adapter `pi30`. The only work of the plugin: the read groups by command (the ratings change
rarely, the energy counter slowly) and the summary of the warning bits. It reads, it never
writes."""

from collections.abc import Mapping
from dataclasses import replace
from typing import ClassVar

from confluxius.plugin_api import (
    Attachment,
    Discovery,
    ProfileDevice,
    ProfileVariant,
    ReadGroup,
    Setup,
    TcpMode,
    Value,
)

MAIN = "main"
PV2 = "pv2"
# command -> (read group, interval in seconds); every other command is read in `main`. QPIGS2 is
# optional (a device may stay silent on it): in its own group a timeout there cannot end the
# run of `main`, whose values (mode, fault_active ...) every device has.
RARE_COMMANDS = {
    "QET": ("energy", 300.0),
    "QPIRI": ("ratings", 3600.0),
    "QPIGS2": (PV2, 0.0),  # the interval is that of `main`, see split_groups
}
WARNING_BITS = "warnings_raw"
FAULT_POINT = "fault_active"
# Characters of the QPIWS answer that all four PI30 documents (base b(n) = char n-1; HS/MS,
# PIP-GK/MK and MAX a(n) = char n) mark "Fault" with the same meaning: 1 inverter fault,
# 2 bus over, 3 bus under, 4 bus soft fail, 7 inverter voltage too low, 8 inverter voltage too
# high, 18 inverter over current, 19 inverter soft fail, 20 self test fail, 21 OP DC voltage
# over, 23 current sensor fail. Left out: 0 (reserved or PV loss, set every night), 6 OPVShort
# (a warning in base and HS/MS), 9 to 11 and 16 ("compile with a1"), 22 battery open (no class
# in MAX), 24 battery short (reserved in MAX) and every warning.
FAULT_CHARS = (1, 2, 3, 4, 7, 8, 18, 19, 20, 21, 23)


def split_groups(
    group: ReadGroup, variant: ProfileVariant, interval: float
) -> tuple[ReadGroup, ...]:
    """The points of `group` in one read group per interval: `main` and `pv2` at `interval`, the
    rare commands at theirs. Groups without points are left out."""
    by_group: dict[str, list[str]] = {}
    for point in group.points:
        command = variant.points.get(point, {}).get("command")
        name = RARE_COMMANDS.get(command, (MAIN, interval))[0]
        by_group.setdefault(name, []).append(point)
        if point == FAULT_POINT and WARNING_BITS in variant.points:
            # the helper fault_active is computed from: read along, never published
            by_group[name].append(WARNING_BITS)
    intervals = dict(RARE_COMMANDS.values()) | {MAIN: interval, PV2: interval}
    return tuple(
        ReadGroup(name=name, points=tuple(points), interval_seconds=intervals[name])
        for name, points in by_group.items()
    )


class MppSolar(ProfileDevice):
    # The instance stays the key of the device: one device per line, and its serial number is not
    # sure to be readable at the start.

    # role suggestions for the wizard (point -> role), no roles ab Werk. Only the profile `pi30`
    # has these points: the Revo has no signed battery power (its `battery_charge_power` gets no
    # role), and the output power is no role of the balance.
    suggested_roles: ClassVar[Mapping[str, str]] = {
        "pv1_power": "pv_production",
        "battery_power": "battery_power",
    }

    # the line settings (2400 baud 8N1) come from the variant of the profile
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="pi30",
            # a serial network adapter passes the frames through unchanged
            tcp_modes=(TcpMode("serial_over_tcp", "pi30", True, "mode.serial_over_tcp", 8899),),
        ),
        # two profiles (pi30, pi30_revo): the wizard asks which one before the connection
        ("profile", "connection", "test", "name"),
    )

    async def discover(self) -> Discovery:
        found = await super().discover()
        variant, interval = self.context.variant, self.interval_seconds
        if variant is None:
            return found
        groups = tuple(
            split for group in found.read_groups for split in split_groups(group, variant, interval)
        )
        return replace(found, read_groups=groups)

    def postprocess(self, point: str, values: Mapping[str, Value]) -> Value:
        """`fault_active`: True when one of the fault characters of the QPIWS answer is "1",
        else False (a character beyond the end counts as not set). No value without the bits
        and for any other point (the point is then unavailable)."""
        bits = values.get(WARNING_BITS)
        if point != FAULT_POINT or not isinstance(bits, str):
            return None
        return any(bits[i : i + 1] == "1" for i in FAULT_CHARS)
