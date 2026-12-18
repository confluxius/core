"""The section `notifications`: who is told about a device that went silent, and where.

Messages go over ntfy or Telegram. The ntfy topic and both tokens are secrets: whoever knows
the topic reads along, whoever knows a token sends in its name. A version of the
configuration holds only references to them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from confluxius.plugin_api.schema import Field, Issue, Secret, validate

SECTION = "notifications"
DEFAULT_SERVER = "https://ntfy.sh"
SECRET_FIELDS = ("topic", "token")  # of the block `ntfy`
TELEGRAM_SECRET_FIELDS = ("token",)
CHANNELS = ("ntfy", "telegram")
MAX_DEVICES = 256

NOTIFICATIONS_SCHEMA = Field(
    kind="object",
    fields={
        "enabled": Field(kind="boolean", default=False),
        "after_minutes": Field(kind="integer", minimum=5, maximum=1440, default=15),
        # also tell when a backup fails (and when it works again)
        "backup": Field(kind="boolean", default=True),
        # ids of integrations; one that is gone is no error, or no device could be removed
        "devices": Field(
            kind="list", item=Field(kind="string", maximum=128), maximum=MAX_DEVICES, default=[]
        ),
        "channel": Field(kind="choice", choices=CHANNELS, default="ntfy"),
        "ntfy": Field(
            kind="object",
            fields={
                "server": Field(kind="string", maximum=300, default=DEFAULT_SERVER),
                "topic": Field(
                    kind="string", secret=True, pattern=r"[-_A-Za-z0-9]{0,64}", default=""
                ),
                "token": Field(kind="string", secret=True, pattern=r"[!-~]{0,256}", default=""),
            },
        ),
        "telegram": Field(
            kind="object",
            fields={
                "token": Field(
                    kind="string",
                    secret=True,
                    pattern=r"([0-9]{1,20}:[A-Za-z0-9_-]{20,100})?",
                    default="",
                ),
                # negative for a group; as text, so that "none" is an empty one
                "chat_id": Field(kind="string", pattern=r"(-?[0-9]{1,16})?", default=""),
                "chat_name": Field(kind="string", maximum=128, default=""),
            },
        ),
    },
)


@dataclass(frozen=True, slots=True)
class NtfyTarget:
    server: str
    topic: str = field(repr=False)
    token: str = field(repr=False, default="")  # empty: none


@dataclass(frozen=True, slots=True)
class TelegramTarget:
    token: str = field(repr=False)
    chat_id: str
    chat_name: str = field(compare=False)  # only to be shown: a new name is no new way


NO_TELEGRAM = TelegramTarget("", "", "")
Target = NtfyTarget | TelegramTarget  # where messages go


@dataclass(frozen=True, slots=True)
class NotificationSettings:
    enabled: bool
    after_minutes: int
    devices: frozenset[str]
    target: NtfyTarget  # the ntfy one, kept while Telegram is chosen
    channel: str = "ntfy"
    telegram: TelegramTarget = NO_TELEGRAM
    backup: bool = True  # tell when a backup fails

    @property
    def active(self) -> Target:
        """Where messages go now."""
        return self.telegram if self.channel == "telegram" else self.target


def server_problem(server: str) -> str | None:
    """What is wrong with the form of a server address, None if nothing is."""
    problem = "notifications_server_invalid"
    if any(c.isspace() or not c.isprintable() for c in server):
        return problem
    try:
        parts = urlsplit(server)
        host, _ = parts.hostname, parts.port  # a port out of range raises
        (host or "").encode("idna")  # as does a name nobody can look up
    except ValueError:
        return problem
    fine = (
        parts.scheme in ("http", "https")
        and host
        and parts.path in ("", "/")
        and not (parts.query or parts.fragment or parts.username or parts.password)
    )
    return None if fine else problem


def _text(value: object) -> str:
    return value.reveal() if isinstance(value, Secret) else str(value)


def notification_checks(config: Mapping) -> list[Issue]:
    """The form of the server, and what the chosen way needs once notifications are on."""
    section = config[SECTION]
    target = section["ntfy"]
    issues = []
    problem = server_problem(target["server"])
    if problem is not None:
        issues.append(Issue((SECTION, "ntfy", "server"), problem))
    if not section["enabled"]:
        return issues
    if section["channel"] == "telegram":
        issues.extend(
            Issue((SECTION, "telegram", name), "notifications_telegram_incomplete")
            for name in ("token", "chat_id")
            if not _text(section["telegram"][name])
        )
    elif not _text(target["topic"]):
        issues.append(Issue((SECTION, "ntfy", "topic"), "notifications_topic_missing"))
    return issues


def chat_as_text(section: Mapping[str, Any]) -> Mapping[str, Any]:
    """The section with a chat written as a whole number turned into text: in YAML a chat id
    is naturally written without quotes."""
    telegram = section.get("telegram")
    chat = telegram.get("chat_id") if isinstance(telegram, Mapping) else None
    if not isinstance(chat, int) or isinstance(chat, bool):
        return section
    return {**section, "telegram": {**telegram, "chat_id": str(chat)}}


def chats_as_text(config: object) -> object:
    """The configuration with the chat of its notifications as text."""
    if not isinstance(config, Mapping) or not isinstance(config.get(SECTION), Mapping):
        return config
    return {**config, SECTION: chat_as_text(config[SECTION])}


def settings_from(section: Mapping) -> NotificationSettings:
    """The settings of a section that was checked and whose secrets are filled in."""
    target, telegram = section["ntfy"], section["telegram"]
    return NotificationSettings(
        enabled=section["enabled"],
        after_minutes=section["after_minutes"],
        devices=frozenset(section["devices"]),
        target=NtfyTarget(target["server"], _text(target["topic"]), _text(target["token"])),
        channel=section["channel"],
        backup=section["backup"],
        telegram=TelegramTarget(
            _text(telegram["token"]), telegram["chat_id"], telegram["chat_name"]
        ),
    )


def resolve_section(raw: object, secrets_path: Path) -> NotificationSettings | None:
    """The settings of the section as a version stores it (None: no section, the defaults);
    None if it cannot be used: a missing secret, a wrong form."""
    from confluxius.config.validation import resolve_stored  # validation imports this module

    data = resolve_stored(raw, secrets_path)
    if data is None:
        return None
    section, issues = validate(NOTIFICATIONS_SCHEMA, data)
    if issues or not isinstance(section, dict) or notification_checks({SECTION: section}):
        return None
    return settings_from(section)
