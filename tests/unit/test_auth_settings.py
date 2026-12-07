import pytest

from confluxius.auth_settings import AuthSettings
from confluxius.config.validation import CORE_CROSS_CHECKS, default_settings, load_config


def write(tmp_path, text):
    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_auth_settings_from_defaults():
    settings = default_settings()
    result = AuthSettings.from_settings(settings["auth"], settings["web"])
    assert result == AuthSettings(session_hours=12, allowed_hosts=())


@pytest.mark.parametrize(("hours", "code"), [(0, "too_small"), (721, "too_large")])
def test_session_hours_limits(tmp_path, hours, code):
    result = load_config(write(tmp_path, f"auth:\n  session_hours: {hours}\n"))
    assert [(i.path, i.code) for i in result.issues] == [(("auth", "session_hours"), code)]


def test_allowed_hosts_are_lowercased(tmp_path):
    result = load_config(
        write(tmp_path, 'web:\n  allowed_hosts: ["Pi.Local", "192.168.1.5"]\n'),
        cross_checks=CORE_CROSS_CHECKS,
    )
    assert result.issues == []
    settings = AuthSettings.from_settings(result.config["auth"], result.config["web"])
    assert settings.allowed_hosts == ("pi.local", "192.168.1.5")
