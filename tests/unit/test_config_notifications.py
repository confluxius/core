"""The section `notifications` of the configuration."""

import pytest

from confluxius.config import CORE_CROSS_CHECKS, load_config
from confluxius.config.merge import VersionDocument
from confluxius.config.notifications import (
    NtfyTarget,
    TelegramTarget,
    resolve_section,
    server_problem,
    settings_from,
)


def load(tmp_path, text, version=None, secrets=None):
    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    secrets_path = None
    if secrets is not None:
        secrets_path = tmp_path / "secrets.yaml"
        secrets_path.write_text(secrets, encoding="utf-8")
    return load_config(path, secrets_path, cross_checks=CORE_CROSS_CHECKS, version=version)


def section(**over):
    values = {"enabled": True, "ntfy": {"topic": "abc"}}
    values.update(over)
    return VersionDocument(3, {"notifications": values})


def codes(result):
    return [(issue.path, issue.code) for issue in result.issues]


def test_defaults_are_off(tmp_path):
    settings = settings_from(load(tmp_path, "").config["notifications"])
    assert settings.enabled is False
    assert settings.after_minutes == 15
    assert settings.devices == frozenset()
    assert settings.target.server == "https://ntfy.sh"
    assert (settings.target.topic, settings.target.token) == ("", "")


@pytest.mark.parametrize(
    ("minutes", "fine"), [(4, False), (5, True), (1440, True), (1441, False), (7.5, False)]
)
def test_wait_is_5_to_1440(tmp_path, minutes, fine):
    result = load(tmp_path, f"notifications: {{after_minutes: {minutes}}}\n")
    assert (result.issues == []) is fine


@pytest.mark.parametrize(
    ("topic", "fine"), [("a b", False), ("ä", False), ("a" * 65, False), ("a-_9" * 16, True)]
)
def test_topic_form(tmp_path, topic, fine):
    result = load(tmp_path, f"notifications: {{ntfy: {{topic: '{topic}'}}}}\n")
    assert (result.issues == []) is fine


def test_enabled_needs_a_topic(tmp_path):
    result = load(tmp_path, "notifications: {enabled: true}\n")
    assert codes(result) == [(("notifications", "ntfy", "topic"), "notifications_topic_missing")]


@pytest.mark.parametrize(
    "server",
    [
        "",
        "ntfy.sh",
        "ftp://ntfy.sh",
        "https://",
        "https://ntfy.sh/thema",
        "https://ntfy.sh?x=1",
        "https://ntfy.sh#x",
        "https://u:p@ntfy.sh",
        "https://ntfy.sh:99999",
        "https://nt fy.sh",
        "https://[::1",
        "http://a..b",
        "https://" + "a" * 64 + ".lan",
    ],
)
def test_a_wrong_server_is_refused(tmp_path, server):
    assert server_problem(server) == "notifications_server_invalid"
    result = load(tmp_path, f"notifications: {{ntfy: {{server: '{server}'}}}}\n")
    assert codes(result) == [(("notifications", "ntfy", "server"), "notifications_server_invalid")]


@pytest.mark.parametrize(
    "server", ["https://ntfy.sh", "https://ntfy.sh/", "http://192.168.1.5:8080", "http://[fd00::1]"]
)
def test_a_usable_server(server):
    assert server_problem(server) is None


def test_unknown_device_is_no_error(tmp_path):
    result = load(tmp_path, "notifications: {devices: [weg]}\n")
    assert result.issues == []
    assert settings_from(result.config["notifications"]).devices == frozenset({"weg"})


@pytest.mark.parametrize("name", ["topic", "token"])
def test_a_version_with_a_clear_topic_or_token_is_refused(tmp_path, name):
    result = load(tmp_path, "", section(enabled=False, ntfy={name: "offen"}))
    assert codes(result) == [(("notifications", "ntfy", name), "secret_in_clear")]


def test_a_version_with_references_loads(tmp_path):
    result = load(
        tmp_path, "", section(ntfy={"topic": {"$secret": "t"}}), secrets='t: "geheimes-thema"\n'
    )
    assert settings_from(result.config["notifications"]).target.topic == "geheimes-thema"


def test_resolve_section_reads_references(tmp_path):
    path = tmp_path / "secrets.yaml"
    path.write_text('t: "thema"\nk: "tk_1"\n', encoding="utf-8")
    raw = {
        "enabled": True,
        "devices": ["a"],
        "ntfy": {"topic": {"$secret": "t"}, "token": {"$secret": "k"}},
    }
    settings = resolve_section(raw, path)
    assert settings.enabled and settings.devices == {"a"}
    assert (settings.target.topic, settings.target.token) == ("thema", "tk_1")


