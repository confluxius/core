"""Test device plugin: a profile with write points and nothing else (tests only, never shipped)."""

from confluxius.plugin_api import (
    DeviceIntegration,
    Discovery,
    PluginContext,
    discovery_from_profile,
)


class WriteTest(DeviceIntegration):
    async def setup(self, context: PluginContext) -> None:
        self.context = context

    async def discover(self) -> Discovery:
        key = self.context.instance_id
        profile, variant = self.context.profile, self.context.variant
        if profile is None or variant is None:
            return Discovery(device_key=key, name=key)
        return discovery_from_profile(profile, variant, device_key=key, interval_seconds=1.0)
