"""A problem found while discovering, checking or loading one plugin."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from confluxius.i18n import Translator


@dataclass(frozen=True, slots=True)
class PluginProblem:
    plugin: str
    code: str
    params: Mapping[str, object] = field(default_factory=dict)

    @property
    def message_key(self) -> str:
        return f"core.plugin.error.{self.code}"

    @property
    def hint_key(self) -> str:
        return f"core.plugin.hint.{self.code}"

    def render(self, translator: Translator, language: str) -> str:
        message = translator.translate(self.message_key, language, **self.params)
        hint = translator.translate(self.hint_key, language, **self.params)
        return f"{self.plugin}: {message} {hint}"


# a plugin raises these as PluginError in setup(): the instance fails at once (no retries),
# with the code and its params as the problem, because only a changed configuration helps
CONFIGURATION_CODES = (
    "status_topic_required",
    "location_required",
    "appid_required",
    "invalid_settings",
    "profile_unconfirmed",  # an unverified profile that nobody confirmed at this device
)

PROBLEM_CODES = (
    "manifest_unreadable",
    "manifest_invalid",
    "duplicate_plugin",
    "api_incompatible",
    "python_incompatible",
    "platform_unsupported",
    "adapter_missing",
    "dependency_missing",
    "dependency_conflict",
    "entry_failed",
    "wrong_kind",
    "unknown_plugin",
    "cpu_intensive",
    "profile_invalid",
    "setup_timeout",
    "setup_failed",
    "crashed",
    "retries_exhausted",
    *CONFIGURATION_CODES,
)
