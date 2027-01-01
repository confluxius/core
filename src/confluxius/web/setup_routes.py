"""The setup routes of the status API (phase 10b): the forms of the device plugins and the
connection test of the device wizard. Reading the forms is for every logged-in user, the test
(which opens a serial port) for the operator (see `POLICY`). The work is in `setup_service`.
Listing the ports and listening live under `/system`."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.credentials import Principal, Role
from confluxius.core.display import check_display
from confluxius.core.export_selection import selection_problem
from confluxius.core.outputs import ATTACHED
from confluxius.core.radio import RADIO_PROBLEMS
from confluxius.core.tool_errors import ToolError

API_PREFIX = "/api/v1"
STATUS = {
    "setup_busy": 409,
    "port_busy": 409,
    "unknown_port": 422,
    "port_denied": 422,
    "unknown_plugin": 422,
    "invalid_parameter": 422,
    "unsupported_host": 422,
    "address_not_allowed": 422,
    "own_port": 422,
    "unreachable": 422,
    "test_failed": 502,
    **dict.fromkeys(RADIO_PROBLEMS, 503),
    "timeout": 504,
    "setup_unavailable": 503,
    "invalid_filter": 422,
    "not_found": 404,
}
EDITOR_STATUS = {
    "unknown_plugin": 422,
    "invalid_parameter": 422,
    "from_yaml": 409,
    "id_taken": 409,
    "not_available": 503,
}


INTEGRATION_STATUS = {
    "stale_revision": 409,
    "id_taken": 409,
    "resource_busy": 409,
    "invalid": 422,
    "start_failed": 502,
    "resource_unavailable": 502,
    "device_profile_invalid": 502,
    "device_profile_unwritable": 502,
    "not_available": 503,
    "control_not_available": 503,
    "not_found": 404,
    "from_yaml": 409,
    "not_changeable": 422,
    "stop_failed": 502,
    "secret_name_invalid": 422,
    "secret_store_unavailable": 503,
    "plugin_unknown": 422,
    "section_owned_by_yaml": 409,
    "load_not_feasible": 422,
    "notifications_address_not_allowed": 422,
    "notifications_token_invalid": 422,
    "notifications_telegram_incomplete": 422,
}
INTEGRATION_KEYS = frozenset(
    {"id", "plugin", "title", "settings", "profile", "variant", "entities", "connection", "enabled"}
    | {"export_selection"}  # of an export target: what it gets
    | {"profile_check"}  # the confirmation of an unverified profile at this device
)
TCP_RESOURCE_KEYS = frozenset({"id", "kind", "host", "adapter", "port", "serial_bus"})
RESOURCE_KEYS = frozenset(
    {"id", "kind", "device", "adapter", "baudrate", "bytesize", "parity", "stopbits"}
)
# a network device the wizard adds: the address, the port, the security and the login
NETWORK_RESOURCE_KEYS = frozenset(
    {"id", "kind", "adapter", "host", "port", "tls", "username", "password"}
)
# a multicast connection the wizard adds: the plugin's group and port, the local interface
MULTICAST_RESOURCE_KEYS = frozenset({"id", "kind", "group", "port", "interface"})
# a Bluetooth radio the wizard adds; the adapter is the platform's business
BLUETOOTH_RESOURCE_KEYS = frozenset({"id", "kind", "device"})
# the broker of an export target; adapter and status topic are the platform's business
BROKER_RESOURCE_KEYS = frozenset({"id", "kind", "host", "port", "username", "password"})
MAX_TEXT = 300
MAX_TITLE = 80
MAX_OUTPUT_NAME = 80  # the name of an output, without surrounding blanks
OUTPUT_KEYS = frozenset({"allowed", "attached", "confirm", "name"})


class _Bad(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


class IntegrationApi(Protocol):
    async def exports(self) -> tuple[int | None, list[dict[str, Any]]]: ...

    async def set_exports(
        self, base_revision: int | None, targets: Mapping[str, Mapping[str, object]]
    ) -> Any: ...

    async def add(
        self,
        base_revision: int | None,
        integration: Mapping[str, object],
        resource: Mapping[str, object] | None,
    ) -> Any: ...

    async def remove(self, base_revision: int | None, integration_id: str) -> Any: ...

    async def update(
        self, base_revision: int | None, integration_id: str, changes: Mapping[str, object]
    ) -> Any: ...

    async def editable_ids(self) -> set[str]: ...

    async def details(self, integration_id: str) -> dict[str, Any] | None: ...


def parse_add(body: object) -> tuple[int | None, dict[str, Any], dict[str, Any] | None]:
    """Base revision, integration and optional new resource of a POST body; anything that is not
    exactly the documented shape is `_Bad` (what the values mean is checked by the configuration)."""
    if not isinstance(body, dict) or set(body) - {"base_revision", "integration", "resource"}:
        raise _Bad("body")
    base = body.get("base_revision")
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or base < 0):
        raise _Bad("base_revision")
    integration = body.get("integration")
    if not isinstance(integration, dict) or set(integration) - INTEGRATION_KEYS:
        raise _Bad("integration")
    _check_integration(integration)
    resource = body.get("resource")
    if resource is not None:
        _check_resource(resource)
    return base, integration, resource


def _check_integration(integration: dict[str, Any]) -> None:
    """The types of the fields of a new integration entry."""
    _check_names(integration)
    if "connection" in integration:  # a device without a connection (kind none) has none
        _check_connection(integration["connection"])
    _check_optional_fields(integration)


def _check_names(integration: dict[str, Any]) -> None:
    """Title, id and plugin of a new integration entry."""
    if "title" in integration and (
        not isinstance(integration["title"], str) or len(integration["title"]) > MAX_TITLE
    ):
        raise _Bad("integration.title")
    for key in ("id", "plugin"):
        value = integration.get(key)
        if not isinstance(value, str) or not value or len(value) > MAX_TEXT:
            raise _Bad(f"integration.{key}")


# the optional fields of an integration and the type each must have, in the order they are checked
_OPTIONAL_SHAPES: tuple[tuple[str, type], ...] = (
    ("settings", dict),
    ("entities", dict),
    ("profile", str),
    ("variant", str),
    ("enabled", bool),
    ("profile_check", dict),
)


def _check_optional_fields(integration: dict[str, Any]) -> None:
    """Settings, entities, profile, variant, enabled and export selection, where given."""
    for key, kind in _OPTIONAL_SHAPES:
        if key in integration and not isinstance(integration[key], kind):
            raise _Bad(f"integration.{key}")
    if "export_selection" in integration:
        selection = integration["export_selection"]  # null is no selection, not "everything"
        if selection is None or selection_problem(selection) is not None:
            raise _Bad("integration.export_selection")


def _check_connection(connection: object) -> None:
    if not isinstance(connection, dict) or set(connection) - {"resource", "address"}:
        raise _Bad("integration.connection")
    if not isinstance(connection.get("resource"), str) or not connection["resource"]:
        raise _Bad("integration.connection.resource")


def _check_resource(resource: object) -> None:
    if not isinstance(resource, dict):
        raise _Bad("resource")
    kind = resource.get("kind")
    if kind == "multicast":
        _check_multicast_resource(resource)
        return
    if kind == "bluetooth":
        _check_bluetooth_resource(resource)
        return
    network = kind in ("http", "mqtt", "tcp")
    allowed = {
        "http": NETWORK_RESOURCE_KEYS,
        "mqtt": BROKER_RESOURCE_KEYS,
        "tcp": TCP_RESOURCE_KEYS,
    }
    if set(resource) - allowed.get(str(kind), RESOURCE_KEYS):
        raise _Bad("resource")
    for key in ("id", "kind", "host" if network else "device"):
        value = resource.get(key)
        if not isinstance(value, str) or not value or len(value) > MAX_TEXT:
            raise _Bad(f"resource.{key}")
    if network:
        _check_network_resource(resource)
    if "serial_bus" in resource and not isinstance(resource["serial_bus"], bool):
        raise _Bad("resource.serial_bus")


def _check_bluetooth_resource(resource: dict[str, Any]) -> None:
    if set(resource) - BLUETOOTH_RESOURCE_KEYS:
        raise _Bad("resource")
    device = resource.get("device", "")
    if not isinstance(device, str) or len(device) > MAX_TEXT:
        raise _Bad("resource.device")
    name = resource.get("id")
    if not isinstance(name, str) or not name or len(name) > MAX_TEXT:
        raise _Bad("resource.id")


def _check_multicast_resource(resource: dict[str, Any]) -> None:
    if set(resource) - MULTICAST_RESOURCE_KEYS:
        raise _Bad("resource")
    for key in ("id", "group"):
        value = resource.get(key)
        if not isinstance(value, str) or not value or len(value) > MAX_TEXT:
            raise _Bad(f"resource.{key}")
    port = resource.get("port")
    if isinstance(port, bool) or not isinstance(port, int):
        raise _Bad("resource.port")
    if "interface" in resource and (
        not isinstance(resource["interface"], str) or len(resource["interface"]) > MAX_TEXT
    ):
        raise _Bad("resource.interface")


def _check_network_resource(resource: dict[str, Any]) -> None:
    """Port, TLS and login of a network device or a broker."""
    port = resource.get("port")
    if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
        raise _Bad("resource.port")
    if "tls" in resource and not isinstance(resource["tls"], bool):
        raise _Bad("resource.tls")
    for key in ("adapter", "username", "password"):
        if key in resource and (
            not isinstance(resource[key], str) or len(resource[key]) > MAX_TEXT
        ):
            raise _Bad(f"resource.{key}")


class SetupApi(Protocol):
    def plugins(self, language: str, kind: str = "") -> list[dict[str, Any]]: ...

    async def test(self, draft: dict[str, Any], language: str = "en") -> dict[str, Any]: ...

    async def broker_test(self, draft: dict[str, Any]) -> dict[str, Any]: ...

    async def broker_topics(self, draft: dict[str, Any]) -> dict[str, Any]: ...

    async def multicast_listen(self, draft: dict[str, Any]) -> dict[str, Any]: ...

    async def bluetooth_search(self, draft: dict[str, Any]) -> dict[str, Any]: ...

    def resources(self) -> list[dict[str, Any]]: ...

    def bluetooth_resources(self) -> list[dict[str, Any]]: ...

    def http_resources(self) -> list[dict[str, Any]]: ...

    def multicast_resources(self) -> list[dict[str, Any]]: ...

    def taken_addresses(self, resource_id: str) -> list[dict[str, str]]: ...

    def confirm_profile(
        self,
        plugin: str,
        profile: str,
        variant: str,
        compared: list[str],
        model: str,
        firmware: str,
    ) -> dict[str, Any]: ...


_CONFIRM_KEYS = ("plugin", "profile", "variant", "compared", "model", "firmware")


def parse_confirm(body: object) -> tuple[str, str, str, list[str], str, str]:
    """The choice of a profile check: exactly its six fields, with text and a list of texts."""
    if not isinstance(body, dict) or set(body) != set(_CONFIRM_KEYS):
        raise ToolError("invalid_parameter")
    compared = body["compared"]
    if not isinstance(compared, list) or not all(isinstance(point, str) for point in compared):
        raise ToolError("invalid_parameter")
    texts = [body[key] for key in ("plugin", "profile", "variant", "model", "firmware")]
    if not all(isinstance(text, str) for text in texts):
        raise ToolError("invalid_parameter")
    plugin, profile, variant, model, firmware = texts
    return plugin, profile, variant, compared, model, firmware


def _resource_items(query: Mapping[str, str], service: SetupApi) -> list[dict[str, Any]]:
    """What GET /setup/resources lists: the addresses in use at one connection (`taken`), the
    http resources (`kind=http`), the multicast resources (`kind=multicast`), the
    Bluetooth radios (`kind=bluetooth`) or the tcp resources."""
    taken = query.get("taken")
    if taken is not None:
        return list(service.taken_addresses(taken))
    if query.get("kind") == "http":
        return service.http_resources()
    if query.get("kind") == "multicast":
        return service.multicast_resources()
    if query.get("kind") == "bluetooth":
        return service.bluetooth_resources()
    return service.resources()


def build_setup_routes(  # noqa: C901  # the count is the sum of small, independent handlers
    api: SetupApi | None, error: Callable[..., JSONResponse], language: Callable[[], str]
) -> list[Route]:
    def guarded(handler: Callable[[Request, SetupApi], Any]):
        async def run(request: Request) -> Response:
            if api is None:
                return error("setup_unavailable", 503)
            try:
                return await handler(request, api)
            except ToolError as refused:
                return error(refused.code, STATUS.get(refused.code, 400))

        return run

    async def plugins(request: Request, service: SetupApi) -> Response:
        kind = request.query_params.get("kind", "")
        if kind not in ("", "export"):
            return error("invalid_parameter", 422, name="kind")
        return JSONResponse({"items": service.plugins(language(), kind)})

    async def draft_of(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            raise ToolError("invalid_parameter") from None
        if not isinstance(body, dict):
            raise ToolError("invalid_parameter")
        return body

    async def test(request: Request, service: SetupApi) -> Response:
        return JSONResponse(await service.test(await draft_of(request), language()))

    async def broker_test(request: Request, service: SetupApi) -> Response:
        return JSONResponse(await service.broker_test(await draft_of(request)))

    async def broker_topics(request: Request, service: SetupApi) -> Response:
        return JSONResponse(await service.broker_topics(await draft_of(request)))

    async def multicast_listen(request: Request, service: SetupApi) -> Response:
        return JSONResponse(await service.multicast_listen(await draft_of(request)))

    async def bluetooth_search(request: Request, service: SetupApi) -> Response:
        return JSONResponse(await service.bluetooth_search(await draft_of(request)))

    async def resources(request: Request, service: SetupApi) -> Response:
        return JSONResponse({"items": _resource_items(request.query_params, service)})

    async def confirm(request: Request, service: SetupApi) -> Response:
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            raise ToolError("invalid_parameter") from None
        record = service.confirm_profile(*parse_confirm(body))
        return JSONResponse({"profile_check": record})

    base = f"{API_PREFIX}/setup"
    return [
        Route(f"{base}/plugins", guarded(plugins), methods=["GET"]),
        Route(f"{base}/test", guarded(test), methods=["POST"]),
        Route(f"{base}/broker/test", guarded(broker_test), methods=["POST"]),
        Route(f"{base}/broker/listen", guarded(broker_topics), methods=["POST"]),
        Route(f"{base}/multicast/listen", guarded(multicast_listen), methods=["POST"]),
        Route(f"{base}/bluetooth/search", guarded(bluetooth_search), methods=["POST"]),
        Route(f"{base}/resources", guarded(resources), methods=["GET"]),
        Route(f"{base}/profile-check", guarded(confirm), methods=["POST"]),
    ]


class EditorApi(Protocol):
    def catalog(self) -> dict[str, Any]: ...

    async def check(
        self, plugin: str, instance_id: str, settings: Mapping[str, object], language: str
    ) -> dict[str, Any]: ...


def build_editor_routes(
    api: EditorApi | None, error: Callable[..., JSONResponse], language: Callable[[], str]
) -> list[Route]:
    """The routes of the editor of computed values: what can be chosen, and the check of a
    draft with its preview. The check changes nothing; it is for the operator like saving."""

    async def catalog(request: Request) -> Response:
        if api is None:
            return error("setup_unavailable", 503)
        return JSONResponse(api.catalog())

    async def check(request: Request) -> Response:
        if api is None:
            return error("setup_unavailable", 503)
        try:
            try:
                body = await request.json()
            except (ValueError, RecursionError):
                raise _Bad("body") from None
            plugin, instance_id, settings = parse_check(body)
        except _Bad as bad:
            return error("invalid_parameter", 422, name=bad.name)
        try:
            return JSONResponse(await api.check(plugin, instance_id, settings, language()))
        except ToolError as refused:
            return error(refused.code, EDITOR_STATUS.get(refused.code, 400))

    base = f"{API_PREFIX}/setup"
    return [
        Route(f"{base}/catalog", catalog, methods=["GET"]),
        Route(f"{base}/check", check, methods=["POST"]),
    ]


def parse_check(body: object) -> tuple[str, str, dict[str, Any]]:
    """Plugin, instance id and settings of a check; the shape only."""
    if not isinstance(body, dict) or set(body) != {"plugin", "id", "settings"}:
        raise _Bad("body")
    for key in ("plugin", "id"):
        value = body[key]
        if not isinstance(value, str) or not value or len(value) > MAX_TEXT:
            raise _Bad(key)
    if not isinstance(body["settings"], dict):
        raise _Bad("settings")
    return body["plugin"], body["id"], body["settings"]


def _base_revision(body: dict) -> int | None:
    base = body.get("base_revision")
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or base < 0):
        raise _Bad("base_revision")
    return base


def _required_base(body: dict) -> int:
    base = _base_revision(body)
    if base is None:
        raise _Bad("base_revision")
    return base


def parse_remove(body: object) -> int:
    if not isinstance(body, dict) or set(body) - {"base_revision"}:
        raise _Bad("body")
    return _required_base(body)


def parse_change(body: object) -> tuple[int, dict[str, Any]]:
    """Base revision and the changes of a PATCH body. Which fields may change is decided by the
    service (`not_changeable`); here only the shape: a non-empty object."""
    if not isinstance(body, dict) or set(body) - {"base_revision", "changes"}:
        raise _Bad("body")
    changes = body.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise _Bad("changes")
    if "outputs" in changes:
        if len(changes) != 1:  # releases are saved on their own
            raise _Bad(_OUTPUTS)
        _check_outputs(changes["outputs"])
    _check_change_fields(changes)
    return _required_base(body), changes


def _check_change_fields(changes: dict[str, Any]) -> None:
    """The shape of the fields of a change other than the outputs."""
    title = changes.get("title")
    if "title" in changes and (not isinstance(title, str) or len(title) > MAX_TITLE):
        raise _Bad("changes.title")
    if "display" in changes and not _display_shape_ok(changes["display"]):
        raise _Bad("changes.display")
    if "profile_check" in changes and not isinstance(changes["profile_check"], dict):
        raise _Bad("changes.profile_check")
    if "exports" in changes:
        parse_targets(changes["exports"], "changes.exports")
    if "availability" in changes and not _settings_shape_ok(changes["availability"]):
        raise _Bad("changes.availability")
    # a partial change: `{field: value | null}`, at least one field
    if "settings" in changes and not _settings_shape_ok(changes["settings"]):
        raise _Bad("changes.settings")


def _settings_shape_ok(settings: object) -> bool:
    return (
        isinstance(settings, dict)
        and bool(settings)
        and all(isinstance(name, str) for name in settings)
    )


_OUTPUTS = "changes.outputs"


def _named_entries(value: object) -> bool:
    """A non-empty object whose keys are names."""
    return (
        isinstance(value, dict)
        and bool(value)
        and all(isinstance(key, str) and 0 < len(key) <= MAX_TEXT for key in value)
    )


def _check_outputs(outputs: object) -> None:
    """`{device key: {output: entry or None}}`, the shape only; which outputs exist and
    what fits them is the service's business."""
    if not _named_entries(outputs):
        raise _Bad(_OUTPUTS)
    for device_key, entries in outputs.items():
        if not _named_entries(entries):
            raise _Bad(_OUTPUTS)
        for output, entry in entries.items():
            if entry is not None:
                _check_output(entry, f"{_OUTPUTS}.{device_key}.{output}")


