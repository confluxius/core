"""Device plugin whose device description comes entirely from its profile."""

import dataclasses

from confluxius.plugin_api import (
    Capability,
    DeviceIntegration,
    Discovery,
    Field,
    PluginContext,
    discovery_from_profile,
)


class ExampleDevice(DeviceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "serial": Field(
                kind="string",
                required=True,
                label_key="settings.serial.label",
                help_key="settings.serial.help",
            ),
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
        profile, variant = self.context.profile, self.context.variant
        serial = str(self.context.settings["serial"])
        if profile is None or variant is None:
            # nothing to read without a chosen profile and variant, and no default is assumed
            return Discovery(device_key=serial, name=serial)
        discovery = discovery_from_profile(
            profile,
            variant,
            device_key=serial,
            interval_seconds=float(self.context.settings.get("interval_seconds", 10)),
        )
        # an unverified profile yields no write points, so neither writes nor capabilities
        limit = profile.write_points().get("charge_limit")
        if limit is None or limit.minimum is None or limit.maximum is None:
            return discovery
        capability = Capability(
            key="charge_power_settable",
            point="charge_limit",
            minimum=limit.minimum,
            maximum=limit.maximum,
        )
        return dataclasses.replace(discovery, capabilities=(capability,))
