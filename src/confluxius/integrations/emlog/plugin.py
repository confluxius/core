"""Device plugin for the Emlog data logger (Electronic Meter Log) over its HTTP interface.

Everything the plugin knows about a meter comes from its profile (one profile per meter number
of the logger: 1 to 3); the platform reads the JSON export with one GET per cycle. The plugin
only names the device and offers the way of connecting. It reads, it never writes."""

from confluxius.plugin_api import (
    Attachment,
    DeviceIntegration,
    Discovery,
    Field,
    PluginContext,
    Setup,
    discovery_from_profile,
)


class Emlog(DeviceIntegration):
    wizard = Setup(
        Attachment(
            kinds=("network",),
            adapter="http",
            default_port=80,
            tls="optional",
            auth=True,
            shared=True,
        ),
        ("profile", "connection", "test", "name"),
    )

    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": Field(
                kind="number",
                minimum=5,
                maximum=86400,
                default=20,
                label_key="settings.interval_seconds.label",
                help_key="settings.interval_seconds.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context

    async def discover(self) -> Discovery:
        # one meter of one logger per instance: the instance is the stable key of the device
        key = self.context.instance_id
        profile, variant = self.context.profile, self.context.variant
        if profile is None or variant is None:
            return Discovery(device_key=key, name=key)
        return discovery_from_profile(
            profile,
            variant,
            device_key=key,
            interval_seconds=float(self.context.settings.get("interval_seconds", 20)),
        )
