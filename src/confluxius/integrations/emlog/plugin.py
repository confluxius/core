"""Device plugin for the Emlog data logger (Electronic Meter Log) over its HTTP interface.

Everything the plugin knows about a meter comes from its profile (one profile per meter number
of the logger: 1 to 3); the platform reads the JSON export with one GET per cycle. The plugin
only names the device and offers the way of connecting. It reads, it never writes."""

from confluxius.plugin_api import (
    Attachment,
    Field,
    ProfileDevice,
    Setup,
    interval_field,
)


class Emlog(ProfileDevice):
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
        kind="object", fields={"interval_seconds": interval_field(minimum=5, default=20)}
    )
