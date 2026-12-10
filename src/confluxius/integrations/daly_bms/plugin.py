"""Device plugin for the Daly Smart BMS (battery management of lithium packs) over its UART.

Everything the plugin knows about a BMS comes from its profile; the platform reads with the
adapter `daly`. The profile has the voltages of all 32 cells. The plugin asks the BMS how many
cells it is set up for (data ID 94) and reports and reads only these; a number the person typed
in takes precedence, a difference is logged. It reads, it never writes."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    DeviceIntegration,
    Discovery,
    Field,
    Form,
    FormStep,
    PluginContext,
    PluginError,
    Priority,
    ReadGroup,
    Setup,
    TcpMode,
    discovery_from_profile,
)

MIN_CELLS = 3
MAX_CELLS = 32
_CELL = "cell_"
RECHECK_SECONDS = 3600  # the number of cells is asked again this often
_RETRY_DELAYS = (5, 15, 30, 60, 120, 300)  # after a failed question, growing


def _beyond(point: str, cells: int) -> bool:
    """True for the voltage of a cell the pack does not have."""
    number = point[len(_CELL) :]
    return point.startswith(_CELL) and number.isdigit() and int(number) > cells


def _kept(groups: tuple[ReadGroup, ...], cells: int) -> list[tuple[ReadGroup, tuple[str, ...]]]:
    """Each read group with the points of the cells the pack has."""
    return [(g, tuple(p for p in g.points if not _beyond(p, cells))) for g in groups]


def only_cells(discovery: Discovery, cells: int) -> Discovery:
    """The device without the cells beyond the number of the pack."""
    return replace(
        discovery,
        entities=tuple(e for e in discovery.entities if not _beyond(e.point, cells)),
        read_groups=tuple(
            replace(group, points=points)
            for group, points in _kept(discovery.read_groups, cells)
            if points
        ),
    )


def cells_from(answer: bytes) -> int | None:
    """The number of cells in the answer to data ID 94 (byte 0), None outside 3 to 32."""
    if not answer:
        return None
    return answer[0] if MIN_CELLS <= answer[0] <= MAX_CELLS else None


class DalyBms(DeviceIntegration):
    learns_devices = True  # the number of cells comes from the BMS itself (see `run()`)
    # the line settings (baud rate, parity ...) come from the variant of the profile
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="daly",
            tcp_modes=(TcpMode("uart_over_tcp", "daly", True, "mode.uart_over_tcp", 8899),),
        ),
        ("connection", "test", "form:main", "name"),
    )
    form = Form(
        steps=(
            FormStep(key="main", title_key="form.main.title", fields=("cells", "interval_seconds")),
        )
    )

    settings_schema = Field(
        kind="object",
        fields={
            "cells": Field(
                kind="integer",
                minimum=MIN_CELLS,
                maximum=MAX_CELLS,
                label_key="settings.cells.label",
                help_key="settings.cells.help",
            ),
            "interval_seconds": Field(
                kind="number",
                minimum=2,
                maximum=86400,
                default=10,
                label_key="settings.interval_seconds.label",
                help_key="settings.interval_seconds.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        typed = context.settings.get("cells")
        self._typed = int(typed) if typed is not None else None
        self._used: int | None = None  # the number of cells handed over last
        self._reported: int | None = None  # the last valid number of the BMS
        self._attempted = False
        self._last_error: str | None = None
        self._logged: set[str] = set()  # what was logged in the current streak

    async def discover(self) -> Discovery:
        # the number of cells is known only after the BMS was asked (see `run()`)
        raise NotImplementedError

    def describe(self) -> Mapping[str, Any]:
        """What the last question revealed. For the probe and the API, never for logs."""
        if not self._attempted:
            return {}
        return {"cells": self._used, "cells_bms": self._reported, "last_error": self._last_error}

    async def run(self) -> None:
        failures = 0
        try:
            if self._typed is not None:  # read at once, even while the BMS is silent
                self._hand_over(self._typed)
            while True:
                if await self._learn():
                    failures = 0
                    await self.context.sleep(RECHECK_SECONDS)
                    continue
                await self.context.sleep(_RETRY_DELAYS[min(failures, len(_RETRY_DELAYS) - 1)])
                failures += 1
        except PluginError as error:
            if error.code != "closed":
                raise

    async def _learn(self) -> bool:
        """Ask the BMS for its number of cells and hand the device over when it changed."""
        self._attempted = True
        try:
            async with self.context.connection().transaction(Priority.MANUAL) as client:
                frames = await client.query("94")
        except (CommunicationError, PluginError) as error:
            if error.code == "closed":
                raise
            self._note(error.code)
            return False
        self._last_error = None
        self._logged.discard("failed")
        self._take(cells_from(frames[0] if frames else b""))
        return True

    def _note(self, code: str) -> None:
        self._last_error = code
        self._warn_once("failed", "daly_cells_unknown %s", code)

    def _warn_once(self, tag: str, message: str, *args: object) -> None:
        """Log a warning once until the streak of `tag` ends."""
        if tag not in self._logged:
            self._logged.add(tag)
            self.context.log.warning(message, *args)

    def _take(self, reported: int | None) -> None:
        """Decide the number of cells: typed in, else from the BMS, else all of the profile."""
        self._reported = reported
        typed = self._typed
        if reported is None:
            self._warn_once("invalid", "daly_cell_count_invalid")
        else:
            self._logged.discard("invalid")
        if reported is not None and typed is not None and typed != reported:
            self._warn_once("differs", "daly_cell_count_differs typed=%d bms=%d", typed, reported)
        else:
            self._logged.discard("differs")
        cells = typed or reported or MAX_CELLS
        if cells != self._used:
            self._hand_over(cells)

    def _hand_over(self, cells: int) -> None:
        context = self.context
        profile, variant = context.profile, context.variant
        if profile is None or variant is None:
            return
        found = discovery_from_profile(
            profile,
            variant,
            device_key=context.instance_id,  # one BMS per interface, no serial number
            interval_seconds=float(context.settings.get("interval_seconds", 10)),
        )
        context.use_profile(only_cells(found, cells), profile, variant.name)
        self._used = cells