def _check_output(entry: object, where: str) -> None:
    if not isinstance(entry, dict) or set(entry) - OUTPUT_KEYS:
        raise _Bad(where)
    if not isinstance(entry.get("allowed"), bool):
        raise _Bad(f"{where}.allowed")
    attached = entry.get("attached")  # null: nothing is attached
    if attached is not None and not (isinstance(attached, str) and attached in ATTACHED):
        raise _Bad(f"{where}.attached")
    if "confirm" in entry and not isinstance(entry["confirm"], bool):
        raise _Bad(f"{where}.confirm")
    name = entry.get("name", "")
    if not isinstance(name, str) or len(name.strip()) > MAX_OUTPUT_NAME:
        raise _Bad(f"{where}.name")


def _names_outputs(body: object) -> bool:
    """Whether a PATCH body asks to change releases, whatever else may be wrong with it."""
    changes = body.get("changes") if isinstance(body, dict) else None
    return isinstance(changes, dict) and "outputs" in changes


def release_refusal(request: Request, error: Callable[..., JSONResponse]) -> Response | None:
    """Releases and the master switch say what may be switched: changing them always needs
    a logged-in operator, also while there is no user yet and the access guard lets every
    request through."""
    principal: Principal | None = getattr(request.state, "principal", None)
    if principal is None:
        return error("unauthorized", 401)
    if not principal.role.allows(Role.OPERATOR):
        return error("role_forbidden", 403)
    return None


