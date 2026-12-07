"""Write small plugin directories for tests."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from confluxius.plugin_api.manifest import PLATFORMS

_BASES = {
    "protocol": "ProtocolAdapter",
    "device": "DeviceIntegration",
    "service": "ServiceIntegration",
    "export": "ExportIntegration",
}

_DISCOVER = """
    async def discover(self):
        return Discovery(device_key="key", name="Device")
"""

_CLIENT = """
    def client(self, adapter, link):
        return link
"""


def make_plugin(
    root: Path,
    plugin_id: str,
    kind: str = "service",
    *,
    body: str = "",
    manifest_changes: dict | None = None,
    locales: dict | None = None,
    class_kind: str | None = None,
) -> Path:
    """Create root/<plugin_id> with manifest, package, plugin module and English texts.

    `body` is placed before the class `Plugin`; `class_kind` sets the kind of that class
    independently of the manifest.
    """
    directory = root / plugin_id
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": plugin_id,
        "version": "1.0.0",
        "kind": kind,
        "entry": "plugin:Plugin",
        "api": ">=0.29,<0.30",
        "platforms": list(PLATFORMS),
        **(manifest_changes or {}),
    }
    (directory / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    (directory / "__init__.py").write_text("", encoding="utf-8")
    texts = locales or {"name": plugin_id.capitalize(), "description": f"The {plugin_id} plugin"}
    (directory / "locales").mkdir(exist_ok=True)
    (directory / "locales" / "en.json").write_text(json.dumps(texts), encoding="utf-8")
    base = _BASES[class_kind or kind]
    source = (
        body
        + f"\nfrom confluxius.plugin_api import {base}, Discovery\n\n\nclass Plugin({base}):\n"
        + "    async def setup(self, context):\n        return None\n"
        + (_DISCOVER if base == "DeviceIntegration" else "")
        + (_CLIENT if base == "ProtocolAdapter" else "")
    )
    (directory / "plugin.py").write_text(source, encoding="utf-8")
    return directory
