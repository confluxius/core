"""The secrets file next to the configuration, as far as the setup wizard writes it (phase 10d).

`secrets.yaml` holds one `name: value` line per secret and is edited by hand as well. The wizard
therefore touches only its own line: a value is written as a JSON string (valid YAML, ASCII only,
no raw control character), every other line, comment and entry stays as it is. The file is
replaced atomically, and its access rights are restricted after every write.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

__all__ = ["SECRET", "SecretStore", "secret_name"]

SECRET = "$secret"  # the key of a reference to an entry of the file

_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_DEL = chr(127)


def _escaped(char: str) -> str:
    if ord(char) > 0xFFFF:
        return f"\\U{ord(char):08x}"
    return json.dumps(char, ensure_ascii=True)[1:-1].replace(_DEL, "\\u007f")


def secret_name(value: object) -> str | None:
    """The entry a value of the configuration refers to; None if it is no reference."""
    name = value.get(SECRET) if isinstance(value, Mapping) else None
    return name if isinstance(name, str) else None


class SecretStore:
    def __init__(self, path: Path, protect: Callable[[Path], None]) -> None:
        self._path = path
        self._protect = protect
        self._lock = asyncio.Lock()

    @property
    def path(self) -> Path:
        return self._path

    async def put(self, name: str, value: str) -> None:
        """Create or replace the entry `name`."""
        self._check(name)
        async with self._lock:
            lines = [line for line in self._read() if not self._is(line, name)]
            lines.append(self._line(name, value))
            await asyncio.to_thread(self._write, lines)

    async def put_new(self, base: str, value: str) -> str:
        """Create an entry under `base`, or `base_2`, `base_3` ... if that name is taken (by a
        line somebody wrote by hand, for example). The name that was used."""
        self._check(base)
        async with self._lock:
            lines = self._read()
            name, number = base, 1
            while any(self._is(line, name) for line in lines):
                number += 1
                name = f"{base}_{number}"
            self._check(name)
            await asyncio.to_thread(self._write, [*lines, self._line(name, value)])
            return name

    async def has(self, name: str) -> bool:
        async with self._lock:
            return any(self._is(line, name) for line in self._read())

    async def remove(self, name: str) -> None:
        """Remove the entry `name`; other entries stay. No entry or no file is not an error."""
        self._check(name)
        async with self._lock:
            if not self._path.exists():
                return
            lines = self._read()
            kept = [line for line in lines if not self._is(line, name)]
            if len(kept) != len(lines):
                await asyncio.to_thread(self._write, kept)

    @staticmethod
    def _check(name: str) -> None:
        if not isinstance(name, str) or _NAME.fullmatch(name) is None:
            raise ValueError("invalid secret name")

    @staticmethod
    def _line(name: str, value: str) -> str:
        # ASCII only: no character of the value may be taken for a line break (U+2028, U+0085 ...)
        # by a reader; DEL is no YAML text character either, and YAML does not join the two
        # halves JSON writes for a character above U+FFFF
        text = json.dumps(value, ensure_ascii=True).replace(_DEL, "\\u007f")
        if any(ord(char) > 0xFFFF for char in value):
            text = '"' + "".join(_escaped(char) for char in value) + '"'
        return f"{name}: {text}"

    @staticmethod
    def _is(line: str, name: str) -> bool:
        return re.match(rf"{re.escape(name)}\s*:", line) is not None

    def _read(self) -> list[str]:
        """The lines of the file, split at newlines only (a value never holds another break)."""
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        lines = text.split("\n")
        return lines[:-1] if text.endswith("\n") else lines

    def _write(self, lines: list[str]) -> None:
        text = "\n".join(lines) + "\n" if lines else ""
        descriptor, temp = tempfile.mkstemp(dir=self._path.parent, prefix=".secrets-")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.replace(temp, self._path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
        self._protect(self._path)
