"""Notifications inside the running platform: a simulated device goes silent and comes back."""

import pytest
from net import free_port, wait_until
from test_app import RecordingPlatform, block_value, bus_config, run_app, run_bus_app

from confluxius.simulator.slave import Faults, ModbusSlave

SECTION = "notifications: {enabled: true, devices: [load], ntfy: {topic: geheimthema}}\n"


@pytest.fixture
def sent(monkeypatch):
    """What would have gone to ntfy; the minutes of the settings are short."""
    messages = []

    class Sender:
        def __init__(self, version):
            pass

        async def send(self, target, message):
            messages.append((target.topic, message.title))

    monkeypatch.setattr("confluxius.app.ChannelSender.for_version", Sender)
    monkeypatch.setattr("confluxius.notification_runtime.MINUTE", 0.02)
    monkeypatch.setattr("confluxius.notification_runtime.STEP_SECONDS", 0.05)
    return messages


def configure(tmp_path, section):
    platform, port = RecordingPlatform(tmp_path), free_port()
    bus_config(platform, port)
    path = platform.config_dir / "confluxius.yaml"
    text = path.read_text(encoding="utf-8").replace(
        "response_timeout_seconds: 1.0",
        "response_timeout_seconds: 0.2, device_retry_initial_seconds: 1",
    )
    path.write_text(section + text, encoding="utf-8")
    return platform, port, ModbusSlave(1, holding={i: i for i in range(200)})


def test_a_silent_device_is_reported_and_its_return_too(tmp_path, sent):
    platform, port, slave = configure(tmp_path, SECTION)

    async def during(app):
        # the language would otherwise follow the locale of the machine that runs the test
        app.apply_master({"language": "de"})
        await wait_until(lambda: block_value(app) is not None)
        assert [d.instance for d in app.notifications.devices()] == ["load"]
        slave.faults = Faults(silent=True)
        await wait_until(lambda: len(sent) == 1)
        assert [(o.instance, o.reported) for o in app.notifications.open()] == [("load", True)]
        slave.faults = Faults()
        await wait_until(lambda: len(sent) == 2)

    run_bus_app(platform, port, [slave], during)
    assert sent == [
        ("geheimthema", "⚠ Bus load antwortet nicht"),
        ("geheimthema", "✓ Bus load ist wieder da"),
    ]


def test_a_new_version_applies_without_a_restart(tmp_path, sent):
    platform, port, slave = configure(tmp_path, "")
    (platform.config_dir / "secrets.yaml").write_text('t: "neu"\n', encoding="utf-8")

    async def during(app):
        # the first event of the bus may come before the watch is set up
        await wait_until(lambda: app.notifications is not None)
        assert app.notifications.settings.enabled is False
        ntfy = {"topic": {"$secret": "t"}}
        content = {"notifications": {"enabled": True, "devices": ["load"], "ntfy": ntfy}}
        app._apply_notifications(content)
        assert app.notifications.settings.target.topic == "neu"
        # one that cannot be used changes nothing
        app._apply_notifications({"notifications": {"enabled": "ja"}})
        assert app.notifications.settings.enabled is True
        app._apply_notifications({})
        assert app.notifications.settings.enabled is False

    run_bus_app(platform, port, [slave], during)
    assert sent == []


def test_the_section_of_the_file_wins(tmp_path, sent):
    platform, port, slave = configure(tmp_path, SECTION)

    async def during(app):
        await wait_until(lambda: app.notifications is not None)
        app._apply_notifications({"notifications": {"enabled": False}})
        assert app.notifications.settings.enabled is True

    run_bus_app(platform, port, [slave], during)


def test_nothing_is_watched_in_diagnose_mode(tmp_path, sent):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("nope: 1\n", encoding="utf-8")
    app, _, _, _ = run_app(platform)
    assert app.notifications is None
