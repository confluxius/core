"""The connection test of the wizard for an unverified profile: the real probe against a simulated
device, then the answer of the setup service with its `profile_check` block. The wizard itself
offers only serial ports; a TCP resource stands in because a simulator needs no serial port."""

import asyncio
import shutil

from test_reading_end_to_end import QuietPlatform, example_plugins, free_port

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import SystemClock
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.probe import probe_instance
from confluxius.setup_service import PROBE_INSTANCE, PROBE_RESOURCE, ProbePlatform, SetupService
from confluxius.simulator.slave import Faults, ModbusSlave
from confluxius.simulator.tcp import serve_tcp

NORMAL = {30775: 500, 30776: 1, 40100: 1000}


class CountingSlave(ModbusSlave):
    """Remembers the function codes it was asked for."""

    functions: list[int]

    def handle(self, pdu):
        self.functions.append(pdu[0] if pdu else 0)
        return super().handle(pdu)


def plugin_root(tmp_path, verification):
    root = tmp_path / "plugins"
    shutil.copytree(example_plugins() / "example_device", root / "example_device")
    profile = root / "example_device" / "profiles" / "ex_1000.yaml"
    text = profile.read_text(encoding="utf-8")
    profile.write_text(text.replace("verification: field_tested", f"verification: {verification}"))
    return root


def answer_of(tmp_path, holding, *, faults=None, verification="unverified"):
    """The service answer for the example device against a simulator; also the function codes."""
    root = plugin_root(tmp_path, verification)
    platform = QuietPlatform(tmp_path)
    port = free_port()
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT, root])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=True)
    service = SetupService(
        candidates=lambda: candidates,
        ports=lambda: asyncio.sleep(0, result=[]),
        settings=lambda: {
            "language": "de",
            "location": {"timezone": "Europe/Berlin"},
            "plugins": {"search_paths": [root.as_posix()]},
        },
        clock=SystemClock(),
        platform=platform,
        translator=translator,
    )
    resource = {
        "id": PROBE_RESOURCE,
        "kind": "tcp",
        "host": "127.0.0.1",
        "port": port,
        "adapter": "modbus_tcp",
        "response_timeout_seconds": 0.5,
    }
    entry = {
        "id": PROBE_INSTANCE,
        "plugin": "example_device",
        "settings": {"serial": "sn9"},
        "profile": "ex_1000",
        "variant": "modbus",
        "connection": {"resource": PROBE_RESOURCE, "address": 1},
    }
    temp = tmp_path / "throwaway"
    (temp / "config").mkdir(parents=True)
    (temp / "data").mkdir()
    config_file = temp / "config" / "confluxius.yaml"
    config_file.write_text(service._config_text(resource, entry), encoding="utf-8")
    slave = CountingSlave(1, holding=dict(holding), faults=faults)
    slave.functions = []

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port)
        try:
            return await probe_instance(
                ProbePlatform(platform, temp / "config", temp / "data"),
                config_file,
                PROBE_INSTANCE,
                clock=SystemClock(),
                probe_seconds=5.0,
            )
        finally:
            server.close()
            await server.wait_closed()

    code, body = asyncio.run(scenario())
    candidate = next(c for c in candidates if c.manifest and c.manifest.id == "example_device")
    return service._answer(code, body, candidate, "ex_1000", "modbus"), slave.functions


def rows(answer):
    return {row["point"]: row for row in answer["profile_check"]["points"]}


def test_probe_of_an_unverified_profile_lists_points_with_verdicts(tmp_path):
    answer, _ = answer_of(tmp_path, NORMAL)
    block = answer["profile_check"]
    assert answer["ok"] is True and block["required"] is True and block["problem"] is None
    assert block["profile"] == "ex_1000" and block["variant"] == "modbus"
    assert len(block["content_hash"]) == 64
    assert rows(answer)["ac_power"] == {
        "point": "ac_power",
        "raw": "500",
        "value": "5000",
        "unit": "W",
        "verdict": "plausible",
        "comparable": True,
    }
    assert "power_scale" not in rows(answer)  # a helper is no measurement


def test_a_value_beyond_the_limits_is_shown_and_not_comparable(tmp_path):
    answer, _ = answer_of(tmp_path, {**NORMAL, 30775: 20000})
    row = rows(answer)["ac_power"]
    assert (row["verdict"], row["comparable"], row["raw"]) == ("out_of_range", False, "20000")
    assert row["value"] == "200000"


def test_an_invalid_marker_is_named(tmp_path):
    answer, _ = answer_of(tmp_path, {**NORMAL, 30775: 0x8000})
    assert rows(answer)["ac_power"]["verdict"] == "invalid_value"
    assert rows(answer)["ac_power"]["comparable"] is False


def test_a_silent_device_gives_the_problem_no_answer(tmp_path):
    answer, _ = answer_of(tmp_path, NORMAL, faults=Faults(silent=True))
    block = answer["profile_check"]
    assert answer["ok"] is False and block["problem"] == "no_answer"
    assert not any(row["comparable"] for row in block["points"])


def test_a_device_without_the_registers_gives_the_problem_address_rejected(tmp_path):
    answer, _ = answer_of(tmp_path, {1: 1})
    block = answer["profile_check"]
    assert block["problem"] == "address_rejected"
    assert all(row["verdict"] == "not_read" for row in block["points"])


def test_all_zero_values_have_no_comparable_point(tmp_path):
    answer, _ = answer_of(tmp_path, {30775: 0, 30776: 1, 40100: 0})
    assert answer["profile_check"]["problem"] is None
    assert not any(row["comparable"] for row in answer["profile_check"]["points"])


def test_the_probe_only_reads(tmp_path):
    _, functions = answer_of(tmp_path, NORMAL)
    assert functions and set(functions) <= {3, 4}


def test_a_verified_profile_has_no_profile_check_block(tmp_path):
    answer, _ = answer_of(tmp_path, NORMAL, verification="field_tested")
    assert answer["ok"] is True
    assert "profile_check" not in answer
