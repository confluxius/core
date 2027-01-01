"""Watching the chosen devices while the platform runs, and telling about them.

The condition of every device is asked for again and again instead of following the events of the
bus: a full queue of the bus drops events, and a return that was missed would leave an outage
open for good."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from confluxius.battery_groups import PLUGIN as BATTERY_GROUP
from confluxius.battery_groups import settings_of
from confluxius.config.notifications import NotificationSettings, Target
from confluxius.core.clock import Clock
from confluxius.core.health import Availability
from confluxius.core.levels import GroupLevel, LevelWatch
from confluxius.core.outages import Condition, OpenOutage, OutageWatch, Watched
from confluxius.core.registry import RegistryError
from confluxius.core.resources import ResourceError, ResourceKind, ResourceStatus
from confluxius.notify_delivery import Delivery, DeliveryStatus
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.vocabulary import Flag, Quality
from confluxius.plugins.instances import InstanceState

log = logging.getLogger(__name__)

STEP_SECONDS = 5.0
MINUTE = 60.0
VALUE_AGE = 3600.0  # an older value says nothing about the moment the device went silent

_AVAILABILITY = {
    Availability.ONLINE: Condition.UP,
    Availability.OFFLINE: Condition.DOWN,
    Availability.EXPECTED_OFFLINE: Condition.QUIET,
    Availability.UNKNOWN: Condition.UNKNOWN,
}
_DOWN_STATES = frozenset({InstanceState.FAILED, InstanceState.RETRYING})
# the resource stands for the device: its health is kept without an address
_WITHOUT_ADDRESS = frozenset(
    {ResourceKind.SERIAL_STREAM, ResourceKind.MQTT, ResourceKind.MULTICAST}
)
_POWER_UNITS = frozenset({"W", "kW"})
_ENERGY_UNITS = frozenset({"Wh", "kWh"})


@dataclass(frozen=True, slots=True)
class Device:
    instance: str
    name: str  # empty: not known yet
    limited: bool  # only the broker it reports to is watched
    solar: bool = False  # it produces solar power: it may be silent at night


class Facts(Protocol):
    def devices(self) -> list[Device]: ...

    def observe(self, instances: Iterable[str]) -> list[Watched]: ...

    def levels(self) -> list[GroupLevel]: ...


def _is_part(word: str, key: str) -> bool:
    """Whether a word of a name is, or ends in, a piece of the key of the device."""
    if len(word) < 4 or not any(c.isdigit() for c in word):
        return False
    return any(
        len(part) >= 4 and part in key for part in (word, *word.replace("_", "-").split("-"))
    )


def _shown(value: object, unit: str, language: str) -> str | None:
    """A number the way the language writes it, with its unit; None for anything else."""
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    whole, _, rest = f"{value:,.3f}".partition(".")
    rest = rest.rstrip("0")
    if language == "de":
        whole = whole.replace(",", ".")
        rest = f",{rest}" if rest else ""
    else:
        rest = f".{rest}" if rest else ""
    return f"{whole}{rest} {unit}"


class PlatformFacts:
    """What the running platform knows about its devices."""

    def __init__(
        self,
        clock: Clock,
        *,
        host: Any,
        resources: Any,
        registry: Any,
        states: Any,
        entries: Callable[[], Mapping[str, Mapping[str, Any]]],
        language: Callable[[], str],
    ) -> None:
        self._clock = clock
        self._host = host
        self._resources = resources
        self._registry = registry
        self._states = states
        self._entries = entries
        self._language = language
        self._failed: set[str] = set()  # devices whose condition could not be read
        self._broken: dict[str, float] = {}  # when its connection or instance last was down

    def devices(self) -> list[Device]:
        """The devices that can be watched: they are switched on and have a connection, and are
        neither an export target nor a service on the internet."""
        found = []
        for instance, entry in self._entries().items():
            resource = (entry.get("connection") or {}).get("resource")
            if not entry.get("enabled", True) or not resource:
                continue
            if self._host.kind(instance) is PluginKind.EXPORT:
                continue
            if self._host.category(instance) == "service":
                continue
            limited = self._kind(resource) is ResourceKind.MQTT
            name, solar = self._name(instance, entry), self._solar(instance)
            found.append(Device(instance, name, limited, solar))
        return found

    def _kind(self, resource: str) -> ResourceKind | None:
        try:
            return self._resources.spec(resource).kind
        except ResourceError:
            return None

    def _name(self, instance: str, entry: Mapping[str, Any]) -> str:
        """What the device is called in the list of devices."""
        uids = self._host.devices_of(instance)
        name = self._registry.device(uids[0]).name if uids else ""
        return str(name or entry.get("title") or "")

    def _told_name(self, instance: str, entry: Mapping[str, Any]) -> str:
        """The name for a message, which leaves the house: without a serial number, an address
        or an id a plugin made the name from. What the person wrote is meant."""
        uids = self._host.devices_of(instance)
        if entry.get("title") or not uids:
            return str(entry.get("title") or "")
        device = self._registry.device(uids[0])
        name = "" if device.name in (device.device_key, instance) else device.name
        key = device.device_key.lower()
        words = [w for w in name.split() if not _is_part(w.lower(), key)]
        return " ".join(words) or f"{device.manufacturer} {device.model}".strip()

    def _solar(self, instance: str) -> bool:
        """Whether the device produces solar power; one that has not answered yet is asked
        about if it is an inverter."""
        uids = self._host.devices_of(instance)
        if not uids:
            return self._host.category(instance) == "inverter"
        return any(
            record.description.role == "pv_production"
            for uid in uids
            for record in self._registry.entities(uid)
        )

    def levels(self) -> list[GroupLevel]:
        """The battery groups, also one that does not run or has not said anything yet."""
        return [
            self._level(instance, entry)
            for instance, entry in self._entries().items()
            if entry.get("plugin") == BATTERY_GROUP
        ]

    def _level(self, instance: str, entry: Mapping[str, Any]) -> GroupLevel:
        said = self._host.describe(instance)
        if not said:
            return GroupLevel(instance=instance)
        try:
            settings = settings_of(entry)
            return GroupLevel(
                instance=instance,
                setup=said["setup"],
                # without a shunt there is nothing to tell
                notify=bool(settings["notify"] and settings["reference"]),
                level=said["level"],
                name=self._told_name(instance, entry),
                reference_name=self._reference_name(settings["reference"]),
                reference=said["reference"],
                soc=said["soc"],
                deviation=said["deviation"],
                hint=str(settings["hint"]),
                warning=str(settings["warning"]),
                clear=str(settings["clear"]),
                minutes=settings["hold_minutes"],
            )
        except Exception as error:  # noqa: BLE001 - one group must not stop the others
            if instance not in self._failed:
                self._failed.add(instance)
                log.error("the level of a battery group is unknown: %s", type(error).__name__)
            return GroupLevel(instance=instance)

    def _reference_name(self, uid: str) -> str:
        try:
            device = self._registry.device(self._registry.entity(uid).device_uid)
        except RegistryError:
            return ""
        return self._told_name(device.instance, self._entries().get(device.instance) or {})

    def observe(self, instances: Iterable[str]) -> list[Watched]:
        return [self._observe(instance) for instance in instances]

    def _observe(self, instance: str) -> Watched:
        entry = self._entries().get(instance)
        state = self._host.state_of(instance)
        if entry is None or state is None or state is InstanceState.STOPPED:
            return Watched(instance, "", "", Condition.ABSENT, None)
        try:
            connection = entry["connection"]
            resource = str(connection["resource"])
            condition = self._condition(instance, resource, connection["address"], state)
            value = self._last_value(instance) if condition is Condition.DOWN else None
            found = Watched(instance, self._told_name(instance, entry), resource, condition, value)
        except Exception as error:  # noqa: BLE001 - one device must not stop the others
            if instance not in self._failed:
                self._failed.add(instance)
                log.error("the condition of a device is unknown: %s", type(error).__name__)
            return Watched(instance, "", "", Condition.UNKNOWN, None)
        self._failed.discard(instance)
        return found

    def _condition(
        self, instance: str, resource: str, address: object, state: InstanceState
    ) -> Condition:
        try:
            health = self._resources.health(resource)
            status = self._resources.status_of(resource)
        except ResourceError:  # set up wrongly: no outage
            return Condition.UNKNOWN
        kind = self._kind(resource)
        key = "" if kind in _WITHOUT_ADDRESS else str(address)
        down = status is ResourceStatus.FAILED or state in _DOWN_STATES
        if down:
            self._broken[instance] = self._clock.monotonic()
        availability = health.availability(key)
        answers = availability is Availability.ONLINE and (
            kind is ResourceKind.MQTT or self._answered_since(instance, health.answered(key))
        )
        if health.offline_expected(key) and (down or not answers):
            return Condition.QUIET
        if down:
            return Condition.DOWN
        if state is not InstanceState.RUNNING:
            return Condition.UNKNOWN
        if availability is Availability.ONLINE and not answers:
            return Condition.UNKNOWN  # the last answer is from before the failure
        if (
            kind is ResourceKind.MULTICAST
            and availability is Availability.ONLINE
            and not self._heard(instance)
        ):
            return Condition.DOWN  # only others send on the group
        return _AVAILABILITY[availability]

    def _heard(self, instance: str) -> bool:
        """Whether a device on a multicast group is sending itself. Its plugin registers it with
        the first packet and makes all its values unavailable when it goes silent; a value kept
        from before a restart says nothing."""
        states = (
            self._states.get(record.uid)
            for uid in self._host.devices_of(instance)
            for record in self._registry.entities(uid)
            if not record.orphaned
        )
        return any(
            state is not None
            and state.quality is not Quality.UNAVAILABLE
            and Flag.RESTORED not in state.flags
            for state in states
        )

    def _answered_since(self, instance: str, answered: float | None) -> bool:
        """Whether the last answer is newer than the last failure that was seen. A broker tells
        its connection once and is not asked this."""
        broken = self._broken.get(instance)
        return broken is None or (answered is not None and answered > broken)

    def _last_value(self, instance: str) -> str | None:
        """The power the device reported last, else its meter reading."""
        entities = [
            record
            for uid in self._host.devices_of(instance)
            for record in self._registry.entities(uid)
            if not record.orphaned
        ]
        for units in (_POWER_UNITS, _ENERGY_UNITS):
            for record in entities:
                state = self._states.get(record.uid)
                if record.description.unit not in units or state is None:
                    continue
                age = (self._clock.utc_now() - state.measured_at).total_seconds()
                if age > VALUE_AGE:
                    return None
                return _shown(state.value, record.description.unit, self._language())
        return None


class NotificationRuntime:
    def __init__(
        self,
        clock: Clock,
        facts: Facts,
        delivery: Callable[[Callable[[], Target]], Delivery],
        settings: NotificationSettings,
        *,
        fallback_name: Callable[[], str],
    ) -> None:
        self._clock = clock
        self._facts = facts
        self._settings = settings
        self._fallback_name = fallback_name
        self._delivery = delivery(lambda: self._settings.active)
        self._watch = OutageWatch(settings.after_minutes * MINUTE)
        self._levels = LevelWatch()
        self._names: dict[str, str] = {}  # the last known name of every device, for messages
        self._frozen = False
        self._failing = False

    @property
    def settings(self) -> NotificationSettings:
        return self._settings

    def apply(self, settings: NotificationSettings) -> None:
        """Take over new settings at once."""
        before, self._settings = self._settings, settings
        if settings.enabled != before.enabled:
            log.info("notifications switched %s", "on" if settings.enabled else "off")
        self._watch.set_after(settings.after_minutes * MINUTE)
        if not settings.enabled:
            self._forget()
        elif settings.active != before.active:
            self._delivery.target_changed()

    def _forget(self) -> None:
        self._watch.clear()
        self._levels.clear()
        self._delivery.clear()

    def freeze(self) -> None:
        """The platform stops: that its devices go silent now is no outage."""
        self._frozen = True

    def _name(self, instance: str, name: str) -> str:
        return name or self._names.get(instance) or self._fallback_name()

    def devices(self) -> list[Device]:
        return [replace(d, name=self._name(d.instance, d.name)) for d in self._facts.devices()]

    def moment(self, value: float) -> datetime:
        """The time of day of a moment of an outage."""
        return self._delivery.moment(value)

    def open(self) -> list[OpenOutage]:
        return [o for o in self._watch.open() if o.instance in self._settings.devices]

    def status(self) -> DeliveryStatus:
        return self._delivery.status()

    async def deliver(self) -> None:
        """The second task beside `run`: it sends what `run` finds."""
        await self._delivery.run()

    async def run(self) -> None:
        outages = self._delivery.load()
        if self._settings.enabled:
            self._names.update({o.instance: o.name for o in outages})
            self._watch.restore(outages)
            self._levels.restore(self._delivery.told_levels)
        else:
            self._forget()
        try:
            while True:
                await self._step()
                await self._clock.sleep(STEP_SECONDS)
        finally:
            await self._save()  # what was delivered since the last step is not sent again

    async def _step(self) -> None:
        if self._frozen:
            return
        try:
            if self._settings.enabled:
                self._look()
                self._look_at_levels()
            await self._save()
        except Exception as error:  # noqa: BLE001 - the watch goes on with the next step
            if not self._failing:
                log.error("watching the devices failed: %s", type(error).__name__)
            self._failing = True
            return
        self._failing = False

    def _look(self) -> None:
        found = self._facts.observe(sorted(self._settings.devices))
        self._names.update({w.instance: w.name for w in found if w.name})
        watched = [replace(w, name=self._name(w.instance, w.name)) for w in found]
        for notice in self._watch.step(self._clock.monotonic(), watched):
            told = "does not answer" if notice.kind == "down" else "answers again"
            for instance in notice.instances:
                log.info("device %s %s: a notification is queued", instance, told)
            self._delivery.add(notice)

    def _look_at_levels(self) -> None:
        notices, pointless = self._levels.step(self._clock.monotonic(), self._facts.levels())
        for instance in pointless:
            self._delivery.drop_levels(instance)
        for notice in notices:
            log.info("battery group %s: a notification is queued", notice.instance)
            self._delivery.add_level(replace(notice, name=self._name("", notice.name)))

    async def _save(self) -> None:
        outages = [o for o in self._watch.open() if o.reported]
        await self._delivery.save(outages, self._levels.told)
