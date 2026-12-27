"""Device plugin `fronius`: reads a Fronius plant over the Solar API and pushes the values.

One instance is the system that answers at the address: a data logger with its inverters, or one
GEN24. Only `GET` requests, one at a time and at least 4 s apart, as Fronius asks."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

from confluxius.integrations.fronius.answers import (
    BadAnswer,
    Flow,
    Inverter,
    parse_firmware,
    parse_flow,
    parse_inverters,
)
from confluxius.integrations.fronius.catalog import Plant, build, learn, raws
from confluxius.integrations.fronius.feedback import Answer, message
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    DeviceIntegration,
    Discovery,
    EntityDescription,
    Field,
    Form,
    FormStep,
    PluginContext,
    PluginError,
    Priority,
    Quality,
    Setup,
)
from confluxius.plugin_api.http import HttpResponse
from confluxius.plugin_api.profile import DeviceProfile

FLOW = "/solar_api/v1/GetPowerFlowRealtimeData.fcgi"
INVERTERS = "/solar_api/v1/GetInverterInfo.cgi"
LOGGER = "/solar_api/v1/GetLoggerInfo.cgi"
PAUSE_SECONDS = 4.0  # least time between two requests
INFO_SECONDS = 300.0  # how often the inverters and the logger are asked
INFO_RETRY_SECONDS = 60.0  # after an inverter info that failed
DEFAULT_INTERVAL = 15.0
MIN_INTERVAL = 10.0
_DISABLED = b"solar api disabled"
_SHOWN = ("pv_power", "grid_power", "battery_power", "energy_total")


def _parse(body: bytes) -> object:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None


class Fronius(DeviceIntegration):
    learns_devices = True  # what the device has is known from its answers (see `run()`)
    # the roles of the profile once more for the wizard: it has no profile before the test, and
    # without a roles step nobody could take a role away that another meter has already
    suggested_roles: ClassVar[Mapping[str, str]] = {
        "pv_power": "pv_production",
        "grid_power": "grid_power",
        "battery_power": "battery_power",
    }
    wizard = Setup(
        Attachment(kinds=("network",), adapter="http", default_port=80, tls="optional"),
        ("connection", "form:main", "test", "name"),
    )
    form = Form(
        steps=(FormStep(key="main", title_key="form.main.title", fields=("interval_seconds",)),)
    )
    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": Field(
                kind="number",
                minimum=MIN_INTERVAL,
                maximum=3600,
                default=DEFAULT_INTERVAL,
                label_key="settings.interval_seconds.label",
                help_key="settings.interval_seconds.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        self._interval = float(context.settings.get("interval_seconds", DEFAULT_INTERVAL))
        self._key = context.instance_id
        self._plant: Plant | None = None
        self._profile: DeviceProfile | None = None
        self._discovery: Discovery | None = None
        self._inverters: tuple[Inverter, ...] | None = None  # None before the first info
        self._firmware = ""
        self._info_due = 0.0
        self._silent: set[str] = set()  # points already published as unavailable
        self._attempted = False
        self._last_error: str | None = None
        self._answers: dict[str, Answer] = {}  # the last one per request, for a feedback report
        self._failed_total = 0  # rounds without values
        self._logged: set[str] = set()  # codes logged in the current failure streak
        self._info_logged: set[str] = set()  # the same for the inverter info

    async def discover(self) -> Discovery:
        # the device is known only after it was asked (see `run()`)
        raise NotImplementedError

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        points = {entity.point for entity in entities}
        return tuple(point for point in _SHOWN if point in points)

    def describe(self) -> Mapping[str, Any]:
        """What the last round revealed. For the probe and the API, never for logs."""
        if not getattr(self, "_attempted", False):
            return {}
        model = self._discovery.model if self._discovery else ""
        return {"last_error": self._last_error, "model": model, "firmware": self._firmware}

    def feedback_message(self) -> Mapping[str, Any] | None:
        """The last answers for a feedback report, without serial numbers, names and places;
        None before the first one."""
        return message(self._answers, self.describe(), failed=self._failed_total)

    async def run(self) -> None:
        try:
            while True:
                started = self.context.monotonic()
                await self._round()
                left = self._interval - (self.context.monotonic() - started)
                await self.context.sleep(max(PAUSE_SECONDS, left))
        except PluginError as error:
            if error.code != "closed":
                raise

    async def _round(self) -> None:
        """One power flow and, when it is time, what describes the inverters."""
        try:
            flow = parse_flow(await self._fetch(FLOW))
            self._publish(flow)
            if self.context.monotonic() >= self._info_due:
                await self._describe_plant(flow)
            self._succeeded()
        except (CommunicationError, PluginError) as error:
            if error.code == "closed":
                raise
            self._failed(error.code)
        except BadAnswer as error:
            self._failed(str(error))
        except Exception as error:  # noqa: BLE001 - reading must go on; only the type is kept
            self._failed(type(error).__name__)
        finally:
            self._attempted = True

    async def _fetch(self, path: str) -> object:
        try:
            async with self.context.connection().transaction(Priority.SCHEDULED) as client:
                response = await client.get(path)
        except CommunicationError as error:
            self._answers[path] = Answer(self.context.utc_now(), error=error.code)
            raise
        document = self._remember(path, response)
        if response.status == 404 and _DISABLED in response.body.lower():
            raise BadAnswer("solar_api_disabled")
        if response.status != 200:
            raise CommunicationError("device_exception")
        if document is None:
            raise BadAnswer("frame_error")
        return document

    def _remember(self, path: str, response: HttpResponse) -> object:
        """Keep the answer for a feedback report; its JSON, or None if it is none."""
        document = _parse(response.body)
        self._answers[path] = Answer(
            self.context.utc_now(), response.status, len(response.body), document
        )
        return document

    async def _describe_plant(self, flow: Flow) -> None:
        """Ask for the inverters and the logger and take over what they add."""
        await self.context.sleep(PAUSE_SECONDS)
        try:
            self._inverters = parse_inverters(await self._fetch(INVERTERS))
        except (CommunicationError, BadAnswer) as error:
            self._info_failed(error)
            return
        self._info_logged.clear()
        await self.context.sleep(PAUSE_SECONDS)
        self._firmware = await self._logger_firmware() or self._firmware
        self._info_due = self.context.monotonic() + INFO_SECONDS - 2 * PAUSE_SECONDS
        self._learn(flow)

    def _info_failed(self, error: CommunicationError | BadAnswer) -> None:
        """The values keep coming without the inverter info; it is tried again later."""
        code = error.code if isinstance(error, CommunicationError) else str(error)
        if code == "closed":
            raise error
        self._info_due = self.context.monotonic() + INFO_RETRY_SECONDS
        if code not in self._info_logged:
            self._info_logged.add(code)
            self.context.log.warning("fronius_info_failed %s", code)

    async def _logger_firmware(self) -> str:
        """ "" where the logger does not tell: a GEN24 answers with an error."""
        try:
            return parse_firmware(await self._fetch(LOGGER))
        except (CommunicationError, BadAnswer):
            return ""

    def _learn(self, flow: Flow) -> None:
        """Take the flow into the plant and register the device when it changed."""
        self._plant = learn(flow, self._inverters, self._firmware, self._plant)
        profile, discovery = build(self._plant, self._key, self._interval)
        if discovery != self._discovery:
            self.context.register_device(discovery)
            self._profile, self._discovery = profile, discovery

    def _publish(self, flow: Flow) -> None:
        self._learn(flow)
        assert self._plant is not None and self._profile is not None
        found = raws(self._plant, flow)
        results = self.context.evaluate(self._key, self._profile, found)
        for point in self._profile.points:
            if point in found:
                self._silent.discard(point)
                result = results[point]
                self.context.publish(self._key, point, result.value, quality=result.quality)
            elif point not in self._silent:  # once, not in every round
                self._silent.add(point)
                self.context.publish(self._key, point, None, quality=Quality.UNAVAILABLE)

    def _succeeded(self) -> None:
        self._last_error = None
        self._logged.clear()

    def _failed(self, code: str) -> None:
        self._failed_total += 1
        self._last_error = code
        if code not in self._logged:  # once per code and streak
            self._logged.add(code)
            self.context.log.warning("fronius_read_failed %s", code)
