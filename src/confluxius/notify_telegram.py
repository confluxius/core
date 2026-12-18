"""Messages over Telegram, and the search for the chat they go to.

The token stands in the address of every request (`/bot<token>/…`). No error of a request is
kept or logged with its text, and no answer of Telegram goes into an error: an error is a code.
The search reads the messages to the bot without confirming them, so another program at the
same bot loses none."""

from __future__ import annotations

import http.client
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from confluxius.config.notifications import TelegramTarget
from confluxius.notify_http import request_json
from confluxius.notify_ntfy import SendError
from confluxius.notify_text import Message

API = "https://api.telegram.org"
MAX_TEXT = 4096
KINDS = ("private", "group", "supergroup")  # channels are not offered

Request = Callable[[str, Mapping[str, str], bytes], Awaitable[tuple[int, bytes]]]


@dataclass(frozen=True, slots=True)
class Bot:
    username: str
    name: str


@dataclass(frozen=True, slots=True)
class Chat:
    id: str
    kind: str
    name: str


def _answer(content: bytes) -> Mapping[str, Any]:
    try:
        answer = json.loads(content)
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def _parameter(answer: Mapping[str, Any], name: str) -> object:
    parameters = answer.get("parameters")
    return parameters.get(name) if isinstance(parameters, dict) else None


def _judge(status: int, answer: Mapping[str, Any]) -> SendError:
    """The error of an answer that is no success."""
    if status in (401, 404):  # 404: no bot has this token
        return SendError("notifications_token_invalid", False)
    if status == 400:
        moved = _parameter(answer, "migrate_to_chat_id") is not None
        return SendError(
            "notifications_chat_moved" if moved else "notifications_chat_missing", False
        )
    if status == 429:
        wait = _parameter(answer, "retry_after")
        seconds = float(wait) if isinstance(wait, int | float) and wait > 0 else None
        return SendError("notifications_busy", True, retry_after=seconds)
    if status >= 500:
        return SendError("notifications_unreachable", True)
    known = {403: "notifications_chat_blocked", 409: "notifications_bot_in_use"}
    if status in known:
        return SendError(known[status], False)
    # a success without its result: Telegram may answer properly again
    return SendError("notifications_rejected", 200 <= status < 300)


def _text(message: Message) -> str:
    text = f"{message.title}\n\n{message.body}" if message.body else message.title
    return text[:MAX_TEXT]


def _name(chat: Mapping[str, Any]) -> str:
    if chat.get("type") == "private":
        name = " ".join(str(chat[k]) for k in ("first_name", "last_name") if chat.get(k))
        return name or f"@{chat.get('username', '')}"
    return str(chat.get("title", ""))


# what the bot is in a chat after it was removed from it, or blocked in a private one
GONE = ("left", "kicked")


def _chat_of(update: object) -> tuple[Chat, bool] | None:
    """The chat an update came from, if it is one that may be chosen, and whether the bot has
    left it since."""
    if not isinstance(update, dict):
        return None
    for kind in ("message", "my_chat_member"):
        body = update.get(kind)
        chat = body.get("chat") if isinstance(body, dict) else None
        if isinstance(chat, dict) and chat.get("type") in KINDS and isinstance(chat.get("id"), int):
            member = body.get("new_chat_member") if isinstance(body, dict) else None
            gone = isinstance(member, dict) and member.get("status") in GONE
            return Chat(str(chat["id"]), str(chat["type"]), _name(chat)), gone
    return None


class TelegramSender:
    def __init__(self, version: str, *, request: Request = request_json, api: str = API) -> None:
        self._agent = f"confluxius/{version}"
        self._request = request
        self._api = api

    async def check(self, target: TelegramTarget) -> None:
        """Raise `SendError` if the token is no bot's; nothing is sent."""
        await self._call(target.token, "getMe", {})

    async def send(self, target: TelegramTarget, message: Message) -> None:
        """Hand the message to Telegram, or raise `SendError`."""
        if not target.chat_id:
            raise SendError("notifications_chat_missing", False)
        content = {"chat_id": int(target.chat_id), "text": _text(message)}
        await self._call(target.token, "sendMessage", content)

    async def chats(self, token: str) -> tuple[Bot, list[Chat]]:
        """The bot of the token, and the chats that wrote to it lately, the newest first."""
        me = await self._call(token, "getMe", {})
        me = me if isinstance(me, dict) else {}
        bot = Bot(str(me.get("username", "")), str(me.get("first_name", "")))
        # no offset: nothing is confirmed
        updates = await self._call(
            token, "getUpdates", {"allowed_updates": ["message", "my_chat_member"]}
        )
        # the newest update of a chat decides: one the bot has left is not offered
        found: dict[str, Chat | None] = {}
        for update in reversed(updates if isinstance(updates, list) else []):
            seen = _chat_of(update)
            if seen is not None:
                chat, gone = seen
                found.setdefault(chat.id, None if gone else chat)
        return bot, [chat for chat in found.values() if chat is not None]

    async def _call(self, token: str, method: str, content: Mapping[str, object]) -> object:
        """The result of one method of the Bot API."""
        if not token:
            raise SendError("notifications_token_invalid", False)
        headers = {"Content-Type": "application/json", "User-Agent": self._agent}
        body = json.dumps(content, ensure_ascii=False).encode()
        reply = await self._ask(f"{self._api}/bot{token}/{method}", headers, body)
        if reply is None:
            # raised outside the handler: the error may quote the address, and the address
            # holds the token, so it must not even be the hidden context
            raise SendError("notifications_unreachable", True)
        status, raw = reply
        answer = _answer(raw)
        if 200 <= status < 300 and answer.get("ok") is True and "result" in answer:
            return answer["result"]
        raise _judge(status, answer)

    async def _ask(
        self, url: str, headers: Mapping[str, str], body: bytes
    ) -> tuple[int, bytes] | None:
        """The answer to one request; None if there was none."""
        try:
            return await self._request(url, headers, body)
        except (OSError, ValueError, http.client.HTTPException):
            return None
