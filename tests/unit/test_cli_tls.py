import json
from datetime import UTC, datetime

import pytest

from confluxius.__main__ import main
from confluxius.web import tls


def test_without_a_certificate_the_command_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path))
    assert main(["tls"]) == 1
    assert "no_certificate" in capsys.readouterr().err


def test_the_command_shows_the_fingerprint_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path))
    made = tls.ensure_certificate(tmp_path / "tls", ["localhost", "192.168.1.5"], datetime.now(UTC))
    before = made.cert.stat().st_mtime_ns
    assert main(["tls"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["sha256"] == made.fingerprint and "192.168.1.5" in shown["names"]
    assert shown["certificate"].endswith("server.crt") and "key" not in json.dumps(shown).lower()
    assert made.cert.stat().st_mtime_ns == before


def test_the_command_follows_the_certificate_the_configuration_names(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path / "other"))
    own = tls.ensure_certificate(tmp_path / "own", ["localhost"], datetime.now(UTC))
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        f'web:\n  tls_cert: "{own.cert.as_posix()}"\n  tls_key: "{own.key.as_posix()}"\n',
        encoding="utf-8",
    )
    assert main(["tls", "--config", str(config)]) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == own.fingerprint


def test_the_command_has_a_help(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["tls", "--help"])
    assert stop.value.code == 0 and "--config" in capsys.readouterr().out
