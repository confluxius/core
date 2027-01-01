"""What a plugin instance keeps over a restart."""

import asyncio
import logging
import os
import threading

import pytest
from test_source_watch import World

from confluxius.core.catalog import default_catalog
from confluxius.plugin_api import EntityDescription, EntityType, PluginError
from confluxius.plugins import instance_memory
from confluxius.plugins.instance_memory import InstanceMemory


def memory(tmp_path):
    kept = InstanceMemory(tmp_path / "instance-memory.json")
    kept.load()
    return kept


def with_memory(kept):
    context = World().context("bank", "battery_group")
    context._memory = kept
    return context


def test_survives_a_restart(tmp_path):
    kept = memory(tmp_path)
    assert kept.get("bank") == {}
    asyncio.run(kept.put("bank", {"level": "warning"}))
    assert memory(tmp_path).get("bank") == {"level": "warning"}
    assert (tmp_path / "instance-memory.json").stat().st_mode & 0o777 == 0o600


def test_written_only_when_changed_and_outside_the_event_loop(tmp_path, monkeypatch):
    threads = []
    replace = os.replace

    def noted(*args):
        threads.append(threading.current_thread())
        replace(*args)

    monkeypatch.setattr(instance_memory.os, "replace", noted)

    async def body():
        kept = memory(tmp_path)
        await kept.put("bank", {"a": 1})
        await kept.put("bank", {"a": 1})

    asyncio.run(body())
    assert len(threads) == 1 and threads[0] is not threading.main_thread()


def test_two_instances_at_the_same_time(tmp_path):
    async def body():
        kept = memory(tmp_path)
        await asyncio.gather(*(kept.put(f"i{n}", {"n": n}) for n in range(20)))

    asyncio.run(body())
    kept = memory(tmp_path)
    assert [kept.get(f"i{n}") for n in range(20)] == [{"n": n} for n in range(20)]


@pytest.mark.parametrize(
    "text", ["{", "[]", '{"version": 2, "instances": {}}', '{"version": 1, "instances": {"a": 3}}']
)
def test_a_broken_file_counts_as_empty(tmp_path, caplog, text):
    (tmp_path / "instance-memory.json").write_text(text, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        kept = memory(tmp_path)
    assert kept.get("a") == {}
    assert len(caplog.records) == 1 and text not in caplog.text
    asyncio.run(kept.put("a", {"x": 1}))
    assert memory(tmp_path).get("a") == {"x": 1}


def test_a_full_disk_stops_nothing(tmp_path, monkeypatch, caplog):
    def full(*_args):
        raise OSError(28, "no space")

    kept = memory(tmp_path)
    with monkeypatch.context() as patched, caplog.at_level(logging.WARNING):
        patched.setattr(instance_memory.os, "replace", full)
        asyncio.run(kept.put("a", {"x": 1}))
        asyncio.run(kept.put("a", {"x": 2}))
    assert kept.get("a") == {"x": 2}
    assert len(caplog.records) == 1
    asyncio.run(kept.put("a", {"x": 2}))  # the same again: now it can be written
    assert memory(tmp_path).get("a") == {"x": 2}


def test_dropped(tmp_path):
    kept = memory(tmp_path)
    asyncio.run(kept.put("a", {"x": 1}))
    asyncio.run(kept.drop("a"))
    asyncio.run(kept.drop("never there"))
    assert memory(tmp_path).get("a") == {}


def test_a_plugin_remembers(tmp_path):
    kept = memory(tmp_path)
    context = with_memory(kept)
    data = {"level": "hint"}
    asyncio.run(context.remember(data))
    data["level"] = "changed later"
    assert context.remembered() == {"level": "hint"}
    context.close()
    with pytest.raises(PluginError) as closed:
        asyncio.run(context.remember({}))
    assert closed.value.code == "closed"


@pytest.mark.parametrize("data", [{"x": "a" * 4096}, {"x": object()}, {"x": float("nan")}])
def test_what_cannot_be_kept_is_refused(tmp_path, data):
    kept = memory(tmp_path)
    context = with_memory(kept)
    asyncio.run(context.remember({"a": 1}))
    with pytest.raises(PluginError) as refused:
        asyncio.run(context.remember(data))
    assert refused.value.code == "invalid_parameter"
    assert context.remembered() == {"a": 1}


def test_without_a_place_to_keep_it_nothing_breaks():
    """A probe of the wizard has none: it changes nothing."""
    context = with_memory(None)
    asyncio.run(context.remember({"a": 1}))
    assert context.remembered() == {}


def test_ampere_hours():
    def problem(measurement_class):
        entity = EntityDescription(
            point="x",
            name="x",
            entity_type=EntityType.SENSOR,
            measurement_class=measurement_class,
            unit="Ah",
        )
        return World().context("a", "b").check_entity(entity)

    assert default_catalog().units.get("Ah") == "Ah"
    assert problem("other") is None
    assert problem("energy") is not None
