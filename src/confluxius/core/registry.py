"""Device and entity registry: stable internal ids, renameable entity ids, overrides."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol
from urllib.parse import quote

from confluxius.core.catalog import Catalog
from confluxius.plugin_api.vocabulary import EntityDescription

_ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")  # with fullmatch: `$` lets "\n" pass
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def device_uid(integration: str, device_key: str) -> str:
    """Stable internal id of a device; each part is percent-encoded so parts cannot collide."""
    return f"{quote(integration, safe='')}:{quote(device_key, safe='')}"


def entity_uid(integration: str, device_key: str, point: str) -> str:
    """Stable internal id of an entity, derived from its device and measurement point."""
    return f"{device_uid(integration, device_key)}:{quote(point, safe='')}"


def _slug(text: str) -> str:
    return _NOT_SLUG.sub("_", text.lower()).strip("_") or "entity"


class RegistryError(Exception):
    """A registry violation with a stable code and parameters."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code, params)
        self.code = code
        self.params = params

    def __str__(self) -> str:
        return f"{self.code} {self.params}"


@dataclass(frozen=True, slots=True, kw_only=True)
class DeviceRecord:
    uid: str
    integration: str
    device_key: str
    name: str
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    instance: str = ""  # the setup that registered it last; empty: from before this was kept
    removed: bool = False  # its setup was removed; registering it again takes this back


@dataclass(frozen=True, slots=True, kw_only=True)
class EntityOverrides:
    name: str | None = None
    enabled: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class EntityRecord:
    uid: str
    device_uid: str
    entity_id: str
    description: EntityDescription
    orphaned: bool = False
    overrides: EntityOverrides = EntityOverrides()

    @property
    def display_name(self) -> str:
        return self.overrides.name or self.description.name

    @property
    def active(self) -> bool:
        return self.overrides.enabled and not self.orphaned


class RegistrySink(Protocol):
    def device_saved(self, record: DeviceRecord) -> None: ...

    def entity_saved(self, record: EntityRecord) -> None: ...


@dataclass(frozen=True, slots=True)
class SyncResult:
    added: tuple[str, ...]
    updated: tuple[str, ...]
    orphaned: tuple[str, ...]
    restored: tuple[str, ...]


