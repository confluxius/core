"""Translations. Server code passes keys and parameters around; text is produced
only at the edge (API response, export header, command line)."""

from confluxius.i18n.translator import (
    CORE_LOCALES,
    Translator,
    description_text,
    missing_keys,
    value_texts,
)

__all__ = ["CORE_LOCALES", "Translator", "description_text", "missing_keys", "value_texts"]
