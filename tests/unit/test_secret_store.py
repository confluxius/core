"""The secrets file the wizard writes: atomic, one entry at a time, rights restricted."""

import asyncio

import pytest
import yaml

from confluxius.config.secret_store import SecretStore


def store_of(tmp_path, protected=None):
    return SecretStore(
        tmp_path / "secrets.yaml", protected.append if protected is not None else lambda path: None
    )


def read(tmp_path):
    return yaml.safe_load((tmp_path / "secrets.yaml").read_text(encoding="utf-8")) or {}


def test_put_creates_the_file_and_replaces_an_entry(tmp_path):
    store = store_of(tmp_path)
    asyncio.run(store.put("dev_password", "eins"))
    asyncio.run(store.put("dev_password", "zwei"))
    assert read(tmp_path) == {"dev_password": "zwei"}


def test_remove_keeps_the_other_entries_and_a_valid_file(tmp_path):
    (tmp_path / "secrets.yaml").write_text("alt: bleibt\n", encoding="utf-8")
    store = store_of(tmp_path)
    asyncio.run(store.put("dev_password", "x"))
    asyncio.run(store.remove("dev_password"))
    assert read(tmp_path) == {"alt": "bleibt"}
    asyncio.run(store.remove("alt"))
    assert read(tmp_path) == {}
    asyncio.run(store.remove("fehlt"))  # no entry, no file problem


@pytest.mark.parametrize("value", ["a\U0001f600b", "\U0010ffff", "\\ud83d\\ude00", "ä\u2028\x7f"])
def test_every_character_comes_back(tmp_path, value):
    asyncio.run(store_of(tmp_path).put("x", value))
    assert read(tmp_path) == {"x": value}


def test_remove_without_a_file_does_nothing(tmp_path):
    asyncio.run(store_of(tmp_path).remove("x"))
    assert not (tmp_path / "secrets.yaml").exists()


def test_two_puts_at_once_lose_nothing(tmp_path):
    store = store_of(tmp_path)

    async def both():
        await asyncio.gather(store.put("a_password", "1"), store.put("b_password", "2"))

    asyncio.run(both())
    assert read(tmp_path) == {"a_password": "1", "b_password": "2"}


def test_the_rights_are_restricted_on_every_write(tmp_path):
    protected = []
    store = store_of(tmp_path, protected)
    asyncio.run(store.put("a_password", "1"))
    asyncio.run(store.remove("a_password"))
    assert protected == [tmp_path / "secrets.yaml"] * 2


def test_special_characters_survive(tmp_path):
    store = store_of(tmp_path)
    value = "pa: ss'\"#{x}\n zwei ü"
    asyncio.run(store.put("dev_password", value))
    assert read(tmp_path)["dev_password"] == value


@pytest.mark.parametrize("name", ["", "A", "1a", "a-b", "a b", "x" * 65, "ä"])
def test_an_invalid_name_is_refused(tmp_path, name):
    with pytest.raises(ValueError, match="secret name"):
        asyncio.run(store_of(tmp_path).put(name, "x"))
    assert not (tmp_path / "secrets.yaml").exists()


@pytest.mark.parametrize("value", ["ab cd: x", "ab\x85cd", "a b", "ab\x7fcd", "ä\r\nx: y"])
def test_exotic_characters_neither_inject_lines_nor_break_the_file(tmp_path, value):
    from confluxius.config.loader import load_yaml

    store = store_of(tmp_path)
    asyncio.run(store.put("a_password", value))
    asyncio.run(store.put("b_password", "x"))
    assert read(tmp_path) == {"a_password": value, "b_password": "x"}
    asyncio.run(store.remove("b_password"))
    assert read(tmp_path) == {"a_password": value}
    assert load_yaml(tmp_path / "secrets.yaml", quote_problem=False).data == {"a_password": value}


def test_put_new_never_takes_a_name_that_exists_and_says_which_it_used(tmp_path):
    (tmp_path / "secrets.yaml").write_text(
        "dev_password: hand\ndev_password_2: auch\n", encoding="utf-8"
    )
    store = store_of(tmp_path)
    name = asyncio.run(store.put_new("dev_password", "neu"))
    assert name == "dev_password_3"
    assert read(tmp_path) == {
        "dev_password": "hand",
        "dev_password_2": "auch",
        "dev_password_3": "neu",
    }
