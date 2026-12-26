"""The secrets of the devices and targets as one piece: written, found again, removed."""

import asyncio
import logging

import pytest
import yaml

from confluxius.config.secret_store import SecretStore, secret_name
from confluxius.integration_secrets import (
    IntegrationSecrets,
    SecretRefused,
    is_used,
    own_secrets,
    resource_secret,
)


def ref(name):
    return {"$secret": name}


def build(tmp_path, *, fields=("token",), active=None, store=True):
    async def content():
        return active or {}

    path = tmp_path / "secrets.yaml"
    return IntegrationSecrets(
        SecretStore(path, lambda _: None) if store else None, lambda plugin: fields, content
    )


def stored(tmp_path):
    path = tmp_path / "secrets.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {} if path.exists() else {}


def entry(**settings):
    return {"id": "netz", "plugin": "meter", "settings": settings}


@pytest.mark.parametrize(
    ("value", "name"),
    [(ref("a"), "a"), (ref(3), None), ({}, None), ("a", None), (None, None)],
)
def test_the_name_a_reference_holds(value, name):
    assert secret_name(value) == name


def test_clear_texts_of_a_new_instance_become_references(tmp_path):
    secrets = build(tmp_path, fields=("token", "pin", "empty"))
    given = entry(token="klar", pin=ref("mine"), empty="", host="x")
    changed, names = asyncio.run(secrets.store_settings(given))
    assert changed["settings"] == {
        "token": ref("netz_token"),
        "pin": ref("mine"),
        "empty": "",
        "host": "x",
    }
    assert names == ["netz_token"] and stored(tmp_path) == {"netz_token": "klar"}
    assert given["settings"]["token"] == "klar"  # the entry of the caller is left alone


@pytest.mark.parametrize(
    ("options", "code"),
    [({"fields": None}, "plugin_unknown"), ({"store": False}, "secret_store_unavailable")],
)
def test_a_secret_that_cannot_be_kept_is_refused(tmp_path, options, code):
    with pytest.raises(SecretRefused) as refused:
        asyncio.run(build(tmp_path, **options).store_settings(entry(token="klar")))
    assert refused.value.code == code


def test_a_refusal_halfway_leaves_nothing_behind_and_logs_no_text(tmp_path, caplog):
    secrets = build(tmp_path)
    real = secrets.store.put_new

    async def flaky(base, value):
        if base.endswith("_b"):
            raise OSError("klar-b")
        return await real(base, value)

    secrets.store.put_new = flaky
    with caplog.at_level(logging.ERROR), pytest.raises(SecretRefused) as refused:
        asyncio.run(secrets.put("netz", {"a": "klar-a", "b": "klar-b"}))
    assert refused.value.code == "secret_store_unavailable"
    assert stored(tmp_path) == {}
    assert [r.getMessage() for r in caplog.records] == ["cannot write a secret: OSError"]


def test_only_what_the_active_version_does_not_name_is_removed(tmp_path):
    secrets = build(tmp_path, active={"resources": [{"password": ref("netz_a")}]})

    async def scenario():
        await secrets.put("netz", {"a": "1", "b": "2"})
        await secrets.drop_unused(["netz_a", "netz_b", None])

    asyncio.run(scenario())
    assert stored(tmp_path) == {"netz_a": "1"}


def test_a_name_somebody_else_wrote_is_never_ours(tmp_path):
    secrets = build(tmp_path, fields=("token", "pin", "code"))
    found = secrets.named_by(entry(token=ref("netz_token_2"), pin=ref("mine"), code="klar"))
    assert found == ["netz_token_2"]
    section = {"mail": {"password": ref("notify_mail_password"), "user": ref("mine")}}
    assert own_secrets(section, "notify_mail", "mail") == ["notify_mail_password"]


def test_the_password_of_a_closed_resource_is_ours_only_under_our_name():
    def content(name):
        return {"resources": [{"id": "broker", "password": ref(name)}]}

    assert resource_secret(content("broker_password"), "broker", "netz") == "broker_password"
    assert resource_secret(content("netz_password_3"), "broker", "netz") == "netz_password_3"
    assert resource_secret(content("mine"), "broker", "netz") is None
    assert resource_secret(content("broker_password"), None, "netz") is None


def test_a_reference_is_found_at_any_depth():
    content = {"a": [{"b": {"c": ref("x")}}]}
    assert is_used(content, "x") and not is_used(content, "y")


def test_shown_settings_hold_no_secret_and_no_reference(tmp_path):
    secrets = build(tmp_path, fields=("token", "pin"))
    given = entry(token="klar", pin="", host="x", odd=ref("y"))
    assert secrets.shown(given) == ({"host": "x"}, ["token"])
    assert build(tmp_path, fields=None).shown(given) == ({}, [])
