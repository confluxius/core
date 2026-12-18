import asyncio
from datetime import UTC, datetime

from confluxius.config.notifications import NO_TELEGRAM, NotificationSettings, NtfyTarget
from confluxius.core.clock import FakeClock
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.notify_ntfy import SendError
from confluxius.notify_system import SystemNotices


def _settings(enabled=True, backup=True):
    return NotificationSettings(
        enabled=enabled,
        after_minutes=15,
        devices=frozenset(),
        target=NtfyTarget("https://ntfy.sh", "geheim"),
        telegram=NO_TELEGRAM,
        backup=backup,
    )


class Sender:
    def __init__(self, failures=()):
        self.sent = []
        self.failures = list(failures)

    async def send(self, target, message):
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append((target, message))


def _translator():
    found = Translator()
    found.load_namespace("core", CORE_LOCALES)
    return found


def _notices(sender, settings, clock=None):
    return SystemNotices(
        clock or FakeClock(datetime(2026, 12, 18, 3, 30, tzinfo=UTC)),
        sender,
        lambda: settings,
        language=lambda: "de",
        translator=_translator(),
        gap=0.0,
    )


async def _drain(notices):
    for _ in range(20):
        await asyncio.sleep(0)
    await asyncio.gather(*notices._tasks, return_exceptions=True)


def test_the_texts_name_the_reason_in_words_and_nothing_else():
    notices = _notices(Sender(), _settings())
    failed = notices.message("failed", "target_unreachable")
    assert failed.title == "confluxius: Sicherung fehlgeschlagen"
    assert "Netzlaufwerk" in failed.body
    assert failed.priority == 4
    assert "Protokoll" in notices.message("failed", "Traceback /var/x").body  # unknown: other
    assert notices.message("recovered", None).title == "confluxius: Sicherung läuft wieder"
    copy = notices.message("copy_failed", "copy_auth_failed")
    assert copy.title == "confluxius: Kopie der Sicherung fehlgeschlagen"
    assert "Anmeldung abgelehnt" in copy.body


def test_a_failure_goes_out_over_the_chosen_way():
    sender = Sender()

    async def body():
        notices = _notices(sender, _settings())
        notices.backup_changed("failed", "no_space")
        await _drain(notices)

    asyncio.run(body())
    ((target, message),) = sender.sent
    assert target == NtfyTarget("https://ntfy.sh", "geheim")
    assert "Platz" in message.body


def test_nothing_is_sent_when_notifications_or_the_switch_are_off():
    sender = Sender()

    async def body():
        for settings in (_settings(enabled=False), _settings(backup=False), None):
            notices = _notices(sender, settings)
            notices.backup_changed("failed", "no_space")
            await _drain(notices)

    asyncio.run(body())
    assert sender.sent == []


def test_a_temporary_failure_is_tried_again_a_permanent_one_not():
    temporary = Sender([SendError("unreachable", True)])
    permanent = Sender([SendError("rejected", False)])

    async def body():
        for sender in (temporary, permanent):
            notices = _notices(sender, _settings())
            notices.backup_changed("recovered")
            await _drain(notices)

    asyncio.run(body())
    assert len(temporary.sent) == 1
    assert permanent.sent == []
