"""Plugin manifest: what a plugin declares about itself, readable without running its code."""

from __future__ import annotations

from dataclasses import dataclass

from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.schema import Field
from confluxius.plugin_api.vocabulary import EntityType

PLATFORMS = ("linux-armv7", "linux-aarch64", "linux-x86_64")
# Windows is no longer supported (0.33.1): a manifest may still name these, they are left out
RETIRED_PLATFORMS = ("windows-x86", "windows-x86_64")
PLUGIN_ID = r"[a-z][a-z0-9_]{0,63}"
CATEGORIES = ("inverter", "meter", "switch", "service")


def _text_list() -> Field:
    return Field(kind="list", item=Field(kind="string"))


MANIFEST_SCHEMA = Field(
    kind="object",
    fields={
        "id": Field(kind="string", required=True, pattern=PLUGIN_ID),
        "version": Field(kind="string", required=True),
        "kind": Field(kind="choice", required=True, choices=tuple(k.value for k in PluginKind)),
        "entry": Field(kind="string", required=True),
        "api": Field(kind="string", required=True),
        "platforms": Field(
            kind="list",
            required=True,
            item=Field(kind="choice", choices=PLATFORMS + RETIRED_PLATFORMS),
        ),
        "name_key": Field(kind="string", default="name"),
        "description_key": Field(kind="string", default="description"),
        "category": Field(kind="choice", choices=CATEGORIES),
        "python": Field(kind="string", default=">=3.11"),
        "requires": _text_list(),
        "adapters": _text_list(),
        "provides_adapters": _text_list(),
        "cpu_intensive": Field(kind="boolean", default=False),
        "entity_types": Field(
            kind="list", item=Field(kind="choice", choices=tuple(t.value for t in EntityType))
        ),
        "controls": _text_list(),
        "reads_values": Field(kind="boolean", default=False),
        "reads_history": Field(kind="boolean", default=False),
    },
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Manifest:
    id: str
    version: str
    kind: PluginKind
    entry: str  # "<module>:<Class>", module relative to the plugin package
    api: str  # specifier, e.g. ">=0.2,<0.3"
    platforms: tuple[str, ...]  # subset of PLATFORMS, not empty
    name_key: str = "name"
    description_key: str = "description"
    category: str = ""  # one of CATEGORIES: the section of the setup wizard; empty: "other"
    python: str = ">=3.11"
    requires: tuple[str, ...] = ()  # PEP 508 requirements
    adapters: tuple[str, ...] = ()  # protocol adapters this plugin needs
    provides_adapters: tuple[str, ...] = ()  # protocol plugins only
    cpu_intensive: bool = False
    entity_types: tuple[EntityType, ...] = ()
    controls: tuple[str, ...] = ()  # capability keys it can offer
    reads_values: bool = False  # may watch selected values of other devices (`watch_sources`)
    reads_history: bool = False  # an export that sends from the history (`history_feed`)
