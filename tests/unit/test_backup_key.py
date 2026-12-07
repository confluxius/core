import json
import sys
from datetime import UTC, datetime

import pytest

from confluxius.storage import backup_key
from confluxius.storage.backup_key import (
    KEY_FILE,
    KeyFileError,
    fingerprint_of,
    header_fields,
    load_device_key,
    needs_wrap,
    new_device_key,
    save_device_key,
    unwrap_key,
    wrap_from_header,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
PASSWORD = "ein langes Passwort"


def test_the_password_opens_the_wrapped_key_and_a_wrong_one_does_not():
    key = new_device_key(PASSWORD, 1, "hash-1", NOW)
    assert unwrap_key(key.wrap, key.key_id, PASSWORD) == key.key
    assert len(key.key) == 32 and len(key.key_id) == 16
    with pytest.raises(KeyFileError, match="password_wrong"):
        unwrap_key(key.wrap, key.key_id, "ein anderes Passwort")


def test_the_wrap_is_bound_to_its_key_id():
    key = new_device_key(PASSWORD, 1, "hash-1", NOW)
    with pytest.raises(KeyFileError, match="password_wrong"):
        unwrap_key(key.wrap, "0" * 16, PASSWORD)


def test_the_header_carries_the_wrap_there_and_back():
    key = new_device_key(PASSWORD, 1, "hash-1", NOW)
    key_id, wrap = wrap_from_header(json.loads(json.dumps(header_fields(key))))
    assert (key_id, wrap) == (key.key_id, key.wrap)


def test_the_file_there_and_back(tmp_path):
    assert load_device_key(tmp_path) is None
    key = new_device_key(PASSWORD, 7, "hash-1", NOW)
    save_device_key(tmp_path, key)
    assert load_device_key(tmp_path) == key
    assert PASSWORD.encode() not in (tmp_path / KEY_FILE).read_bytes()
    assert [p.name for p in tmp_path.iterdir()] == [KEY_FILE]
    if sys.platform != "win32":
        assert (tmp_path / KEY_FILE).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("name, value", [("n", 2**20), ("n", 3000), ("r", 64), ("p", 40)])
def test_oversized_scrypt_parameters_are_refused_before_computing(monkeypatch, name, value):
    header = header_fields(new_device_key(PASSWORD, 1, "hash-1", NOW))
    header["wrap"][name] = value
    monkeypatch.setattr(backup_key.hashlib, "scrypt", lambda *a, **k: pytest.fail("computed"))
    with pytest.raises(KeyFileError, match="damaged"):
        wrap_from_header(header)


@pytest.mark.parametrize("header", [{}, {"key_id": 1, "wrap": {}}, {"key_id": "a", "wrap": 3}])
def test_a_header_without_a_wrap_is_damaged(header):
    with pytest.raises(KeyFileError, match="damaged"):
        wrap_from_header(header)


def test_needs_wrap():
    key = new_device_key(PASSWORD, 1, "hash-1", NOW)
    assert needs_wrap(None, 1, "hash-1")
    assert not needs_wrap(key, 1, "hash-1")
    assert needs_wrap(key, 2, "hash-1")
    assert needs_wrap(key, 1, "hash-2")
    assert key.fingerprint == fingerprint_of("hash-1")
