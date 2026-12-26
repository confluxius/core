"""Base class for device plugins whose device comes entirely from its profile (since 0.33.2)."""

from __future__ import annotations

from typing import ClassVar

from confluxius.plugin_api.contracts import DeviceIntegration, Discovery, PluginContext
from confluxius.plugin_api.discovery import discovery_from_profile
from confluxius.plugin_api.schema import Field

INTERVAL = "interval_seconds"


def interval_field(
    *, minimum: float = 1, maximum: float = 86400, default: float | None = 10
) -> Field:
    """The setting `interval_seconds`: how often a device is read. The plugin brings the texts
    `settings.interval_seconds.label` and `.help` in its language files."""
    return Field(
        kind="number",
        minimum=minimum,
        maximum=maximum,
        default=default,
        label_key="settings.interval_seconds.label",
        help_key="settings.interval_seconds.help",
    )


class ProfileDevice(DeviceIntegration):
    """One device per instance, described by the chosen profile and variant.

    The instance is the stable key of the device: it has exactly one address on its connection,
    and a serial number is either not readable or read later, as part of the identity. A plugin
    adds its `wizard` and, for other limits, its own `settings_schema` with an `interval_field`;
    one that needs more replaces `discover` and changes what `super().discover()` returns."""

    settings_schema: ClassVar[Field] = Field(kind="object", fields={INTERVAL: interval_field()})

    async def setup(self, context: PluginContext) -> None:
        self.context = context

    @property
    def interval_seconds(self) -> float:
        """The configured interval, else the default of the settings schema."""
        default = self.settings_schema.fields[INTERVAL].default
        return float(self.context.settings.get(INTERVAL, default))

    async def discover(self) -> Discovery:
        """The device of the profile; without a profile or variant one that is not read."""
        key = self.context.instance_id
        profile, variant = self.context.profile, self.context.variant
        if profile is None or variant is None:
            return Discovery(device_key=key, name=key)
        return discovery_from_profile(
            profile, variant, device_key=key, interval_seconds=self.interval_seconds
        )
