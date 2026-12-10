"""Write the compatibility list of the bundled device plugins and their profiles.

Usage: python tools/compat_list.py --out DIR
Writes DIR/kompatibilitaet.md and DIR/kompatibilitaet.html (German, deterministic).
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from confluxius.core.catalog import default_catalog
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.profile import DeviceProfile
from confluxius.plugins.manifest import read_manifest
from confluxius.plugins.profiles import load_profiles

ROOT = Path(__file__).resolve().parent.parent
BUNDLED = (ROOT / "src" / "confluxius" / "integrations", ROOT / "examples" / "plugins")
SELF_DISCOVERING = "erkennt Geräte selbst"
HEADER = (
    "Hersteller",
    "Modell",
    "Firmware von",
    "Firmware bis",
    "Verifikation",
    "Varianten",
    "Einrichtungshinweise",
)
VERIFICATION = {
    "verified_document": "aus Dokumentation geprüft",
    "field_tested": "im Feld getestet",
    "unverified": "ungeprüft",
}


@dataclass(frozen=True)
class Plugin:
    id: str
    name: str
    description: str
    profiles: tuple[DeviceProfile, ...]
    note: str  # shown when there are no profiles
    texts: dict[str, str]
    problems: tuple[tuple[str, str], ...] = ()  # (file, code) of profiles that failed to load


def _texts(directory: Path) -> dict[str, str]:
    try:
        data = json.loads((directory / "locales" / "de.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)}


def collect(roots: Sequence[Path] = BUNDLED) -> list[Plugin]:
    plugins: list[Plugin] = []
    for root in roots:
        for directory in sorted(p for p in root.iterdir() if (p / "manifest.yaml").is_file()):
            manifest = read_manifest(directory).manifest
            if manifest is None or manifest.kind is not PluginKind.DEVICE:
                continue
            texts = _texts(directory)
            profiles, problems = load_profiles(
                directory / "profiles", default_catalog(), allow_unverified=True
            )
            note = SELF_DISCOVERING
            extra = texts.get(f"{manifest.id}.compat.discovery")
            if extra:
                note = f"{note}: {extra}"
            plugins.append(
                Plugin(
                    id=manifest.id,
                    name=texts.get(manifest.name_key, manifest.id),
                    description=texts.get(manifest.description_key, ""),
                    profiles=tuple(sorted(profiles, key=lambda p: (p.manufacturer, p.model))),
                    note=note,
                    texts=texts,
                    problems=tuple((q.file, q.code) for q in problems),
                )
            )
    return sorted(plugins, key=lambda p: p.id)


def _rows(plugin: Plugin) -> list[tuple[str, ...]]:
    if not plugin.profiles:
        return [(plugin.note, "", "", "", "", "", "")]
    rows = []
    for p in plugin.profiles:
        variants = ", ".join(
            v.name if v.name == v.transport else f"{v.name} ({v.transport})"
            for v in p.variants.values()
        )
        hints = "; ".join(
            dict.fromkeys(
                plugin.texts.get(h, h) for v in p.variants.values() for h in v.setup.hints
            )
        )
        # the name the wizard shows, if the plugin has one (without the manufacturer, who has a
        # column of his own): two profiles of one model stay apart
        shown = plugin.texts.get(f"profile.{p.key}.name", "").removeprefix(p.manufacturer + " ")
        rows.append(
            (
                p.manufacturer,
                shown or p.model,
                p.firmware_from or "",
                p.firmware_to or "",
                VERIFICATION.get(p.verification.value, p.verification.value),
                variants,
                hints,
            )
        )
    return rows


def _md(cell: str) -> str:
    return cell.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_markdown(plugins: Sequence[Plugin]) -> str:
    out = ["# Kompatibilitätsliste", ""]
    for plugin in plugins:
        out += [f"## {_md(plugin.name)}", "", _md(plugin.description), ""]
        out.append("| " + " | ".join(HEADER) + " |")
        out.append("|" + " --- |" * len(HEADER))
        for row in _rows(plugin):
            out.append("| " + " | ".join(_md(c) for c in row) + " |")
        out.append("")
    return "\n".join(out)


def render_html(plugins: Sequence[Plugin]) -> str:
    e = html.escape
    out = [
        "<!DOCTYPE html>",
        '<html lang="de"><head><meta charset="utf-8">',
        "<title>Kompatibilitätsliste</title>",
        (
            "<style>body{font-family:sans-serif}table{border-collapse:collapse}"
            "td,th{border:1px solid #888;padding:.25em .5em;text-align:left}</style>"
        ),
        "</head><body>",
        "<h1>Kompatibilitätsliste</h1>",
    ]
    for plugin in plugins:
        out += [f"<h2>{e(plugin.name)}</h2>", f"<p>{e(plugin.description)}</p>", "<table>"]
        out.append("<tr>" + "".join(f"<th>{e(h)}</th>" for h in HEADER) + "</tr>")
        for row in _rows(plugin):
            out.append("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>")
        out.append("</table>")
    out += ["</body></html>", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    parser.add_argument(
        "--plugins", type=Path, action="append", help="plugin root (default: bundled ones)"
    )
    args = parser.parse_args(argv)
    plugins = collect(args.plugins or BUNDLED)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "kompatibilitaet.md").write_text(
        render_markdown(plugins), encoding="utf-8", newline="\n"
    )
    (args.out / "kompatibilitaet.html").write_text(
        render_html(plugins), encoding="utf-8", newline="\n"
    )
    failed = False
    for plugin in plugins:
        for file, code in plugin.problems:
            print(f"{plugin.id}: {file}: {code}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
