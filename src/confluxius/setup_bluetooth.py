"""What the wizard does over Bluetooth: search for the devices a plugin knows, and the connection
of a test. Addresses and names of the devices go to the person setting up and never to a log."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from confluxius.connection_addresses import address_key, taken
from confluxius.core.endpoints import BLUETOOTH_ADDRESS
from confluxius.core.radio import Advertisement, Radio, RadioUnavailable
from confluxius.core.tool_errors import ToolError
from confluxius.plugin_api import Recognized, Setup
from confluxius.plugins.discovery import Candidate
from confluxius.transports.bluetooth import BluetoothTransport

log = logging.getLogger(__name__)

SEARCH_SECONDS = 10.0  # a battery sends its name every few seconds at most
MAX_FOUND = 50
_GOOD, _FAIR = -65, -80  # dBm


def signal(rssi: int) -> str:
    if rssi >= _GOOD:
        return "good"
    return "fair" if rssi >= _FAIR else "weak"


def _wizard(candidate: Candidate) -> Setup:
    """The declaration of a plugin that sets up Bluetooth devices, else `invalid_parameter`."""
    wizard = getattr(candidate.plugin_class, "wizard", None)
    if wizard is None or "bluetooth" not in wizard.attachment.kinds:
        raise ToolError("invalid_parameter")
    return wizard


class SetupBluetooth:
    def __init__(
        self,
        resources: Callable[[], Sequence[Mapping[str, Any]]],
        configured: Callable[[], Sequence[Mapping[str, Any]]],
    ) -> None:
        self._resources = resources
        self._configured = configured
        # name of the radio -> the radio; all of one name share it, a running one included, and
        # take turns (tests set it)
        self.radio: Callable[[str], Radio] = BluetoothTransport

    def entries(self) -> list[Mapping[str, Any]]:
        return [entry for entry in self._resources() if entry.get("kind") == "bluetooth"]

    def resources(self) -> list[dict[str, Any]]:
        """The radios of the configuration: a second device uses the one that is there."""
        return [
            {"id": entry["id"], "device": str(entry.get("device") or "")}
            for entry in self.entries()
        ]

    async def search(self, candidate: Candidate) -> dict[str, Any]:
        """The devices in reach that the plugin recognizes by their name, the strongest first;
        `others` counts the rest, which shows that the radio works."""
        recognize = _wizard(candidate).recognize
        if recognize is None:
            raise ToolError("invalid_parameter")
        try:
            found = await self.radio(self._device()).search(SEARCH_SECONDS)
        except RadioUnavailable as error:
            reason = error.reason
        else:
            return self._answer(found, recognize)
        raise ToolError(reason)

    def _answer(
        self, found: Sequence[Advertisement], recognize: Callable[[str], Recognized | None]
    ) -> dict[str, Any]:
        used = {
            item["address"]: item["title"]
            for entry in self.entries()
            for item in taken(self._configured(), str(entry["id"]))
        }
        known: list[tuple[Advertisement, Recognized]] = []
        for item in found:
            device = _recognized(recognize, item.name)
            if device is not None:
                known.append((item, device))
        known.sort(key=lambda pair: (-pair[0].rssi, pair[0].address))
        items = [
            {
                "address": item.address,
                "name": item.name,
                "label": device.label,
                "profile": device.profile,
                "signal": signal(item.rssi),
                "taken_by": used.get(address_key(item.address), ""),
            }
            for item, device in known[:MAX_FOUND]
        ]
        return {"items": items, "others": len(found) - len(known)}

    def _device(self, existing: str | None = None) -> str:
        """The radio of the resource `existing`, else of the first one, else the default."""
        entries = self.entries()
        chosen = [entry for entry in entries if entry["id"] == existing] or entries
        return str(chosen[0].get("device") or "") if chosen else ""

    def probe_resource(self, candidate: Candidate, address: object) -> dict[str, Any]:
        """The connection for the test of a first device: the radio, with the adapter of the
        plugin. The address is checked here: a wrong one is a typing error, not a silent device."""
        adapter = _wizard(candidate).attachment.adapter
        if not isinstance(address, str) or not BLUETOOTH_ADDRESS.fullmatch(address):
            raise ToolError("invalid_parameter")
        return {"kind": "bluetooth", "device": self._device(), "adapter": adapter}

    async def problem(self, existing: str | None) -> str | None:
        """Why the radio cannot be used, None if it can."""
        try:
            await self.radio(self._device(existing)).open()
        except RadioUnavailable as error:
            return error.reason
        return None


def _recognized(recognize: Callable[[str], Recognized | None], name: str) -> Recognized | None:
    try:
        return recognize(name)
    except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
        log.debug("bluetooth search: recognize failed: %s", type(error).__name__)
        return None
