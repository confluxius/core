"""The little that plugin instances keep over a restart, in one file of the data directory.

It is for a state that cannot be read anew, not for values or settings. Every change is a write
to the SD card, so nothing is written that the file already holds."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FORMAT = 1
MAX_BYTES = 4096  # of one instance


class InstanceMemory:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._kept: dict[str, str] = {}  # instance id -> JSON
        self._written: dict[str, str] | None = {}  # what the file holds; None: not known
        self._lock = asyncio.Lock()
        self._failing = False

    def load(self) -> None:
        """Read the file at the start. One that cannot be used counts as empty."""
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if data["version"] != FORMAT:
                raise ValueError("unknown format")
            found = {str(key): _object(value) for key, value in data["instances"].items()}
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            log.warning("cannot read what the plugins keep: %s", type(error).__name__)
            self._written = None  # what is there is to be replaced
            return
        self._kept, self._written = found, dict(found)

    def get(self, instance: str) -> Mapping[str, Any]:
        """A copy: changing it changes nothing here."""
        return json.loads(self._kept.get(instance, "{}"))

    async def put(self, instance: str, data: Mapping[str, Any]) -> None:
        """Raises ValueError for what is no JSON object or too large."""
        text = _object(data)
        if len(text.encode()) > MAX_BYTES:
            raise ValueError("too large")
        self._kept[instance] = text
        await self._save()

    async def drop(self, instance: str) -> None:
        self._kept.pop(instance, None)
        await self._save()

    async def _save(self) -> None:
        async with self._lock:
            content = dict(self._kept)
            if content == self._written:
                return
            instances = {key: json.loads(value) for key, value in content.items()}
            text = json.dumps({"version": FORMAT, "instances": instances}, ensure_ascii=False)
            try:
                await asyncio.to_thread(self._write, text)
            except OSError as error:
                if not self._failing:
                    log.warning("cannot save what the plugins keep: %s", type(error).__name__)
                self._failing = True
                return
            self._failing = False
            self._written = content

    def _write(self, text: str) -> None:
        temporary = self._path.with_suffix(".tmp")
        try:
            temporary.write_text(text, encoding="utf-8")
            os.chmod(temporary, 0o600)
            os.replace(temporary, self._path)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise


def _object(data: object) -> str:
    """The JSON text of an object; ValueError for anything else."""
    try:
        if not isinstance(data, Mapping):
            raise TypeError
        return json.dumps(dict(data), ensure_ascii=False, allow_nan=False, sort_keys=True)
    except TypeError:
        raise ValueError("no JSON object") from None
