"""Device plugin for Growatt inverters over Modbus (RS485, Modbus TCP, or RTU over TCP).

Everything the plugin knows about a device comes from its profile (one profile per family of
inverters); the plugin only names the device and offers the ways of connecting."""

from dataclasses import replace

from confluxius.plugin_api import (
    MODBUS_TCP,
    RTU_OVER_TCP,
    Attachment,
    Discovery,
    Field,
    ProfileDevice,
    ReadGroup,
    Setup,
    interval_field,
)

# a cycle is two requests with 0.85 s pause and about 100 registers at 9600 baud, near 2 s;
# a shorter interval would keep a shared RS485 bus busy for the other devices
MIN_INTERVAL_SECONDS = 5
# a point that may be written (the power limit) is a setting: it is read once a minute in a group
# of its own, so it does not lengthen the cycle; a write reads it fresh anyway
SETTING_INTERVAL_SECONDS = 60


class Growatt(ProfileDevice):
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
        kind="object", fields={"interval_seconds": interval_field(minimum=MIN_INTERVAL_SECONDS)}
    )

    async def discover(self) -> Discovery:
        found = await super().discover()
        written = frozenset(point.point for point in found.write_points)
        groups = _settings_apart(found.read_groups, written, self.interval_seconds)
        return replace(found, read_groups=groups)


def _settings_apart(
    groups: tuple[ReadGroup, ...], written: frozenset[str], interval: float
) -> tuple[ReadGroup, ...]:
    """The write points out of each group into a group `settings`, read once a minute (or with the
    cycle, if that is slower)."""
    out: list[ReadGroup] = []
    settings: list[str] = []
    for group in groups:
        kept = tuple(point for point in group.points if point not in written)
        settings += [point for point in group.points if point in written]
        if kept:
            out.append(replace(group, points=kept))
    if settings:
        slow = max(interval, SETTING_INTERVAL_SECONDS)
        out.append(ReadGroup(name="settings", points=tuple(settings), interval_seconds=slow))
    return tuple(out)
