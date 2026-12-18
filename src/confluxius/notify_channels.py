"""The sender that hands a message to the way its target names: ntfy or Telegram."""

from __future__ import annotations

from typing import Generic, Protocol, TypeVar

from confluxius.config.notifications import NtfyTarget, Target, TelegramTarget
from confluxius.notify_ntfy import NtfySender
from confluxius.notify_telegram import Bot, Chat, TelegramSender
from confluxius.notify_text import Message

T_contra = TypeVar("T_contra", contravariant=True)


class _Way(Protocol, Generic[T_contra]):
    async def send(self, target: T_contra, message: Message) -> None: ...

    async def check(self, target: T_contra) -> None: ...


class _Telegram(_Way[TelegramTarget], Protocol):
    async def chats(self, token: str) -> tuple[Bot, list[Chat]]: ...


class ChannelSender:
    def __init__(self, *, ntfy: _Way[NtfyTarget], telegram: _Telegram) -> None:
        self.ntfy = ntfy
        self.telegram = telegram

    @classmethod
    def for_version(cls, version: str) -> ChannelSender:
        return cls(ntfy=NtfySender(version), telegram=TelegramSender(version))

    async def send(self, target: Target, message: Message) -> None:
        if isinstance(target, TelegramTarget):
            await self.telegram.send(target, message)
        else:
            await self.ntfy.send(target, message)

    async def chats(self, token: str) -> tuple[Bot, list[Chat]]:
        return await self.telegram.chats(token)

    async def check(self, target: Target) -> None:
        if isinstance(target, TelegramTarget):
            await self.telegram.check(target)
        else:
            await self.ntfy.check(target)
