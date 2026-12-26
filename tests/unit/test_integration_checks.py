"""The checks before an entry is saved, without a version, a running device or a secrets file."""

from types import SimpleNamespace

from test_integration_service import METER_SCHEMA, integration
from test_outputs_api import translator

from confluxius.integration_checks import EntryChecks

HOOKS = SimpleNamespace(running=lambda iid: iid == "runs", is_export=lambda plugin: False)
SECRETS = SimpleNamespace(settings_of=lambda plugin: ("token",))


def checks_of(*, configured=(), reviewer=lambda *_: None, schema=METER_SCHEMA):
    return EntryChecks(
        HOOKS,
        settings=lambda: {"language": "en"},
        translator=translator(),
        settings_schema=lambda plugin: schema,
        reviewer=reviewer,
        secrets=SECRETS,
        connections=SimpleNamespace(),
        configured=lambda: configured,
    )


def test_an_address_in_use_is_named_with_its_place():
    previous = {"integrations": [integration("a", "bus", address=2)]}
    checks = checks_of(configured=[integration("by_hand", "bus", address=3)])

    for address, taken in ((2, True), ("3", True), (4, False)):
        issues = checks.new_entry(previous, integration("b", "bus", address=address))
        assert [i.code for i in issues] == (["address_taken"] if taken else [])
        assert all(i.path == ("integrations", 1, "connection", "address") for i in issues)


def test_an_entry_that_runs_already_is_not_reviewed():
    def reviewer(*_):
        raise AssertionError("reviewed")

    assert checks_of(reviewer=reviewer).new_entry({}, integration("runs")) == ()


def test_changed_settings_keep_the_new_secret_apart():
    entry = {**integration(), "settings": {"serial": "A", "interval": 3}}
    changed, fresh, replaced = dict(entry), {}, []

    refused = checks_of().change_settings(
        entry, 0, {"interval": None, "token": "neu"}, changed, fresh, replaced
    )

    assert refused is None
    assert "interval" not in changed["settings"] and "neu" not in str(changed)
    assert (fresh, replaced) == ({"token": "neu"}, ["token"])


def test_refused_settings_change_nothing():
    entry = {**integration(), "settings": {"serial": "A"}}
    changed, fresh, replaced = dict(entry), {}, []

    refused = checks_of().change_settings(
        entry, 4, {"interval": 99, "token": "neu"}, changed, fresh, replaced
    )

    assert refused is not None and refused.code == "invalid"
    assert [i.path for i in refused.issues] == [("integrations", 4, "settings", "interval")]
    assert (changed, fresh, replaced) == (entry, {}, [])


def test_a_plugin_nobody_knows_is_refused():
    refused = checks_of(schema=None).change_settings(integration(), 0, {"x": 1}, {}, {}, [])
    assert refused is not None and refused.code == "plugin_unknown"