def test_resolve_section_without_the_secret_is_none(tmp_path):
    raw = {"enabled": True, "ntfy": {"topic": {"$secret": "t"}}}
    assert resolve_section(raw, tmp_path / "secrets.yaml") is None


@pytest.mark.parametrize("raw", ["text", {"enabled": "ja"}, {"enabled": True}])
def test_resolve_section_of_something_unusable_is_none(tmp_path, raw):
    assert resolve_section(raw, tmp_path / "secrets.yaml") is None


def test_resolve_section_of_nothing_is_off(tmp_path):
    assert resolve_section(None, tmp_path / "secrets.yaml").enabled is False


def test_repr_hides_topic_and_token(tmp_path):
    text = "notifications: {ntfy: {topic: geheimthema, token: tk_geheim}}\n"
    shown = repr(settings_from(load(tmp_path, text).config["notifications"]))
    assert "geheim" not in shown


TOKEN = "123456:" + "A" * 35


def test_the_way_is_ntfy_unless_named(tmp_path):
    settings = settings_from(load(tmp_path, "").config["notifications"])
    assert settings.channel == "ntfy"
    assert isinstance(settings.active, NtfyTarget)
    assert settings.telegram == TelegramTarget("", "", "")


def test_an_unknown_way_is_refused(tmp_path):
    result = load(tmp_path, "notifications: {channel: mail}\n")
    assert result.issues


@pytest.mark.parametrize(
    ("token", "fine"),
    [
        (TOKEN, True),
        ("123456:" + "a-_9" * 6, True),
        ("abc:" + "A" * 35, False),
        ("123456" + "A" * 35, False),
        ("123456:" + "A" * 19, False),
        ("123456:" + "Ä" * 35, False),
    ],
)
def test_token_form(tmp_path, token, fine):
    result = load(tmp_path, f"notifications: {{telegram: {{token: '{token}'}}}}\n")
    assert (result.issues == []) is fine


@pytest.mark.parametrize(
    ("chat", "fine"), [("123", True), ("-1001234567890", True), ("12a", False), ("1" * 17, False)]
)
def test_chat_id_form(tmp_path, chat, fine):
    result = load(tmp_path, f"notifications: {{telegram: {{chat_id: '{chat}'}}}}\n")
    assert (result.issues == []) is fine


def test_a_chat_id_written_as_a_number_is_taken_as_text(tmp_path):
    text = (
        "notifications: {enabled: true, channel: telegram, "
        f"telegram: {{token: '{TOKEN}', chat_id: -1001234567890}}}}\n"
    )
    result = load(tmp_path, text)
    assert result.issues == []
    assert settings_from(result.config["notifications"]).telegram.chat_id == "-1001234567890"


def test_a_chat_id_that_is_no_whole_number_is_refused(tmp_path):
    for chat in ("1.5", "true"):
        result = load(tmp_path, f"notifications: {{telegram: {{chat_id: {chat}}}}}\n")
        assert result.issues != [], chat


def test_telegram_needs_token_and_chat_but_no_topic(tmp_path):
    result = load(tmp_path, "notifications: {enabled: true, channel: telegram}\n")
    assert codes(result) == [
        (("notifications", "telegram", "token"), "notifications_telegram_incomplete"),
        (("notifications", "telegram", "chat_id"), "notifications_telegram_incomplete"),
    ]


def test_telegram_switched_off_needs_nothing(tmp_path):
    assert load(tmp_path, "notifications: {channel: telegram}\n").issues == []


def test_telegram_settings(tmp_path):
    text = (
        "notifications: {enabled: true, channel: telegram, "
        f"telegram: {{token: '{TOKEN}', chat_id: '-42', chat_name: Familie}}}}\n"
    )
    settings = settings_from(load(tmp_path, text).config["notifications"])
    assert settings.active == TelegramTarget(TOKEN, "-42", "Familie")
    assert TOKEN not in repr(settings)


def test_a_version_with_a_clear_telegram_token_is_refused(tmp_path):
    result = load(tmp_path, "", section(enabled=False, ntfy={}, telegram={"token": TOKEN}))
    assert codes(result) == [(("notifications", "telegram", "token"), "secret_in_clear")]


def test_resolve_section_reads_the_telegram_token(tmp_path):
    path = tmp_path / "secrets.yaml"
    path.write_text(f'tg: "{TOKEN}"\n', encoding="utf-8")
    raw = {
        "enabled": True,
        "channel": "telegram",
        "telegram": {"token": {"$secret": "tg"}, "chat_id": "7", "chat_name": "Stefan"},
    }
    assert resolve_section(raw, path).active == TelegramTarget(TOKEN, "7", "Stefan")
