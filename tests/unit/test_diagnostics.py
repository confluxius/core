import pytest

from confluxius.core.diagnostics import frames_text, is_local_host


def _raise_secret():
    password = "s3cret"  # noqa: F841 - the source line must not appear
    raise ValueError("s3cret")


def test_frames_text_has_no_source_lines():
    try:
        _raise_secret()
    except ValueError as error:
        text = frames_text(error.__traceback__)
    assert "s3cret" not in text
    assert "in _raise_secret" in text
    assert text.endswith("\n")


def test_frames_text_none():
    assert frames_text(None) == ""


@pytest.mark.parametrize("host", ["localhost", "LocalHost", "127.0.0.1", "127.9.9.9", "::1"])
def test_is_local_host_accepts(host):
    assert is_local_host(host)


@pytest.mark.parametrize(
    "host", ["", "0.0.0.0", "::", "::ffff:127.0.0.1", "192.168.1.5", "example.org"]
)
def test_is_local_host_rejects(host):
    assert not is_local_host(host)
