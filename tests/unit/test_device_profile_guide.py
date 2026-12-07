"""The example in the guide for changing the profile of a device really works."""

import re
from datetime import UTC, datetime
from pathlib import Path

from confluxius.core.catalog import default_catalog
from confluxius.plugins.device_profiles import device_file, ensure
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "admin" / "geraet-einrichten.md"
SOURCE = BUILTIN_ROOT / "eastron" / "profiles" / "sdm120.yaml"


def examples():
    """The YAML blocks of the section, in their order, without the indent of the list."""
    section = GUIDE.read_text(encoding="utf-8").split("## Profil eines Geräts anpassen", 1)[1]
    section = section.split("\n## ", 1)[0]
    blocks = re.findall(r"```yaml\n(.*?)\n   ```", section, re.DOTALL)
    return ["".join(f"{line[3:]}\n" for line in block.splitlines()) for block in blocks]


def changed(tmp_path):
    catalog = default_catalog()
    profile, problems = load_profile(SOURCE, catalog, allow_unverified=True)
    assert not problems
    now = datetime(2026, 12, 4, tzinfo=UTC)

    def made():
        return ensure(
            tmp_path,
            "zaehler",
            "eastron",
            "0.1.0",
            profile,
            SOURCE,
            catalog,
            create=True,
            now=now,
            known=(),
        )

    made()
    point, address, correction = examples()
    path = device_file(tmp_path, "zaehler")
    text = path.read_text(encoding="utf-8")
    text = text.replace("\nvariants:\n", "\n" + point + "variants:\n", 1)
    after = "      energy_total: {address: 342, table: input}\n"
    text = text.replace(after, after + address, 1)
    name = correction.split(":", 1)[0].strip()
    start = text.index(f"\n  {name}:\n") + 1
    end = start + re.search(r"\n  \w+:\n", text[start + 1 :]).start() + 2
    text = text[:start] + correction + text[end:]
    path.write_text(text, encoding="utf-8")
    return made()


def test_the_example_of_the_guide_is_a_valid_change(tmp_path):
    result = changed(tmp_path)
    assert result.problem is None, result.problem
    assert result.modified
    assert result.profile.points["reactive_total"].entity.name == "Blindenergie gesamt (kvarh)"
    assert result.profile.variants["modbus"].points["reactive_total"]["address"] == 344
    assert result.profile.points["current"].stages["plausible"]["max"] == 200
