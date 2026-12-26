"""Two meters on one multicast group inside the running platform: the one that goes silent is
reported although the other keeps sending."""

import asyncio
import sys
from pathlib import Path

from net import wait_until
from test_app import RecordingPlatform, run_app
from test_app_notifications import sent  # noqa: F401 - the fixture

from confluxius import platform_connections
from confluxius.core.clock import SystemClock
from confluxius.transports.memory import MemoryDatagramTransport

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "src/confluxius/integrations/sma_energy_meter/tests"),
)
from packets import build_packet

CONFIG = """
notifications: {enabled: true, devices: [keller, dach], ntfy: {topic: geheimthema}}
resources:
  - {id: multicast_9522, kind: multicast, group: 239.12.255.254, port: 9522}
integrations:
  - id: keller
    plugin: sma_energy_meter
    title: Zähler Keller
    connection: {resource: multicast_9522, address: "1900000001"}
  - id: dach
    plugin: sma_energy_meter
    title: Zähler Dach
    connection: {resource: multicast_9522, address: "1900000002"}
"""


def test_a_silent_meter_is_reported_while_the_other_one_sends(tmp_path, monkeypatch, sent):  # noqa: F811
    link = MemoryDatagramTransport(
        SystemClock(), keys=frozenset({"multicast:239.12.255.254:9522:"})
    )
    monkeypatch.setattr(
        platform_connections, "create_transports", lambda entry, clock, resolver: [link]
    )
    # long enough that the start of the platform is no outage
    monkeypatch.setattr("confluxius.notification_runtime.MINUTE", 0.2)
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(CONFIG, encoding="utf-8")
    sending = {1900000001, 1900000002}

    async def send():
        while True:
            for serial in sorted(sending):
                link.push(build_packet(serial, {(1, 4): 1000}))
            await asyncio.sleep(0.1)

    async def during(app):
        app.apply_master({"language": "de"})
        # the platform loads the plugin under a module name of its own
        (plugin,) = (
            c.plugin_class
            for c in app.plugins.candidates()
            if c.manifest and c.manifest.id == "sma_energy_meter"
        )
        monkeypatch.setattr(sys.modules[plugin.__module__], "DEVICE_ABSENCE", 1.0)
        sender = asyncio.create_task(send())
        try:
            await wait_until(lambda: len(app.states.all()) == 2)
            sending.discard(1900000001)
            await wait_until(lambda: len(sent) == 1)
            assert [o.instance for o in app.notifications.open()] == ["keller"]
            sending.add(1900000001)
            await wait_until(lambda: len(sent) == 2)
        finally:
            sender.cancel()

    run_app(platform, during)
    assert sent == [
        ("geheimthema", "⚠ Zähler Keller antwortet nicht"),
        ("geheimthema", "✓ Zähler Keller ist wieder da"),
    ]
