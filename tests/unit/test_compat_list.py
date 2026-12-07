from pathlib import Path

from tools.compat_list import collect, main, render_html, render_markdown

EXPECTED = Path(__file__).parent.parent / "fixtures" / "compat_list" / "expected.md"

PROFILE = """\
manufacturer: Example
model: "<b>"
firmware: {from: "1.0", to: null}
verification: field_tested
points:
  p:
    entity: {name: entity.p, entity_type: sensor, measurement_class: power, unit: W}
    stages: {decode: {type: s16}}
variants:
  modbus:
    transport: modbus
    addressing: register
    points:
      p: {address: 1}
"""


def test_compat_list_snapshot():
    text = render_markdown(collect())
    expected = EXPECTED.read_text(encoding="utf-8") if EXPECTED.exists() else None
    if expected != text:  # read_text normalises line endings
        raise AssertionError(
            "Compatibility list changed. If intended, regenerate with:\n"
            "  python tools/compat_list.py --out tmp && "
            "cp tmp/kompatibilitaet.md tests/fixtures/compat_list/expected.md"
        )


def test_broken_profile_is_reported_and_exits_1(tmp_path, capsys):
    plugin = tmp_path / "plugins" / "dev"
    (plugin / "profiles").mkdir(parents=True)
    (plugin / "manifest.yaml").write_text(
        "id: dev\nversion: 0.1.0\nkind: device\nentry: plugin:Dev\napi: '>=0.10,<0.11'\n"
        "platforms: [linux-x86_64]\nadapters: [modbus_tcp]\nentity_types: [sensor]\n",
        encoding="utf-8",
    )
    (plugin / "profiles" / "broken.yaml").write_text("manufacturer: X\n", encoding="utf-8")
    out = tmp_path / "out"
    code = main(["--out", str(out), "--plugins", str(tmp_path / "plugins")])
    err = capsys.readouterr().err
    assert code == 1
    assert "dev: broken.yaml: " in err
    assert (out / "kompatibilitaet.md").exists()


def test_compat_list_html_escapes(tmp_path):
    plugin = tmp_path / "dev"
    (plugin / "profiles").mkdir(parents=True)
    (plugin / "manifest.yaml").write_text(
        "id: dev\nversion: 0.1.0\nkind: device\nentry: plugin:Dev\napi: '>=0.10,<0.11'\n"
        "platforms: [linux-x86_64]\nadapters: [modbus_tcp]\nentity_types: [sensor]\n",
        encoding="utf-8",
    )
    (plugin / "profiles" / "x.yaml").write_text(PROFILE, encoding="utf-8")
    page = render_html(collect([tmp_path]))
    assert "&lt;b&gt;" in page and "<b>" not in page
