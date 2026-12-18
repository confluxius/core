"""The wording of the notifications."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.notify_text import MAX_BODY, message_of, trial_message

BERLIN = ZoneInfo("Europe/Berlin")
START = datetime(2026, 12, 17, 10, 42, tzinfo=UTC)
END = datetime(2026, 12, 17, 11, 20, tzinfo=UTC)
ROOF, SHED = "Wechselrichter Dach", "Wechselrichter Garage"


@pytest.fixture(scope="module")
def translator():
    found = Translator()
    found.load_namespace("core", CORE_LOCALES)
    return found


@pytest.fixture
def write(translator):
    def call(kind, names=(ROOF,), started=START, ended=None, value=None, language="de", now=None):
        return message_of(
            kind,
            names,
            started,
            ended,
            value,
            now=now or ended or started + timedelta(minutes=15),
            zone=BERLIN,
            language=language,
            translator=translator,
        )

    return call


def test_an_outage(write):
    message = write("down", value="2.310 W")
    assert message.title == "⚠ Wechselrichter Dach antwortet nicht"
    assert message.body == "Seit 11:42 Uhr, zuletzt 2.310 W"
    assert message.priority == 4
    assert write("down").body == "Seit 11:42 Uhr"


def test_a_return(write):
    message = write("up", ended=END)
    assert message.title == "✓ Wechselrichter Dach ist wieder da"
    assert message.body == "Ausfall: 11:42 bis 12:20 Uhr (38 Min.)"
    assert message.priority == 3


@pytest.mark.parametrize(
    ("minutes", "text"), [(60, "1 Std."), (65, "1 Std. 5 Min."), (2 * 1440 + 180, "51 Std.")]
)
def test_a_longer_outage(write, minutes, text):
    body = write("up", ended=START + timedelta(minutes=minutes)).body
    assert body.endswith(f"({text})")


def test_a_return_before_the_outage_was_told(write):
    message = write("missed", ended=END)
    assert message.title == "Wechselrichter Dach war nicht erreichbar"
    assert message.body == "Von 11:42 bis 12:20 Uhr (38 Min.)"
    assert message.priority == 3


def test_two_devices(write):
    message = write("down", (ROOF, SHED))
    assert message.title == "⚠ 2 Geräte antworten nicht"
    assert message.body == (
        "Wechselrichter Dach, Wechselrichter Garage. Seit 11:42 Uhr. Alle an derselben Verbindung."
    )
    back = write("up", (ROOF, SHED), ended=END)
    assert back.title == "✓ 2 Geräte sind wieder da"
    assert back.body == f"{ROOF}, {SHED}. Ausfall: 11:42 bis 12:20 Uhr (38 Min.)"
    missed = write("missed", (ROOF, SHED), ended=END)
    assert missed.title == "2 Geräte waren nicht erreichbar"


def test_another_day_is_named(write):
    started = datetime(2026, 12, 16, 22, 50, tzinfo=UTC)
    assert write("down", started=started, now=END).body == "Seit 16.12., 23:50 Uhr"
    body = write("up", started=started, ended=END).body
    assert body == "Ausfall: 16.12., 23:50 bis 12:20 Uhr (12 Std. 30 Min.)"


def test_english(write):
    down = write("down", ("Roof",), value="2,310 W", language="en")
    assert (down.title, down.body) == ("⚠ Roof is not responding", "Since 11:42, last 2,310 W")
    up = write("up", ("Roof",), ended=END, language="en")
    assert (up.title, up.body) == ("✓ Roof is back", "Outage: 11:42 to 12:20 (38 min)")
    missed = write("missed", ("Roof",), ended=END, language="en")
    assert missed.title == "Roof was not reachable"
    old = write("down", started=datetime(2026, 12, 6, 12, 0, tzinfo=UTC), now=END, language="en")
    assert old.body == "Since 6 Dec, 13:00"


def test_many_long_names_fit(write):
    message = write("down", tuple(f"{i} " + "ä" * 120 for i in range(60)))
    assert len(message.body.encode()) <= MAX_BODY == 4000
    assert " weitere. Seit 11:42 Uhr" in message.body
    shown = message.body.split(" und ")[0].count(", ") + 1
    assert f"und {60 - shown} weitere" in message.body


def test_a_name_with_braces_and_line_breaks_stays_one_line(write):
    message = write("down", ("Dach {x}\nzwei",))
    assert message.title == "⚠ Dach {x} zwei antwortet nicht"


def test_the_trial_message(translator):
    assert trial_message("de", translator).title == "confluxius: Testmeldung"
    assert trial_message("en", translator).title == "confluxius: test message"


def test_a_name_with_half_a_character_can_be_sent(write):
    message = write("down", ["Dach\ud83d"])
    assert "Dach?" in message.title.encode().decode()


def test_a_clock_that_is_still_wrong_gives_no_negative_duration(write):
    message = write("up", started=END, ended=START)
    assert message.body == "Ausfall: 12:20 bis 11:42 Uhr (0 Min.)"
