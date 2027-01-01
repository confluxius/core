"""What the platform asks about a plugin by its id: its settings, and how it is connected."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from confluxius.integration_connections import ExportAttachment
from confluxius.plugin_api import PluginKind
from confluxius.plugin_api.manifest import Manifest
from confluxius.plugin_api.schema import Field
from confluxius.plugins.discovery import Candidate

if TYPE_CHECKING:
    from confluxius.plugins.host import PluginHost


class PluginFacts:
    def __init__(self, host: Callable[[], PluginHost | None]) -> None:
        self._host = host  # None while there is no plugin host

    def _named(self, plugin_id: str) -> list[tuple[Candidate, Manifest]]:
        """The candidates with this id; the first one is the one the host runs."""
        host = self._host()
        return [
            (candidate, candidate.manifest)
            for candidate in (() if host is None else host.candidates())
            if candidate.manifest is not None and candidate.manifest.id == plugin_id
        ]

    def manifest(self, plugin_id: str) -> Manifest | None:
        return next((manifest for _, manifest in self._named(plugin_id)), None)

    def settings_schema(self, plugin_id: str) -> Field | None:
        """The settings schema of a plugin. `None` if it cannot be told (no host, unknown plugin):
        the caller must then not change any setting."""
        found = next((candidate for candidate, _ in self._named(plugin_id)), None)
        if found is None or found.plugin_class is None:
            return None
        return found.plugin_class.settings_schema

    def secret_settings(self, plugin_id: str) -> tuple[str, ...] | None:
        """The settings of a plugin that hold a secret (its schema says so). `None` if the schema
        cannot be told (no host, unknown plugin): the caller must then not keep any setting."""
        schema = self.settings_schema(plugin_id)
        if schema is None:
            return None
        return tuple(name for name, spec in schema.fields.items() if spec.secret)

    def is_export(self, plugin_id: str) -> bool:
        """Whether the plugin with this id is an export target."""
        return any(manifest.kind == PluginKind.EXPORT for _, manifest in self._named(plugin_id))

    def broker_adapter(self, plugin_id: str) -> str | None:
        """ "mqtt" for a plugin whose manifest names that adapter."""
        reads = any("mqtt" in manifest.adapters for _, manifest in self._named(plugin_id))
        return "mqtt" if reads else None

    def multicast_group(self, plugin_id: str) -> tuple[str, int] | None:
        """Group and port of the `multicast` attachment of a device or service plugin."""
        for candidate, _ in self._named(plugin_id):
            wizard = getattr(candidate.plugin_class, "wizard", None)
            declared = None if wizard is None else wizard.attachment.multicast
            if (
                wizard is not None
                and declared is not None
                and "multicast" in wizard.attachment.kinds
            ):
                return declared.group, declared.port
        return None

    def bluetooth_adapter(self, plugin_id: str) -> str | None:
        """The adapter of the `bluetooth` attachment of a device plugin."""
        for candidate, _ in self._named(plugin_id):
            wizard = getattr(candidate.plugin_class, "wizard", None)
            if wizard is not None and "bluetooth" in wizard.attachment.kinds:
                return wizard.attachment.adapter
        return None

    def export_attachment(self, plugin_id: str) -> ExportAttachment | None:
        """How an export target is connected that is set up in the interface: at a broker, or
        at an HTTP server."""
        plugin = next((candidate.plugin_class for candidate, _ in self._named(plugin_id)), None)
        wizard = getattr(plugin, "wizard", None)
        if plugin is None or wizard is None:
            return None
        attachment = wizard.attachment
        if tuple(attachment.kinds) == ("server",):
            return ExportAttachment("server", attachment.adapter, "", attachment.default_port)
        if tuple(attachment.kinds) != ("broker",):
            return None
        topic = plugin.settings_schema.fields["base_topic"].default
        return ExportAttachment("broker", attachment.adapter, str(topic), attachment.default_port)