def _display_shape_ok(display: object) -> bool:
    """`{device key: [token, ...] or None}`: tokens are checked for their shape only (text, no
    duplicates, at most MAX_CHOSEN); whether a point exists is the plugin's business."""
    if not isinstance(display, dict) or not display:
        return False
    return all(
        isinstance(key, str)
        and key != ""
        and (tokens is None or (isinstance(tokens, list) and not check_display(tokens, tokens)))
        for key, tokens in display.items()
    )


def refusal(result: Any, error: Callable[..., JSONResponse]) -> Response:
    """The response to a change the integration service refused."""
    code = result.code or "invalid"
    if code == "invalid_parameter":  # a value the service found wrong (not its shape)
        return error(code, 422, name=result.field)
    params: dict[str, object] = {}
    if result.active is not None:
        params["active"] = result.active
    if getattr(result, "field", None):
        params["field"] = result.field
    if code in ("start_failed", "stop_failed") or result.rolled_back:
        params["cause"] = code
    failed = error(code, INTEGRATION_STATUS.get(code, 400), **params)
    payload = json.loads(failed.body)
    payload["issues"] = [
        {
            "path": list(i.path),
            "code": i.code,
            "params": dict(i.params),
            "message": i.message,
            "hint": i.hint,
        }
        for i in result.issues
    ]
    payload["rolled_back"] = bool(result.rolled_back)
    if getattr(result, "control_off_unsaved", False):
        payload["control_off_unsaved"] = True
    return JSONResponse(payload, status_code=failed.status_code)


