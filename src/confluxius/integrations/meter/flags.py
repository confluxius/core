"""Manufacturer flag IDs (FLAG, three letters) of meters and their names."""

from __future__ import annotations

FLAGS: dict[str, str] = {
    "LGZ": "Landis+Gyr",
    "ISK": "Iskraemeco",
    "ESY": "EasyMeter",
    "EMH": "EMH metering",
    "ITF": "Itron",
    "EBZ": "eBZ",
    "HAG": "Hager",
    "DZG": "DZG",
    "EFR": "EFR",
    "KFM": "Kaifa",
    "APA": "Apator",
    "ELS": "Elster",
}


def manufacturer_name(flag: str) -> str:
    """The name for a FLAG; unknown flags stay as they are, the anonymised XXX is empty."""
    flag = flag.strip().upper()
    if flag in ("", "XXX"):
        return ""
    return FLAGS.get(flag, flag)
