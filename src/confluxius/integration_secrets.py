"""The secrets of the devices and targets set up in the interface: a clear text goes to the
secrets file, the configuration names it by a reference, and what nothing names is removed.

Only a name the platform writes itself is ever removed: `<owner>_<field>`, with `_<n>` after a
collision. Any other name is the user's, or the configuration file's."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import replace
from typing import Any

from confluxius.config.secret_store import SECRET, SecretStore, secret_name
from confluxius.plugin_api.schema import Field

log = logging.getLogger(__name__)


class SecretRefused(Exception):
    """A secret setting cannot be kept as a secret; the change is refused with this code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def references_to(written: Mapping[str, str]) -> dict[str, dict[str, str]]:
    """Field -> name as the configuration holds it: field -> reference."""
    return {field: {SECRET: name} for field, name in written.items()}


def is_used(content: Mapping[str, Any], name: str) -> bool:
    """Whether any place of the configuration (an instance, a resource, whatever) names the
    secret by a reference, at any depth."""

    def names(value: object) -> bool:
        if isinstance(value, Mapping):
            return value.get(SECRET) == name or any(names(v) for v in value.values())
        if isinstance(value, list):
            return any(names(v) for v in value)
        return False

    return names(content)


def _is_reference(value: object) -> bool:
    return isinstance(value, Mapping) and SECRET in value


def _is_own_name(name: str, owner: str, field: str) -> bool:
    return re.fullmatch(rf"{re.escape(owner)}_{re.escape(field)}(_\d+)?", name) is not None


def own_secrets(section: object, owner: str, place: str, *, old: str | None = None) -> list[str]:
    """The secrets the group `place` of a section names, if the platform wrote them: under
    `owner`, or under `old`, the owner of names of an earlier form."""
    group = section.get(place) if isinstance(section, Mapping) else None
    if not isinstance(group, Mapping):
        return []
    named = {str(field): secret_name(value) for field, value in group.items()}
    owners = [o for o in (owner, old) if o is not None]
    return [
        name
        for field, name in named.items()
        if name is not None and any(_is_own_name(name, o, field) for o in owners)
    ]


def references(entry: Mapping[str, Any], fields: Iterable[str]) -> list[str]:
    """The secrets the settings of `entry` name in the given fields, if the platform wrote them."""
    settings = entry.get("settings")
    if not isinstance(settings, Mapping):
        return []
    owner = str(entry.get("id"))
    found: list[str] = []
    for field in fields:
        name = secret_name(settings.get(field))
        if name is not None and _is_own_name(name, owner, str(field)) and name not in found:
            found.append(name)
    return found


def resource_secret(
    content: Mapping[str, Any], resource_id: str | None, integration_id: str
) -> str | None:
    """The secret of the password of a resource that was closed, if the platform wrote it (with
    the id of the resource or of the instance that added it)."""
    found = next((r for r in content.get("resources", []) if r.get("id") == resource_id), None)
    name = None if found is None else secret_name(found.get("password"))
    if name is None:
        return None
    owners = (str(resource_id), integration_id)
    return name if any(_is_own_name(name, owner, "password") for owner in owners) else None


def without_secrets(
    schema: Field, secret: Collection[str], values: Mapping[str, object]
) -> tuple[Field, dict[str, object]]:
    """Schema and values for a check that never looks at a secret: a secret that has a value
    (a text, a reference) only counts as one that is there, and no rule of its text is
    checked against a stand-in."""
    checkable = replace(
        schema,
        fields={
            k: (
                Field(kind="any", required=f.required, visible_when=f.visible_when)
                if k in secret
                else f
            )
            for k, f in schema.fields.items()
        },
    )
    return checkable, {
        k: ("x" if k in secret and v not in ("", None) else v) for k, v in values.items()
    }