def outcome(result: Any, error: Callable[..., JSONResponse]) -> Response:
    """The response to a change of the integration service, made or refused."""
    if result.ok:
        return JSONResponse(
            {
                "ok": True,
                "state": result.state,
                "revision": result.revision,
                "restart_required": result.restart_required,
            }
        )
    return refusal(result, error)


def parse_targets(raw: object, name: str) -> dict[str, Any]:
    """What to change at export targets, `{target: {new_devices?, devices?}}`; the shape only
    (whether the targets and devices exist is the service's business)."""
    if not isinstance(raw, dict) or not raw:
        raise _Bad(name)
    for target, change in raw.items():
        if (
            not target
            or not isinstance(change, dict)
            or not change
            or set(change) - {"new_devices", "devices"}
        ):
            raise _Bad(name)
        if "devices" in change and not (isinstance(change["devices"], dict) and change["devices"]):
            raise _Bad(name)
        if selection_problem({"new_devices": True, **change}) is not None:
            raise _Bad(name)
    return raw


def _add_refusal(result: Any, error: Callable[..., JSONResponse]) -> Response:
    """The response to an add the integration service refused."""
    code = result.code or "invalid"
    if code == "invalid_parameter":  # a value the service found wrong (not its shape)
        return error(code, 422, name=result.field)
    params: dict[str, object] = {}
    if result.active is not None:
        params["active"] = result.active
    if code in ("start_failed", "resource_unavailable") or result.rolled_back:
        params["cause"] = code
    failed = error(code, INTEGRATION_STATUS.get(code, 400), **params)
    payload = json.loads(failed.body)
    payload["issues"] = [
        {
            "path": list(i.path),
            "code": i.code,
            "params": dict(i.params),
            "message": i.message,
            "hint": i.hint,
        }
        for i in result.issues
    ]
    payload["rolled_back"] = bool(result.rolled_back)
    return JSONResponse(payload, status_code=failed.status_code)


