"""The setup forms of the plugins, as the device wizard shows them."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from confluxius.i18n import Translator
from confluxius.plugin_api import ExportIntegration, PluginKind
from confluxius.plugin_api.schema import Field
from confluxius.plugin_api.setup import check_setup
from confluxius.plugins.discovery import Candidate

log = logging.getLogger(__name__)


def checks_target(cls: type) -> bool:
    """Whether an export plugin replaced the connection test of `ExportIntegration`."""
    own = getattr(cls.check_target, "__func__", None)
    return own is not ExportIntegration.check_target.__func__


class SetupForms:
    def __init__(self, candidates: Callable[[], list[Candidate]], translator: Translator) -> None:
        self._candidates = candidates
        self._translator = translator
        self._reported: set[str] = set()  # faulty declarations already logged

    def plugins(self, language: str, kind: str = "") -> list[dict[str, Any]]:
        """The forms of the plugins the wizard offers: devices and services, or with
        `kind="export"` the export targets, which have a page of their own."""
        wanted = (
            (PluginKind.EXPORT.value,)
            if kind == PluginKind.EXPORT.value
            else (PluginKind.DEVICE.value, PluginKind.SERVICE.value)
        )
        found = []
        for candidate in self._candidates():
            manifest = candidate.manifest
            cls = candidate.plugin_class
            if (
                manifest is None
                or cls is None
                or not candidate.accepted
                or manifest.kind not in wanted
            ):
                continue
            wizard = self._offered(manifest.id, cls, len(candidate.profiles))
            if wizard is None:
                continue
            namespace = f"plugin.{manifest.id}"
            steps = self._form_steps(cls, namespace, language)
            found.append(
                {
                    "id": manifest.id,
                    "kind": manifest.kind,
                    "category": manifest.category,
                    "description": self._text(namespace, manifest.description_key, language),
                    "setup": self._setup(wizard, namespace, language),
                    "name": self._text(namespace, manifest.name_key, language),
                    "form": steps,
                    "suggested_roles": dict(getattr(cls, "suggested_roles", {})),
                    "profiles": [
                        self._profile_shown(profile, namespace, language)
                        for profile in candidate.profiles
                    ],
                }
            )
        return sorted(found, key=lambda item: item["id"])

    def _offered(self, plugin_id: str, cls: type, profile_count: int) -> Any:
        """The setup declaration of a plugin the wizard offers; None for one it does not offer
        (none declared, or one with problems, which are logged once)."""
        wizard = getattr(cls, "wizard", None)
        if wizard is None:
            return None  # not offered in the wizard
        problems = check_setup(wizard, getattr(cls, "form", None), cls.kind, profile_count)
        if not problems and "server" in wizard.attachment.kinds and not checks_target(cls):
            problems = ["a server attachment needs check_target"]
        if not problems:
            return wizard
        if plugin_id not in self._reported:
            self._reported.add(plugin_id)
            log.warning(
                "plugin %s is not offered in the wizard: %s",
                plugin_id,
                "; ".join(problems),
            )
        return None

    def _form_steps(self, cls: type, namespace: str, language: str) -> list[dict[str, Any]]:
        """The steps of the plugin's own form with their texts and known fields."""
        schema = cls.settings_schema
        form = getattr(cls, "form", None)
        steps = []
        if form is not None:
            for step in form.steps:
                steps.append(
                    {
                        "key": step.key,
                        "title": self._text(namespace, step.title_key, language),
                        "fields": [
                            self._field(name, schema.fields[name], namespace, language)
                            for name in step.fields
                            if name in schema.fields
                        ],
                    }
                )
        return steps

    def _setup(self, wizard, namespace: str, language: str) -> dict[str, Any]:
        attachment = wizard.attachment
        group = attachment.multicast
        return {
            "attachment": {
                **(
                    {"multicast": {"group": group.group, "port": group.port}}
                    if group is not None
                    else {}
                ),
                "kinds": list(attachment.kinds),
                "adapter": attachment.adapter,
                "defaults": dict(attachment.defaults),
                "shared": attachment.shared,
                "default_port": attachment.default_port,
                "tls": attachment.tls,
                "auth": attachment.auth,
                "tcp_modes": [
                    {
                        "key": mode.key,
                        "adapter": mode.adapter,
                        "serial_bus": mode.serial_bus,
                        "label": self._text(namespace, mode.label_key, language),
                        "default_port": mode.default_port,
                    }
                    for mode in attachment.tcp_modes
                ],
                "presets": [
                    {
                        "key": preset.key,
                        "label": self._text(namespace, preset.label_key, language),
                        "host": preset.host,
                        "port": preset.port,
                        "tls": preset.tls,
                    }
                    for preset in attachment.presets
                ],
            },
            "steps": list(wizard.steps),
        }

    @staticmethod
    def _profile(profile) -> dict[str, Any]:
        return {
            "key": profile.key,
            "manufacturer": profile.manufacturer,
            "model": profile.model,
            "verification": profile.verification.value,
            # a device that produces solar power (an inverter) may be silent at night
            "produces_pv": any(
                point.entity is not None and point.entity.role == "pv_production"
                for point in profile.points.values()
            ),
            "variants": [
                {"name": name, "defaults": dict(variant.setup.defaults)}
                for name, variant in profile.variants.items()
            ],
        }

    def _profile_shown(self, profile, namespace: str, language: str) -> dict[str, Any]:
        """A profile as the wizard lists it: its data and the texts of the plugin for it
        (`profile.<key>.name|hint|group`). Without a name it is called by manufacturer and model;
        a missing hint or group is empty."""
        shown = self._profile(profile)

        def text(part: str) -> str:
            key = f"profile.{profile.key}.{part}"
            found = self._text(namespace, key, language)
            return "" if found == f"{namespace}.{key}" else found  # a missing text is its key

        shown["title"] = text("name") or f"{profile.manufacturer} {profile.model}"
        shown["hint"] = text("hint")
        shown["group"] = text("group")
        return shown

    def _text(self, namespace: str, key: str, language: str) -> str:
        if not key:
            return ""
        return self._translator.translate(f"{namespace}.{key}", language)

    def _field(self, name: str, spec: Field, namespace: str, language: str) -> dict[str, Any]:
        shown: dict[str, Any] = {
            "name": name,
            "kind": spec.kind,
            "required": spec.required,
            "default": spec.default,
            "minimum": spec.minimum,
            "maximum": spec.maximum,
            "choices": list(spec.choices),
            "choice_labels": {
                value: self._text(namespace, key, language)
                for value, key in spec.option_keys.items()
            },
            "label": self._text(namespace, spec.label_key, language),
            "help": self._text(namespace, spec.help_key, language),
            "secret": spec.secret,
            "visible_when": None if spec.visible_when is None else dict(spec.visible_when),
        }
        if spec.kind == "object":
            shown["fields"] = [
                self._field(n, f, namespace, language) for n, f in spec.fields.items()
            ]
        if spec.kind == "list" and spec.item is not None:
            shown["item"] = self._field("item", spec.item, namespace, language)
        return shown
