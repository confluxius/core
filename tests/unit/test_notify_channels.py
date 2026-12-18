"""The sender that hands a message to the way its target names."""

import asyncio

from confluxius.config.notifications import NtfyTarget, TelegramTarget
from confluxius.notify_channels import ChannelSender
from confluxius.notify_text import Message

NTFY = NtfyTarget("https://ntfy.sh", "thema")
TELEGRAM = TelegramTarget("1:" + "a" * 30, "7", "Stefan")


class Way:
    def __init__(self, name, seen):
        self.name, self.seen = name, seen

    async def send(self, target, message):
        self.seen.append((self.name, "send", target))

    async def check(self, target):
        self.seen.append((self.name, "check", target))


def test_each_target_goes_its_way():
    seen = []
    sender = ChannelSender(ntfy=Way("ntfy", seen), telegram=Way("telegram", seen))

    async def scenario():
        await sender.send(TELEGRAM, Message("t", "b"))
        await sender.check(NTFY)
        await sender.send(NTFY, Message("t", "b"))
        await sender.check(TELEGRAM)

    asyncio.run(scenario())
    assert seen == [
        ("telegram", "send", TELEGRAM),
        ("ntfy", "check", NTFY),
        ("ntfy", "send", NTFY),
        ("telegram", "check", TELEGRAM),
    ]


def test_the_real_ways_by_default():
    sender = ChannelSender.for_version("1.2.3")
    assert type(sender.ntfy).__name__ == "NtfySender"
    assert type(sender.telegram).__name__ == "TelegramSender"