class IntegrationSecrets:
    """Writes and removes the entries. The caller holds the lock of the configuration."""

    def __init__(
        self,
        store: SecretStore | None,
        settings_of: Callable[[str], Collection[str] | None],
        active_content: Callable[[], Awaitable[Mapping[str, Any]]],
    ) -> None:
        self.store = store
        self.settings_of = settings_of  # plugin id -> its secret settings; None: unknown
        self._active_content = active_content

    async def store_password(
        self, integration: Mapping[str, object], resource: Mapping[str, object] | None
    ) -> str | None:
        """Put the clear-text password of a new resource into the secrets file; the name of the
        secret, or None if there is nothing to store."""
        password = None if resource is None else resource.get("password")
        if self.store is None or not isinstance(password, str) or not password:
            return None
        try:  # a name that is taken (by a line somebody wrote) is never reused
            return await self.store.put_new(f"{integration['id']}_password", password)
        except ValueError:
            return None  # an unusable id: the check names it; the clear text is refused there

    async def store_settings(
        self, integration: Mapping[str, object]
    ) -> tuple[Mapping[str, object], list[str]]:
        """Put the clear-text secret settings of a new instance (the plugin names them in its
        settings schema) into the secrets file; the integration with references in their place
        and the names that were written."""
        settings = integration.get("settings")
        names = self._of(integration)
        if not isinstance(settings, Mapping) or not settings:
            return integration, []
        if names is None:  # the schema is unknown: a secret could be among the settings
            raise SecretRefused("plugin_unknown")
        if not names:
            return integration, []
        texts = {
            field: settings[field]
            for field in names
            if isinstance(settings.get(field), str) and settings[field]
        }  # empty, or already a reference: nothing in clear to keep away
        written = await self.put(str(integration["id"]), texts)
        changed = {**settings, **references_to(written)}
        return {**integration, "settings": changed}, list(written.values())

    async def put(self, owner: str, texts: Mapping[str, str]) -> dict[str, str]:
        """Write the clear texts (field -> text) into the secrets file under `<owner>_<field>` (a
        name that is taken is never reused); field -> name. A refusal leaves nothing behind."""
        written: dict[str, str] = {}
        for field, value in texts.items():
            try:
                written[field] = await self._put_one(f"{owner}_{field}", value)
            except SecretRefused:
                for done in written.values():  # nothing stays behind, no clear text is kept
                    await self.drop(done)
                raise
        return written

    async def _put_one(self, base: str, value: str) -> str:
        if self.store is None:
            raise SecretRefused("secret_store_unavailable")
        try:
            return await self.store.put_new(base, value)
        except ValueError:  # e.g. an id so long that the secret name is invalid
            raise SecretRefused("secret_name_invalid") from None
        except Exception as error:  # noqa: BLE001 - e.g. the file cannot be written
            log.error("cannot write a secret: %s", type(error).__name__)
            raise SecretRefused("secret_store_unavailable") from None

    async def drop(self, name: str | None) -> None:
        if name is None or self.store is None:
            return
        try:
            await self.store.remove(name)
        except Exception as error:  # noqa: BLE001 - the result of the change matters more
            log.error("cannot remove the secret %s: %s", name, type(error).__name__)

    async def drop_unnamed(self, content: Mapping[str, Any], names: Iterable[str | None]) -> None:
        """Remove the secrets that no place of `content` names: another one may still need it."""
        for name in names:
            if name is not None and not is_used(content, name):
                await self.drop(name)

    async def drop_unused(self, names: Iterable[str | None]) -> None:
        """Remove the secrets that the active version does not name (any more)."""
        names = list(names)
        if names:
            await self.drop_unnamed(await self._active_content(), names)

    def named_by(self, entry: Mapping[str, Any]) -> list[str]:
        """The secrets the platform wrote for the secret settings of an instance."""
        return references(entry, self._of(entry) or ())

    def shown(self, entry: Mapping[str, object]) -> tuple[dict[str, object], list[str]]:
        """The settings a dialog may see, and the secret fields that hold a value or a reference.
        An unknown schema shows nothing: any field could be a secret."""
        names = self._of(entry)
        stored = entry.get("settings")
        if names is None or not isinstance(stored, Mapping):
            return {}, []
        secret = set(names)
        shown = {
            str(key): value
            for key, value in stored.items()
            if key not in secret and not _is_reference(value)
        }
        # an empty value is no secret that is set
        set_names = sorted(str(k) for k in secret if k in stored and stored[k] not in ("", None))
        return shown, set_names

    def _of(self, entry: Mapping[str, object]) -> Collection[str] | None:
        return self.settings_of(str(entry.get("plugin", "")))
