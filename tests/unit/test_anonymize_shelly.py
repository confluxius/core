"""The tool that turns raw answers of Shelly devices into test fixtures."""

from tools import anonymize_shelly


def test_anonymize_shelly_is_generic(tmp_path):
    source, out = tmp_path / "raw", tmp_path / "fx"
    source.mkdir()
    (source / "a-shelly.json").write_text('{"mac": "AABB11223344", "name": "Kitchen"}')
    (source / "a-status.json").write_text('{"ip": "10.1.2.3"}')
    (source / "a-config.json").write_text('{"sys": {"device": {"name": "Kitchen"}}}')
    (source / "b-settings.json").write_text('{"ssid": "Home", "lat": 1.5}')
    code = anonymize_shelly.main(
        ["--in", str(source), "--out", str(out), "--device", "a=gen2_x", "--device", "b=gen1_y"]
    )
    assert code == 0
    assert sorted(p.name for p in out.iterdir()) == [
        "gen1_y_settings.json",
        "gen2_x_config.json",
        "gen2_x_shelly.json",
        "gen2_x_status.json",
    ]
    text = "".join(p.read_text() for p in out.iterdir())
    for secret in ("AABB11223344", "Kitchen", "10.1.2.3", "Home"):
        assert secret not in text
    assert "192.0.2.1" in text