async def _body_of(request: Request) -> object:
    try:
        return await request.json()
    except (ValueError, RecursionError):
        raise _Bad("body") from None


class _IntegrationHandlers:
    def __init__(
        self,
        api: IntegrationApi | None,
        error: Callable[..., JSONResponse],
        guard: Callable[[str, Mapping[str, object]], Awaitable[None]] | None,
    ) -> None:
        self._api = api
        self._error = error
        self._guard = guard

    async def add(self, request: Request) -> Response:
        error = self._error
        if self._api is None:
            return error("config_unavailable", 503)
        try:
            base, integration, resource = parse_add(await _body_of(request))
        except _Bad as bad:
            return error("invalid_parameter", 422, name=bad.name)
        if resource is not None and resource.get("kind") in ("http", "mqtt", "tcp"):
            refused = await self._network_refusal(integration, resource)
            if refused is not None:
                return refused
        result = await self._api.add(base, integration, resource)
        if not result.ok:
            return _add_refusal(result, error)
        return JSONResponse(
            {
                "ok": True,
                "state": result.state,
                "revision": result.revision,
                "restart_required": result.restart_required,
            },
            status_code=201,
        )

    async def _network_refusal(
        self, integration: Mapping[str, Any], resource: Mapping[str, object]
    ) -> Response | None:
        """The address the user typed must lie in the home network (or be a preset)."""
        if self._guard is None:
            return self._error("setup_unavailable", 503)
        try:
            await self._guard(str(integration["plugin"]), resource)
        except ToolError as refused:
            return self._error(refused.code, STATUS.get(refused.code, 400))
        return None

    async def one(self, request: Request) -> Response:
        if self._api is None:
            return self._error("config_unavailable", 503)
        found = await self._api.details(request.path_params["id"])
        if found is None:
            return self._error("not_found", 404)
        return JSONResponse(found)

    async def remove(self, request: Request) -> Response:
        if self._api is None:
            return self._error("config_unavailable", 503)
        try:
            base = parse_remove(await _body_of(request))
        except _Bad as bad:
            return self._error("invalid_parameter", 422, name=bad.name)
        return outcome(await self._api.remove(base, request.path_params["id"]), self._error)

    async def change(self, request: Request) -> Response:
        if self._api is None:
            return self._error("config_unavailable", 503)
        try:
            body = await _body_of(request)
            if _names_outputs(body) and (refused := release_refusal(request, self._error)):
                return refused
            base, changes = parse_change(body)
        except _Bad as bad:
            return self._error("invalid_parameter", 422, name=bad.name)
        result = await self._api.update(base, request.path_params["id"], changes)
        return outcome(result, self._error)


def build_integration_routes(
    api: IntegrationApi | None,
    error: Callable[..., JSONResponse],
    guard: Callable[[str, Mapping[str, object]], Awaitable[None]] | None = None,
) -> list[Route]:
    handlers = _IntegrationHandlers(api, error, guard)
    return [
        Route(f"{API_PREFIX}/integrations", handlers.add, methods=["POST"]),
        Route(f"{API_PREFIX}/integrations/{{id}}", handlers.one, methods=["GET"]),
        Route(f"{API_PREFIX}/integrations/{{id}}", handlers.remove, methods=["DELETE"]),
        Route(f"{API_PREFIX}/integrations/{{id}}", handlers.change, methods=["PATCH"]),
    ]
