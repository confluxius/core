"""The wording of a notification: what happened to which device, and when.

The texts go to a service on the internet: no address, no serial number, no id of an
integration and no text of an error belongs in them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Literal

from confluxius.core.levels import LevelNotice
from confluxius.i18n import Translator

Kind = Literal["down", "up", "missed", "level"]

MAX_BODY = 4000  # bytes; ntfy takes 4096
MAX_NAME = 100
_PRIORITY = {"down": 4}
LATE = timedelta(minutes=10)  # a message about a level tells the time from here on
_NAMES_BYTES = MAX_BODY - 400  # the rest of the text is far shorter than that


@dataclass(frozen=True, slots=True)
class Message:
    title: str
    body: str
    priority: int = 3


class _Writer:
    def __init__(self, now: datetime, zone: tzinfo, language: str, translator: Translator) -> None:
        self._today = now.astimezone(zone).date()
        self._zone = zone
        self._language = language
        self._translator = translator

    def text(self, key: str, **params: object) -> str:
        return self._translator.translate(f"core.notify.{key}", self._language, **params)

    def time(self, moment: datetime) -> str:
        local = moment.astimezone(self._zone)
        clock = f"{local:%H:%M}"
        if local.date() == self._today:
            return clock
        month = self.text(f"month.{local.month}")
        return self.text("other_day", day=local.day, month=month, time=clock)

    def duration(self, started: datetime, ended: datetime) -> str:
        hours, minutes = divmod(max(0, int((ended - started).total_seconds())) // 60, 60)
        parts = []
        if hours:
            parts.append(self.text("hours", count=hours))
        if minutes or not hours:
            parts.append(self.text("minutes", count=minutes))
        return " ".join(parts)

    def names(self, names: Sequence[str]) -> str:
        """The names in one line, as many as fit; then how many are left out."""
        shown: list[str] = []
        size = 0
        for name in names:
            size += len(name.encode()) + 2
            if size > _NAMES_BYTES:
                break
            shown.append(name)
        listed = ", ".join(shown)
        left = len(names) - len(shown)
        return listed if not left else self.text("and_more", names=listed, count=left)


def _clean(name: str) -> str:
    whole = name.encode(errors="replace").decode()  # half a character cannot be sent
    return " ".join(whole.split())[:MAX_NAME]


def message_of(
    kind: Kind,
    names: Sequence[str],
    started: datetime,
    ended: datetime | None,
    last_value: str | None,
    *,
    now: datetime,
    zone: tzinfo,
    language: str,
    translator: Translator,
) -> Message:
    """The message about an outage (`down`), its end (`up`), or both in one (`missed`)."""
    write = _Writer(now, zone, language, translator)
    clean = [_clean(name) for name in names]
    several = len(clean) > 1
    number = "many" if several else "one"
    title = write.text(f"{kind}.title.{number}", name=clean[0], count=len(clean))
    if ended is None:
        when = write.text("since", time=write.time(started))
        if last_value is not None:
            when = write.text("with_value", text=when, value=last_value)
    else:
        when = write.text(
            f"{kind}.when",
            start=write.time(started),
            end=write.time(ended),
            duration=write.duration(started, ended),
        )
    if several:
        listed = write.names(clean)
        key = "down.many" if kind == "down" else "back.many"
        when = write.text(key, names=listed, text=when)
    return Message(title, when, _PRIORITY.get(kind, 3))


def _number(text: str, language: str) -> str:
    """Without a needless `.0`, and with the decimal comma where it is used."""
    number = text.removesuffix(".0")
    return number.replace(".", ",") if language == "de" else number


def level_message(
    notice: LevelNotice,
    *,
    at: datetime,
    now: datetime,
    zone: tzinfo,
    language: str,
    translator: Translator,
) -> Message:
    """The message about a battery group that deviates from its shunt, or no longer does."""
    write = _Writer(now, zone, language, translator)
    over = notice.level == "ok"
    params: dict[str, object] = {
        "limit": _number(notice.limit, language),
        "minutes": notice.minutes,
        "shunt": _clean(notice.reference_name) or write.text("level.shunt"),
    }
    key = "over" if over else "lasts"
    if notice.reference is None or notice.soc is None or notice.deviation is None:
        body = write.text(f"level.{key}.bare", **params)
    else:
        params["reference"] = _number(notice.reference, language)
        params["soc"] = _number(notice.soc, language)
        params["deviation"] = _number(notice.deviation.removeprefix("-"), language)
        if not over:
            key = "less" if notice.deviation.startswith("-") else "more"
        body = write.text(f"level.{key}", **params)
    if now - at > LATE:
        body = write.text("level.late", text=body, time=write.time(at))
    title = write.text(f"level.title.{notice.level}", name=_clean(notice.name))
    return Message(title, body, 4 if notice.level == "warning" else 3)


def trial_message(language: str, translator: Translator) -> Message:
    def text(key: str) -> str:
        return translator.translate(f"core.notify.trial.{key}", language)

    return Message(text("title"), text("body"))