class Registry:
    def __init__(self, catalog: Catalog, sink: RegistrySink | None = None) -> None:
        self._catalog = catalog
        self._sink = sink
        self._devices: dict[str, DeviceRecord] = {}
        self._entities: dict[str, EntityRecord] = {}
        self._by_id: dict[str, str] = {}
        self._revision = 0  # rises with every saved device or entity
        self._listeners: list[Callable[[], None]] = []

    @property
    def revision(self) -> int:
        """Rises by one with every saved device or entity (not on `load`)."""
        return self._revision

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Call `callback` after every change of the revision."""
        self._listeners.append(callback)

    def _changed(self) -> None:
        self._revision += 1
        for callback in self._listeners:
            callback()

    def load(self, devices: Iterable[DeviceRecord], entities: Iterable[EntityRecord]) -> None:
        """Replace the content without notifying the sink; a failed load changes nothing."""
        new_devices: dict[str, DeviceRecord] = {}
        for device in devices:
            if device.uid in new_devices:
                raise RegistryError("duplicate_device", uid=device.uid)
            new_devices[device.uid] = device
        new_entities: dict[str, EntityRecord] = {}
        new_by_id: dict[str, str] = {}
        for entity in entities:
            if entity.uid in new_entities:
                raise RegistryError("duplicate_entity", uid=entity.uid)
            if entity.entity_id in new_by_id:
                raise RegistryError("duplicate_entity_id", entity_id=entity.entity_id)
            new_entities[entity.uid] = entity
            new_by_id[entity.entity_id] = entity.uid
        self._devices, self._entities, self._by_id = new_devices, new_entities, new_by_id

    # devices

    def add_device(
        self,
        integration: str,
        device_key: str,
        *,
        name: str,
        manufacturer: str = "",
        model: str = "",
        firmware: str = "",
        instance: str = "",
    ) -> DeviceRecord:
        uid = device_uid(integration, device_key)
        if uid in self._devices:
            raise RegistryError("duplicate_device", uid=uid)
        record = DeviceRecord(
            uid=uid,
            integration=integration,
            device_key=device_key,
            name=name,
            manufacturer=manufacturer,
            model=model,
            firmware=firmware,
            instance=instance,
        )
        self._devices[uid] = record
        self._save_device(record)
        return record

    def update_device(
        self,
        uid: str,
        *,
        name: str | None = None,
        manufacturer: str | None = None,
        model: str | None = None,
        firmware: str | None = None,
        instance: str | None = None,
    ) -> DeviceRecord:
        """Change what is given. `instance`: this setup registers the device, so it is no
        removed one any more."""
        given = {
            "name": name,
            "manufacturer": manufacturer,
            "model": model,
            "firmware": firmware,
            "instance": instance,
            "removed": None if instance is None else False,
        }
        changes = {key: value for key, value in given.items() if value is not None}
        record = replace(self.device(uid), **changes)
        self._devices[uid] = record
        self._save_device(record)
        return record

    @property
    def catalog(self) -> Catalog:
        return self._catalog

    def device(self, uid: str) -> DeviceRecord:
        try:
            return self._devices[uid]
        except KeyError:
            raise RegistryError("unknown_device", uid=uid) from None

    def devices(self) -> list[DeviceRecord]:
        return [self._devices[uid] for uid in sorted(self._devices)]

    # entities

    def add_entity(self, device_uid: str, description: EntityDescription) -> EntityRecord:
        device = self.device(device_uid)
        self._catalog.check(description)
        uid = entity_uid(device.integration, device.device_key, description.point)
        if uid in self._entities:
            raise RegistryError("duplicate_entity", uid=uid)
        return self._insert(device, uid, description)

    def sync_entities(
        self, device_uid: str, descriptions: Sequence[EntityDescription]
    ) -> SyncResult:
        device = self.device(device_uid)
        wanted: dict[str, EntityDescription] = {}
        for description in descriptions:
            self._catalog.check(description)
            uid = entity_uid(device.integration, device.device_key, description.point)
            if uid in wanted:
                raise RegistryError("duplicate_entity", uid=uid)
            wanted[uid] = description

        added: list[str] = []
        updated: list[str] = []
        restored: list[str] = []
        for uid, description in wanted.items():
            existing = self._entities.get(uid)
            if existing is None:
                self._insert(device, uid, description)
                added.append(uid)
            elif existing.orphaned:
                self._store(replace(existing, description=description, orphaned=False))
                restored.append(uid)
            elif existing.description != description:
                self._store(replace(existing, description=description))
                updated.append(uid)

        orphaned: list[str] = []
        for existing in self.entities(device_uid):
            if existing.uid not in wanted and not existing.orphaned:
                self._store(replace(existing, orphaned=True))
                orphaned.append(existing.uid)
        return SyncResult(tuple(added), tuple(updated), tuple(orphaned), tuple(restored))

    def orphan_device(self, uid: str) -> tuple[str, ...]:
        """Mark a device and all its entities as removed (its instance was); the data stays.
        Returns the uids that were newly orphaned. `sync_entities` restores them later."""
        orphaned: list[str] = []
        device = self.device(uid)
        if not device.removed:
            self._devices[uid] = replace(device, removed=True)
            self._save_device(self._devices[uid])
        for existing in self.entities(uid):
            if not existing.orphaned:
                self._store(replace(existing, orphaned=True))
                orphaned.append(existing.uid)
        return tuple(orphaned)

    def device_removed(self, uid: str) -> bool:
        """The device was removed, or it has values and none of them is left."""
        own = self.entities(uid)
        return self.device(uid).removed or (bool(own) and all(e.orphaned for e in own))

    def rename(self, uid: str, entity_id: str) -> EntityRecord:
        record = self.entity(uid)
        prefix = record.description.entity_type.value
        if not _ENTITY_ID.fullmatch(entity_id) or entity_id.split(".", 1)[0] != prefix:
            raise RegistryError("invalid_entity_id", entity_id=entity_id)
        if entity_id == record.entity_id:
            return record
        if entity_id in self._by_id:
            raise RegistryError("duplicate_entity_id", entity_id=entity_id)
        return self._store(replace(record, entity_id=entity_id))

    def set_overrides(self, uid: str, overrides: EntityOverrides) -> EntityRecord:
        return self._store(replace(self.entity(uid), overrides=overrides))

    def set_name(self, uid: str, name: str | None) -> EntityRecord:
        """The user's name for an entity; None goes back to the name of its description."""
        enabled = self.entity(uid).overrides.enabled
        return self.set_overrides(uid, EntityOverrides(name=name, enabled=enabled))

    def entity(self, uid: str) -> EntityRecord:
        try:
            return self._entities[uid]
        except KeyError:
            raise RegistryError("unknown_entity", uid=uid) from None

    def entity_by_id(self, entity_id: str) -> EntityRecord:
        try:
            return self._entities[self._by_id[entity_id]]
        except KeyError:
            raise RegistryError("unknown_entity", entity_id=entity_id) from None

    def entities(self, device_uid: str | None = None) -> list[EntityRecord]:
        return [
            self._entities[uid]
            for uid in sorted(self._entities)
            if device_uid is None or self._entities[uid].device_uid == device_uid
        ]

    # internals

    def _free_entity_id(self, description: EntityDescription, device: DeviceRecord) -> str:
        slug = f"{_slug(device.device_key)}_{_slug(description.point)}"
        base = f"{description.entity_type.value}.{slug}"
        candidate, number = base, 2
        while candidate in self._by_id:
            candidate = f"{base}_{number}"
            number += 1
        return candidate

    def _insert(
        self, device: DeviceRecord, uid: str, description: EntityDescription
    ) -> EntityRecord:
        record = EntityRecord(
            uid=uid,
            device_uid=device.uid,
            entity_id=self._free_entity_id(description, device),
            description=description,
        )
        return self._store(record)

    def _store(self, record: EntityRecord) -> EntityRecord:
        previous = self._entities.get(record.uid)
        if previous is not None and previous.entity_id != record.entity_id:
            del self._by_id[previous.entity_id]
        self._entities[record.uid] = record
        self._by_id[record.entity_id] = record.uid
        if self._sink is not None:
            self._sink.entity_saved(record)
        self._changed()
        return record

    def _save_device(self, record: DeviceRecord) -> None:
        if self._sink is not None:
            self._sink.device_saved(record)
        self._changed()


class RegistryWatch:
    """Lets tasks wait for a change of the registry (see `Registry.revision`)."""

    def __init__(self, registry: Registry) -> None:
        self._registry = registry
        self._event = asyncio.Event()
        registry.add_listener(self._wake)

    def _wake(self) -> None:
        self._event.set()
        self._event = asyncio.Event()

    async def wait(self, after: int = 0) -> int:
        """Return the revision once it is greater than `after`."""
        while self._registry.revision <= after:
            await self._event.wait()
        return self._registry.revision
