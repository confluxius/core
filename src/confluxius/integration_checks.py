"""Why an integration entry must not be saved: its settings, a device at its address, a review by
the plugin. Nothing here saves or starts anything."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import replace
from typing import Any, Protocol

from confluxius import battery_groups
from confluxius.computed_review import Checked, finding_issue
from confluxius.config.secret_store import SECRET
from confluxius.config.validation import ConfigIssue
from confluxius.config_service import Issue, issue_of
from confluxius.connection_addresses import address_key, holder, label
from confluxius.i18n import Translator
from confluxius.integration_connections import IntegrationConnections
from confluxius.integration_secrets import IntegrationSecrets, without_secrets
from confluxius.plugin_api.schema import Field, hidden_fields, validate
from confluxius.plugin_api.schema import Issue as SchemaIssue
from confluxius.version_changes import ChangeResult


def _secret_texts(
    patch: Mapping[str, Any], schema: Field, secret: Collection[str]
) -> dict[str, str] | ChangeResult:
    """The new clear texts of the secret fields in a settings patch, or the refusal of a field
    the plugin does not know or of a secret that is no text."""
    for name in patch:
        if name not in schema.fields:
            return ChangeResult(False, "invalid_parameter", field=f"changes.settings.{name}")
    texts: dict[str, str] = {}
    for name, value in patch.items():
        if name in secret and value is not None:
            if not isinstance(value, str) or not value:  # no reference of one's own either
                return ChangeResult(False, "invalid_parameter", field=f"changes.settings.{name}")
            texts[str(name)] = value
    return texts


def _drop_hidden(
    checkable: Field,
    checked: dict[str, Any],
    merged: dict[str, Any],
    patch: Mapping[str, Any],
    secret: Collection[str],
    replaced: list[str],
) -> None:
    """A stored value of a field that is hidden now leaves the settings (and its secret
    reference goes too, once nothing names it); one the patch sets itself stays."""
    for name in hidden_fields(checkable, checked):
        if patch.get(name) is None and name in merged:
            del merged[name]
            del checked[name]
            if name in secret:
                replaced.append(name)


def _merge_settings(stored: Mapping[str, object], patch: Mapping[str, object]) -> dict[str, object]:
    """The settings after a partial change: a value replaces the stored one, `None` removes the
    key (the default of the plugin applies again), a key the patch does not name stays."""
    merged = dict(stored)
    for key, value in patch.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged


class RunningPlatform(Protocol):
    def running(self, integration_id: str) -> bool:
        """The platform runs this instance (whatever file it was configured in)."""
        ...

    def is_export(self, plugin: str) -> bool: ...


class EntryChecks:
    def __init__(
        self,
        hooks: RunningPlatform,
        *,
        settings: Callable[[], Mapping[str, object]],
        translator: Translator,
        settings_schema: Callable[[str], Field | None],
        reviewer: Callable[[str, str, Mapping, Mapping | None], Checked | None],
        secrets: IntegrationSecrets,
        connections: IntegrationConnections,
        configured: Callable[[], Iterable[Mapping[str, Any]]],
    ) -> None:
        self._hooks = hooks
        self._settings = settings
        self._translator = translator
        self._settings_schema = settings_schema  # plugin id -> its settings schema; None: unknown
        # plugin, instance, new settings, stored ones -> the review; None: nothing to say
        self._reviewer = reviewer
        self._secrets = secrets
        self._connections = connections
        # the entries the platform runs with, from every file: their addresses are taken too
        self._configured = configured

    def issues(self, found: Iterable[ConfigIssue]) -> tuple[Issue, ...]:
        """Findings in the language of the platform."""
        return tuple(self._issue(item) for item in found)

    def typed_settings(self, integration: Mapping[str, object], index: int) -> tuple[Issue, ...]:
        """What the plugin's schema says to the settings of a new entry just as they were typed."""
        schema = self._settings_schema(str(integration.get("plugin", "")))
        assert schema is not None  # the plugin of a server target is loaded
        _, found = validate(schema, integration.get("settings"))
        return self._invalid_settings(found, index)

    def new_entry(
        self, previous: Mapping[str, Any], integration: Mapping[str, object]
    ) -> tuple[Issue, ...]:
        """Why a new entry must not be saved: its settings, else an address in use."""
        issues = self._review_new(previous, integration)
        if issues:
            return issues
        taken = self._address_taken(previous, integration, len(previous.get("integrations", [])))
        return tuple(issue for issue in (taken,) if issue is not None)

    def _review_new(
        self, previous: Mapping[str, Any], integration: Mapping[str, object]
    ) -> tuple[Issue, ...]:
        """Why the settings of a new instance must not be saved. A taken id is left to
        the configuration check: its values would only look used."""
        integration_id = str(integration.get("id"))
        entries = previous.get("integrations", [])
        if any(e.get("id") == integration_id for e in entries) or self._hooks.running(
            integration_id
        ):
            return ()
        settings = integration.get("settings")
        settings = settings if isinstance(settings, Mapping) else {}
        plugin = str(integration.get("plugin", ""))
        if self._hooks.is_export(plugin):
            # a target is set up in the platform only: a wrong setting is named at its field
            # here, not by a failed start or at the status topic nobody typed
            schema = self._settings_schema(plugin)
            if schema is not None:
                secret = self._secrets.settings_of(plugin) or ()
                _, found = validate(*without_secrets(schema, secret, settings))
                if found:
                    return self._invalid_settings(found, len(entries))
                if self._connections.base_topic_reserved(plugin, schema, settings):
                    return self._reserved_base_topic(len(entries))
        return self._review(plugin, integration_id, settings, None, len(entries))

    def _address_taken(
        self, previous: Mapping[str, Any], integration: Mapping[str, Any], index: int
    ) -> Issue | None:
        """A device at a connection and address another device uses already: it would read
        that device a second time. Devices of every file count, the ones of other files too."""
        connection = integration.get("connection")
        if not isinstance(connection, Mapping):
            return None
        saved = list(previous.get("integrations", []))
        ids = {entry.get("id") for entry in saved}
        others = [*saved, *(e for e in self._configured() if e.get("id") not in ids)]
        found = holder(
            others,
            connection.get("resource"),
            connection.get("address"),
            str(integration.get("id")),
        )
        if found is None:
            return None
        path = ("integrations", index, "connection", "address")
        params = {"address": address_key(connection.get("address")), "device": label(found)}
        return self._issue(ConfigIssue("", path, None, "address_taken", params))

    def refused_address(
        self, previous: Mapping[str, Any], entry: Mapping[str, Any], changes: Mapping[str, object]
    ) -> ChangeResult | None:
        """A new address another device at the connection uses. Only a new address can clash:
        a clash the entry has already stays as it was."""
        if "address" not in changes:
            return None
        connection = {**(entry.get("connection") or {}), "address": changes["address"]}
        index = previous["integrations"].index(entry)
        taken = self._address_taken(previous, {**entry, "connection": connection}, index)
        return None if taken is None else ChangeResult(False, "invalid", issues=(taken,))

    def change_settings(
        self,
        entry: Mapping[str, Any],
        index: int,
        patch: object,
        changed: dict[str, Any],
        fresh: dict[str, str],
        replaced: list[str],
    ) -> ChangeResult | None:
        """Merge the partial change `patch` into the settings of `changed`; None, or the refusal.
        A secret field holds a new text (it goes to `fresh`, to be written once everything is
        valid, and `changed` gets a placeholder) or null (the reference goes); the fields a patch
        sets or removes are listed in `replaced`. The result must be valid for the plugin."""
        if not isinstance(patch, Mapping) or not patch:
            return ChangeResult(False, "invalid_parameter", field="changes.settings")
        plugin = str(entry.get("plugin", ""))
        schema = self._settings_schema(plugin)
        secret = self._secrets.settings_of(plugin)
        if schema is None or secret is None:  # a secret could hide among the fields
            return ChangeResult(False, "plugin_unknown")
        texts = _secret_texts(patch, schema, secret)
        if isinstance(texts, ChangeResult):
            return texts
        stored = entry.get("settings")
        merged = _merge_settings(stored if isinstance(stored, Mapping) else {}, patch)
        # A secret counts as a value, whatever it is (a reference, an old clear text, the new
        # text); no value of one is ever looked at or named here, and no rule of its text (a
        # pattern, a length) is checked against a stand-in: only that a required one is there.
        checkable, checked = without_secrets(schema, secret, merged)
        # A stored value of a field that does not apply any more (the user typed a place number,
        # the coordinates are hidden) leaves the settings; a hidden field the patch sets itself
        # stays, and the check refuses it.
        _drop_hidden(checkable, checked, merged, patch, secret, replaced)
        _, found = validate(checkable, checked)
        if found:
            return ChangeResult(False, "invalid", issues=self._invalid_settings(found, index))
        issues = self._review(  # `checked`: never a clear secret
            plugin,
            str(entry.get("id")),
            checked,
            stored if isinstance(stored, Mapping) else {},
            index,
        )
        if issues:
            return ChangeResult(False, "invalid", issues=issues)
        changed["settings"] = {k: ({SECRET: ""} if k in texts else v) for k, v in merged.items()}
        fresh.update(texts)
        replaced.extend(str(name) for name in patch if name in secret and name not in replaced)
        return None

    def _review(
        self,
        plugin: str,
        integration_id: str,
        settings: Mapping[str, object],
        stored: Mapping[str, object] | None,
        index: int,
    ) -> tuple[Issue, ...]:
        """The errors a review of the settings finds; hints are no reason to refuse. Only
        a change through the platform is reviewed, never a configuration file."""
        if plugin == "mqtt_device":
            return self._duplicate_keys(settings, index)
        if plugin == battery_groups.PLUGIN:
            return self._group(settings, index)
        checked = self._reviewer(plugin, integration_id, settings, stored)
        if checked is None:
            return ()
        if checked.schema:
            return self._invalid_settings(checked.schema, index)
        language = self._language()
        prefix = ("integrations", index, "settings")
        return tuple(
            finding_issue(finding, prefix, language, self._translator) for finding in checked.errors
        )

    def _group(self, settings: Mapping[str, object], index: int) -> tuple[Issue, ...]:
        schema = self._settings_schema(battery_groups.PLUGIN)
        if schema is None:  # the plugin is not loaded: the start says so
            return ()
        _, wrong = validate(schema, dict(settings))
        if wrong:
            return self._invalid_settings(wrong, index)
        prefix = ("integrations", index, "settings")
        found = battery_groups.group_issues(settings)
        return self.issues(replace(issue, path=(*prefix, *issue.path)) for issue in found)

    def _duplicate_keys(self, settings: Mapping[str, object], index: int) -> tuple[Issue, ...]:
        """The schema cannot say that the keys of a list differ; the plugin would only
        refuse them at its start, after the change is saved."""
        values = settings.get("values")
        entries = values if isinstance(values, list) else []
        keys = [str(v.get("key")) for v in entries if isinstance(v, Mapping)]
        twice = [key for key in keys if keys.count(key) > 1][:1]  # the first one is enough
        path = ("integrations", index, "settings", "values")
        return self.issues(
            ConfigIssue("", path, None, "duplicate_value_key", {"value": key}) for key in twice
        )

    def _reserved_base_topic(self, index: int) -> tuple[Issue, ...]:
        path = ("integrations", index, "settings", "base_topic")
        found = ConfigIssue("", path, None, "base_topic_reserved")
        return (self._issue(found),)

    def _invalid_settings(self, found: Iterable[SchemaIssue], index: int) -> tuple[Issue, ...]:
        return tuple(
            self._issue(
                ConfigIssue(
                    "", ("integrations", index, "settings", *i.path), None, i.code, i.params
                )
            )
            for i in found
        )

    def _issue(self, found: ConfigIssue) -> Issue:
        return issue_of(found, self._language(), self._translator)

    def _language(self) -> str:
        return str(self._settings().get("language", "en"))
