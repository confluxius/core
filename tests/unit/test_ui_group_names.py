"""The device list groups by plugin. Without a name for the group the user reads the plugin id."""

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
MANIFESTS = sorted((ROOT / "src" / "confluxius" / "integrations").glob("*/manifest.yaml"))


def with_devices():
    for path in MANIFESTS:
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        if manifest["kind"] in ("device", "service"):
            yield manifest["id"]


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_bundled_plugin_with_devices_has_a_group_name(language):
    path = ROOT / "ui" / "src" / "locales" / f"{language}.json"
    texts = json.loads(path.read_text(encoding="utf-8"))
    plugins = list(with_devices())
    assert plugins, "no manifests found"
    assert [p for p in plugins if not texts.get(f"devices.group.{p}")] == []
