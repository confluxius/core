"""What the page "notifications" of the web UI reads, saves and tries out.

The topic works like a password and is shown to an operator only, who has to enter it in the
app; the token is never shown to anybody."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any, Protocol

from confluxius.config.notifications import (
    NOTIFICATIONS_SCHEMA,
    SECRET_FIELDS,
    SECTION,
    TELEGRAM_SECRET_FIELDS,
    NotificationSettings,
    Target,
    chat_as_text,
    notification_checks,
    settings_from,
)
from confluxius.core.clock import Clock
from confluxius.core.outages import OpenOutage
from confluxius.i18n import Translator
from confluxius.integration_service import ChangeResult
from confluxius.notification_runtime import Device
from confluxius.notify_delivery import DeliveryStatus
from confluxius.notify_ntfy import SendError
from confluxius.notify_telegram import Bot, Chat
from confluxius.notify_text import Message, trial_message
from confluxius.plugin_api.schema import validate

log = logging.getLogger(__name__)

TRIAL_GAP_SECONDS = 10.0
_TOKEN = re.compile(r"\d{1,20}:[\w-]{20,100}", re.ASCII)
_NIGHT = "offline_at_night"
_TIMES = ("after_sunset_minutes", "before_sunrise_minutes")


class Sections(Protocol):
    async def stored_section(self, name: str) -> tuple[int | None, object]: ...

    async def save_section_with_secrets(
        self,
        name: str,
        value: Mapping[str, Any],
        fresh: Mapping[str, Mapping[str, str]],
        base_revision: int | None,
    ) -> ChangeResult: ...


class Runtime(Protocol):
    @property
    def settings(self) -> NotificationSettings: ...

    def devices(self) -> list[Device]: ...

    def open(self) -> list[OpenOutage]: ...

    def status(self) -> DeliveryStatus: ...

    def moment(self, value: float) -> datetime: ...


class Sender(Protocol):
    async def check(self, target: Target) -> None: ...

    async def send(self, target: Target, message: Message) -> None: ...

    async def chats(self, token: str) -> tuple[Bot, list[Chat]]: ...


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


INCOMPLETE = "notifications_telegram_incomplete"


def _refused(field: str) -> ChangeResult:
    return ChangeResult(False, "invalid_parameter", field=field)


def _same_server(one: object, other: str) -> bool:
    return isinstance(one, str) and one.rstrip("/") == other.rstrip("/")


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _block(
    wanted: object,
    running: object,
    names: tuple[str, ...],
    references: Mapping[str, Any],
    plain: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """One target as the version stores it, and its secrets that are new. A secret that did
    not change keeps its reference; an empty one is left out."""
    block, fresh = dict(plain), {}
    for name in names:
        value = getattr(wanted, name)
        if value == getattr(running, name) and isinstance(references.get(name), Mapping):
            block[name] = references[name] if value else ""
        elif value:
            fresh[name] = value
    return {key: value for key, value in block.items() if value}, fresh


class NotificationService:
    def __init__(
        self,
        sections: Sections,
        runtime: Runtime,
        sender: Sender,
        *,
        clock: Clock,
        yaml_owned: Callable[[], bool],
        entries: Callable[[], Mapping[str, Mapping[str, Any]]],
        location_set: Callable[[], bool],
        language: Callable[[], str],
        translator: Translator,
    ) -> None:
        self._sections = sections
        self._runtime = runtime
        self._sender = sender
        self._clock = clock
        self._yaml_owned = yaml_owned
        self._entries = entries  # of the running instances, from whatever file
        self._location_set = location_set
        self._language = language
        self._translator = translator
        self._tried: float | None = None  # when the last trial message was asked for
        self._searched: float | None = None  # when the chats of a bot were last looked for

    # --- reading ---

    async def read(self, operator: bool) -> dict[str, Any]:
        revision, entries = await self._stored_entries()
        settings = self._runtime.settings
        target, delivery = settings.target, self._runtime.status()
        telegram = settings.telegram
        return {
            "revision": revision,
            "from_yaml": self._yaml_owned(),
            "enabled": settings.enabled,
            "after_minutes": settings.after_minutes,
            "backup": settings.backup,
            "location_set": self._location_set(),
            "channel": settings.channel,
            "ntfy": {
                "server": target.server,
                "topic": target.topic if operator else None,
                "topic_set": bool(target.topic),
                "token_set": bool(target.token),
            },
            "telegram": {
                "token_set": bool(telegram.token),
                "chat_id": telegram.chat_id if operator else None,
                "chat_set": bool(telegram.chat_id),
                "chat_name": telegram.chat_name,
            },
            "devices": [
                {
                    "id": device.instance,
                    "name": device.name,
                    "watched": device.instance in settings.devices,
                    "limited": device.limited,
                    "night": self._night(device, entries.get(device.instance)),
                }
                for device in self._runtime.devices()
            ],
            "outages": [
                {
                    "id": outage.instance,
                    "name": outage.name,
                    "since": _iso(self._runtime.moment(outage.started)),
                    "reported": outage.reported,
                }
                for outage in self._runtime.open()
            ],
            "delivery": {
                "waiting": delivery.waiting,
                "dropped": delivery.dropped,
                "last_delivered": _iso(delivery.last_delivered),
                "problem": delivery.problem,
            },
        }

    async def _stored_entries(self) -> tuple[int | None, dict[str, Mapping[str, Any]]]:
        """The revision, and the devices the active version holds by their id."""
        revision, stored = await self._sections.stored_section("integrations")
        entries = [e for e in (stored if isinstance(stored, list) else []) if "id" in _mapping(e)]
        return revision, {str(e["id"]): e for e in entries}

    async def _hidden(self) -> set[str]:
        """Watched devices the page does not offer just now, because they are switched off. They
        stay watched; one that was removed does not."""
        _, stored = await self._stored_entries()
        offered = {d.instance for d in self._runtime.devices()}
        known = stored.keys() | self._entries().keys()
        return (self._runtime.settings.devices & known) - offered

    def _night(self, device: Device, stored: Mapping[str, Any] | None) -> dict[str, Any]:
        """Whether the device may be silent at night, and what was answered. One from the file
        counts as answered: it can be changed there only."""
        entry = _mapping(self._entries().get(device.instance)) if stored is None else stored
        availability = _mapping(entry.get("availability"))
        answer = availability.get(_NIGHT)
        return {
            "asked": device.solar,
            "answer": answer if isinstance(answer, bool) else None,
            "own_times": stored is not None and any(t in availability for t in _TIMES),
            "editable": stored is not None,
        }

    # --- changing ---

    async def write(self, base_revision: int | None, values: Mapping[str, Any]) -> ChangeResult:
        """Save the settings. A topic or token that is not named stays as it is; None removes
        the token. Both ways are kept, whichever is chosen."""
        if self._yaml_owned():
            return ChangeResult(False, "section_owned_by_yaml")
        wanted = self._settings_of(values)
        if isinstance(wanted, ChangeResult):
            return wanted
        refused = await self._refused_target(wanted)
        if refused is not None:
            return refused
        _, stored = await self._sections.stored_section(SECTION)
        running = self._runtime.settings
        ntfy, fresh_ntfy = _block(
            wanted.target,
            running.target,
            SECRET_FIELDS,
            _mapping(_mapping(stored).get("ntfy")),
            {"server": wanted.target.server},
        )
        telegram, fresh_telegram = _block(
            wanted.telegram,
            running.telegram,
            TELEGRAM_SECRET_FIELDS,
            _mapping(_mapping(stored).get("telegram")),
            {"chat_id": wanted.telegram.chat_id, "chat_name": wanted.telegram.chat_name},
        )
        section = {
            "enabled": wanted.enabled,
            "after_minutes": wanted.after_minutes,
            "backup": wanted.backup,
            "devices": sorted(wanted.devices | await self._hidden()),
            "channel": wanted.channel,
            "ntfy": ntfy,
            "telegram": telegram,
        }
        fresh = {
            place: texts
            for place, texts in (("ntfy", fresh_ntfy), ("telegram", fresh_telegram))
            if texts
        }
        return await self._sections.save_section_with_secrets(
            SECTION, section, fresh, base_revision
        )

    def _settings_of(self, values: Mapping[str, Any]) -> NotificationSettings | ChangeResult:
        """The whole settings a change asks for, or what is wrong with it. A way that is not
        named stays as it is stored."""
        ntfy, telegram = values.get("ntfy"), values.get("telegram", {})
        if ntfy is not None and not isinstance(ntfy, Mapping):
            return _refused("ntfy")
        if not isinstance(telegram, Mapping):
            return _refused("telegram")
        stored = self._runtime.settings.target
        section = {
            "channel": self._runtime.settings.channel,
            **values,
            # the stored target whole: an unnamed server is not the default one
            "ntfy": self._filled(ntfy) if ntfy is not None else asdict(stored),
            "telegram": self._filled_telegram(telegram),
        }
        section = chat_as_text(section)
        checked, issues = validate(NOTIFICATIONS_SCHEMA, section)
        if not issues and isinstance(checked, Mapping):
            issues = notification_checks({SECTION: checked})
            issues = [type(i)(i.path[1:], i.code, i.params) for i in issues]
        if issues:
            path = issues[0].path
            grouped = path[0] in ("ntfy", "telegram")
            name = ".".join(map(str, path)) if grouped else str(path[0])
            if issues[0].code == INCOMPLETE:  # missing, not wrong
                return ChangeResult(False, INCOMPLETE, field=name)
            return _refused(name)
        settings = settings_from(_mapping(checked))
        if settings.devices - {d.instance for d in self._runtime.devices()}:
            return _refused("devices")
        return settings

    def _filled_telegram(self, telegram: Mapping[str, Any]) -> dict[str, Any]:
        """The Telegram target with the stored token if none is named, and the stored chat if
        no chat is named."""
        stored = self._runtime.settings.telegram
        filled = dict(telegram)
        filled.setdefault("token", stored.token)
        if "chat_id" not in filled:
            filled["chat_id"] = stored.chat_id
            filled.setdefault("chat_name", stored.chat_name)
        return filled

    def _filled(self, ntfy: Mapping[str, Any]) -> dict[str, Any]:
        """The target with what is stored in place of what is not named. The token belongs to
        its server: it is never handed to another one."""
        stored = self._runtime.settings.target
        filled = dict(ntfy)
        filled.setdefault("topic", stored.topic)
        if _same_server(ntfy.get("server"), stored.server):
            filled.setdefault("token", stored.token)
        return filled

    async def _refused_target(self, wanted: NotificationSettings) -> ChangeResult | None:
        """Whether the chosen way may be used at all; one that is off just now is fine. A bot
        without a token is not asked."""
        if wanted.channel == "telegram" and not wanted.telegram.token:
            return None
        try:
            await self._sender.check(wanted.active)
        except SendError as error:
            return None if error.temporary else ChangeResult(False, error.code)
        return None

    async def test(self, wanted: Mapping[str, Any]) -> ChangeResult | None:
        """Send a trial message over the way as it was typed; None if it was taken. `wanted` is
        `{channel, ntfy?, telegram?}`, or in the earlier form the ntfy target alone."""
        if "channel" not in wanted:
            wanted = {"channel": "ntfy", "ntfy": wanted}
        settings = self._settings_of(
            {**wanted, "enabled": True, "after_minutes": 15, "devices": []}
        )
        if isinstance(settings, ChangeResult):
            return settings
        if not self._may_ask("_tried"):
            return ChangeResult(False, "notifications_test_limited")
        try:
            await self._sender.send(
                settings.active, trial_message(self._language(), self._translator)
            )
        except SendError as error:
            log.info("trial notification not delivered: %s", error.code)
            return ChangeResult(False, error.code)
        log.info("trial notification delivered")
        return None

    def _may_ask(self, last: str) -> bool:
        """At most one request every ten seconds; `last` names the time of the one before."""
        now, before = self._clock.monotonic(), getattr(self, last)
        if before is not None and now - before < TRIAL_GAP_SECONDS:
            return False
        setattr(self, last, now)
        return True

    async def chats(self, token: str | None) -> dict[str, Any] | ChangeResult:
        """The bot of the token (None: the stored one) and the chats that wrote to it lately."""
        token = self._runtime.settings.telegram.token if token is None else token
        if not token:
            return ChangeResult(False, "notifications_token_invalid")
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return _refused("token")
        if not self._may_ask("_searched"):
            return ChangeResult(False, "notifications_test_limited")
        try:
            bot, chats = await self._sender.chats(token)
        except SendError as error:
            log.info("telegram chats not found: %s", error.code)
            return ChangeResult(False, error.code)
        log.info("telegram chats found: %d", len(chats))
        return {
            "bot": {"username": bot.username, "name": bot.name},
            "chats": [{"id": c.id, "type": c.kind, "name": c.name} for c in chats],
        }
