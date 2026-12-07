import re
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "src" / "confluxius" / "core"


def test_core_names_no_protocol():
    pattern = re.compile(r"\b(modbus|holding|coil|mqtt_|h11)\b", re.IGNORECASE)
    hits = [
        f"{f.name}:{n}"
        for f in sorted(CORE.rglob("*.py"))
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []
