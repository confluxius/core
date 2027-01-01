import pytest

from confluxius import __version__
from confluxius.__main__ import main


def test_the_version_is_printed_without_a_configuration(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CONFLUXIUS_DATA_DIR", str(tmp_path / "data"))
    with pytest.raises(SystemExit) as ended:
        main(["--version"])
    assert ended.value.code == 0
    assert capsys.readouterr().out == f"confluxius {__version__}\n"
    assert list(tmp_path.iterdir()) == []  # nothing is read, created or started
