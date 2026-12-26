"""The broker and the server of the device wizard: testing a typed one, listening to the topics
of a broker, and the tests of an export target."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from typing import Any

from confluxius.broker_preview import preview
from confluxius.config.validation import ConfigIssue
from confluxius.config_service import issue_of
from confluxius.core.broker_check import check_broker, generate_client_id
from confluxius.core.broker_listen import Heard, listen_broker
from confluxius.core.clock import Clock, within
from confluxius.core.tool_errors import ToolError
from confluxius.core.transport import Transport
from confluxius.i18n import Translator
from confluxius.plugin_api import (
    TARGET_PROBLEMS,
    BrokerProtocol,
    BrokerSettings,
    Connection,
    Credentials,
    PluginKind,
    Secret,
)
from confluxius.plugin_api.schema import hidden_fields, validate
from confluxius.plugin_api.setup import Attachment
from confluxius.plugins.discovery import Candidate
from confluxius.setup_addresses import AddressCheck
from confluxius.setup_forms import checks_target
from confluxius.transports.resolver import FixedAddresses
from confluxius.transports.tcp import TcpTransport

log = logging.getLogger(__name__)

TEST_TOTAL_SECONDS = 60.0
PROBE_RESPONSE_SECONDS = 5.0
MAX_TEXT = 300
# the broker of an export target, as the platform sets it up (no TLS yet)
BROKER_KEYS = frozenset({"kind", "host", "port", "username", "password"})
BROKER_KEEPALIVE = 30
LISTEN_SECONDS = 10.0
MAX_FILTER = 256
# the broker a device reads from: there is no wizard declaration to say it
_READER_BROKER = Attachment(kinds=("broker",), adapter="mqtt", default_port=1883)
# the server of an export target: the login is among the plugin's settings, there is no TLS
SERVER_KEYS = frozenset({"kind", "host", "port"})
# selected in the platform after the target exists, never typed into the wizard
PLATFORM_SETTINGS = frozenset({"include", "exclude"})


class SetupTargets:
    def __init__(
        self,
        *,
        broker: Callable[[str, BrokerSettings], BrokerProtocol] | None,
        server: Callable[[str, str, int, str], AbstractAsyncContextManager[Connection]] | None,
        dial: Callable[[str], tuple[Transport, BrokerProtocol, bool] | None],
        alone: Callable[[], AbstractContextManager[None]],
        addresses: AddressCheck,
        settings: Callable[[], Mapping[str, Any]],
        clock: Clock,
        translator: Translator,
    ) -> None:
        self._broker = broker
        self._server = server
        self._dial = dial
        self._alone = alone  # one connection test or listening at a time
        self._addresses = addresses
        self._settings = settings
        self._clock = clock
        self._translator = translator

    async def broker_test(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Log in at a typed broker and leave again."""
        if set(draft) != {"resource"}:
            raise ToolError("invalid_parameter")
        with self._alone():
            return await self._try_broker(_READER_BROKER, draft["resource"])

    async def broker_topics(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        """What arrives on a topic filter: at a typed broker, or at that of a device that
        runs. Nothing is published and nothing is kept."""
        if set(draft) not in ({"filter", "resource"}, {"filter", "id"}):
            raise ToolError("invalid_parameter")
        topic_filter = draft["filter"]
        if not isinstance(topic_filter, str) or not 0 < len(topic_filter) <= MAX_FILTER:
            raise ToolError("invalid_filter")
        with self._alone():
            if "id" in draft:
                heard = await self._heard_by(draft["id"], topic_filter)
            else:
                heard = await self._heard_at(draft["resource"], topic_filter)
        return {
            "ok": heard.problem is None,
            "problem": heard.problem,
            "topics": preview(heard.messages),
            "truncated": heard.truncated,
        }

    async def _heard_by(self, instance: object, topic_filter: str) -> Heard:
        try:
            dialed = self._dial(instance) if isinstance(instance, str) else None
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("broker listen: no connection: %s", type(error).__name__)
            raise ToolError("test_failed") from None
        if dialed is None:
            raise ToolError("not_found")
        return await self._listen(*dialed, topic_filter)

    async def _heard_at(self, resource: object, topic_filter: str) -> Heard:
        addresses, port, protocol, login = await self._broker_login(_READER_BROKER, resource)
        transport = self._broker_transport(addresses, port)
        return await self._listen(transport, protocol, login, topic_filter)

    async def _listen(
        self, transport: Transport, protocol: BrokerProtocol, login: bool, topic_filter: str
    ) -> Heard:
        if not protocol.valid_filter(topic_filter):
            raise ToolError("invalid_filter")
        return await listen_broker(
            transport,
            protocol,
            self._clock,
            topic_filter,
            LISTEN_SECONDS,
            had_credentials=login,
        )

    async def test_export(self, target: Candidate, draft: Mapping[str, Any]) -> dict[str, Any]:
        """The test of an export target: at a server of its own or at a broker."""
        wizard = getattr(target.plugin_class, "wizard", None)
        if wizard is not None and tuple(wizard.attachment.kinds) == ("server",):
            assert target.plugin_class is not None  # it declares the wizard
            if not checks_target(target.plugin_class):
                raise ToolError("invalid_parameter")
            return await self._test_server(target, draft)
        return await self._test_broker(target, draft)

    async def _test_broker(self, candidate: Candidate, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Log in at the broker and leave again; nothing is published and nothing is kept."""
        if set(draft) != {"plugin", "resource"}:
            raise ToolError("invalid_parameter")
        attachment = self._broker_attachment(candidate)
        return await self._try_broker(attachment, draft["resource"])

    async def _test_server(self, candidate: Candidate, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Let the plugin ask the server whether it would take its values; nothing is written
        and nothing is kept."""
        if set(draft) != {"plugin", "resource", "settings"}:
            raise ToolError("invalid_parameter")
        cls: Any = candidate.plugin_class
        typed = self._typed_server(draft["resource"])
        given = draft["settings"]
        if not isinstance(given, Mapping) or PLATFORM_SETTINGS & set(given):
            raise ToolError("invalid_parameter")
        schema = cls.settings_schema
        # what does not apply (the fields of the other version) is not used at all
        hidden = hidden_fields(schema, given)
        values, found = validate(schema, {k: v for k, v in given.items() if k not in hidden})
        if found:
            return {"ok": False, "problem": "invalid_settings", "issues": self._findings(found)}
        attachment = cls.wizard.attachment
        address, port = await self._checked_server(attachment, typed)
        server = self._server
        if server is None:
            raise ToolError("setup_unavailable")

        async def ask() -> object:
            async with server(attachment.adapter, address, port, typed["host"]) as probe:
                try:
                    return await cls.check_target(values, probe)
                except ToolError:
                    # the plugin's own: its code would reach the answer, so it is a failure
                    log.error("server test: ToolError")
                    raise ToolError("test_failed") from None

        try:
            problem = await within(self._clock, ask(), TEST_TOTAL_SECONDS)
        except TimeoutError:
            raise ToolError("timeout") from None
        except ToolError:
            raise
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("server test: %s", type(error).__name__)
            raise ToolError("test_failed") from None
        if problem is not None and not (isinstance(problem, str) and problem in TARGET_PROBLEMS):
            log.error("server test: the plugin returned no known problem")
            raise ToolError("test_failed")
        return {"ok": problem is None, "problem": problem}

    def _findings(self, found) -> list[dict[str, Any]]:
        """Findings at the settings in the shape the add of an instance reports them."""
        language = str(self._settings().get("language", "en"))
        shown = [
            issue_of(
                ConfigIssue("", ("integrations", 0, "settings", *i.path), None, i.code, i.params),
                language,
                self._translator,
            )
            for i in found
        ]
        return [
            {
                "path": list(i.path),
                "code": i.code,
                "params": dict(i.params),
                "message": i.message,
                "hint": i.hint,
            }
            for i in shown
        ]

    async def check_added(self, candidate: Candidate | None, resource: Mapping[str, Any]) -> bool:
        """The address of a broker or server that is about to be added, checked as for the test;
        False for a resource that is neither."""
        wizard = None if candidate is None else getattr(candidate.plugin_class, "wizard", None)
        shape = {k: v for k, v in resource.items() if k != "id"}
        if resource.get("kind") == "mqtt":
            typed = self._typed_broker(shape)
            await self._checked_broker(self._added_broker(candidate), typed)
            return True
        if wizard is not None and tuple(wizard.attachment.kinds) == ("server",):
            await self._checked_server(wizard.attachment, self._typed_server(shape))
            return True
        return False

    async def _try_broker(self, attachment: Attachment, resource: object) -> dict[str, Any]:
        """Log in at a typed broker and leave again."""
        addresses, port, protocol, login = await self._broker_login(attachment, resource)
        problem = await check_broker(
            self._broker_transport(addresses, port),
            protocol,
            self._clock,
            PROBE_RESPONSE_SECONDS,
            had_credentials=login,
        )
        return {"ok": problem is None, "problem": problem}

    async def _broker_login(
        self, attachment: Attachment, resource: object
    ) -> tuple[list[str], int, BrokerProtocol, bool]:
        """The checked addresses of a typed broker, the protocol with its login, and whether
        there is one."""
        typed = self._typed_broker(resource)
        addresses, port = await self._checked_broker(attachment, typed)
        username = typed.get("username") or ""
        credentials = (
            Credentials(username, Secret(typed.get("password") or "")) if username else None
        )
        settings = BrokerSettings(generate_client_id(), BROKER_KEEPALIVE, credentials)
        try:
            if self._broker is None:
                raise LookupError("no broker adapter")
            protocol = self._broker(attachment.adapter, settings)
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("broker test: no protocol: %s", type(error).__name__)
            raise ToolError("test_failed") from None
        return addresses, port, protocol, credentials is not None

    def _broker_transport(self, addresses: list[str], port: int) -> TcpTransport:
        """A connection to a broker that tries each checked address in turn, no other."""
        return TcpTransport(self._clock, addresses[0], port, resolver=FixedAddresses(addresses))

    async def _checked_broker(
        self, attachment: Attachment, typed: Mapping[str, Any]
    ) -> tuple[list[str], int]:
        """Every checked address and the port of a typed broker."""
        port = typed.get("port")
        if port is None:
            port = attachment.default_port or 1883
        return await self._addresses.every(typed["host"], port), port

    @staticmethod
    def _broker_attachment(candidate: Candidate | None):
        wizard = None if candidate is None else getattr(candidate.plugin_class, "wizard", None)
        if wizard is None or tuple(wizard.attachment.kinds) != ("broker",):
            raise ToolError("invalid_parameter")
        return wizard.attachment

    def _added_broker(self, candidate: Candidate | None):
        """Who may bring a broker connection: an export target set up for one, and a device
        or service plugin that reads a broker."""
        manifest = None if candidate is None else candidate.manifest
        reads = manifest is not None and manifest.kind != PluginKind.EXPORT.value
        if manifest is not None and reads and "mqtt" in manifest.adapters:
            return _READER_BROKER
        return self._broker_attachment(candidate)

    @staticmethod
    def _typed_broker(resource: object) -> dict[str, Any]:
        """The shape of a broker typed by the user; the address is checked by `netguard`."""
        if not isinstance(resource, Mapping) or set(resource) - BROKER_KEYS:
            raise ToolError("invalid_parameter")
        host, port = resource.get("host"), resource.get("port")
        if resource.get("kind") != "mqtt" or not isinstance(host, str):
            raise ToolError("invalid_parameter")
        if not host:
            raise ToolError("unsupported_host")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
            raise ToolError("invalid_parameter")
        for key in ("username", "password"):
            value = resource.get(key)
            if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT):
                raise ToolError("invalid_parameter")
        if resource.get("password") and not resource.get("username"):
            raise ToolError("invalid_parameter")
        return dict(resource)

    @staticmethod
    def _typed_server(resource: object) -> dict[str, Any]:
        """The shape of a server typed by the user; the address is checked by `netguard`."""
        if not isinstance(resource, Mapping) or set(resource) - SERVER_KEYS:
            raise ToolError("invalid_parameter")
        host, port = resource.get("host"), resource.get("port")
        if resource.get("kind") != "http" or not isinstance(host, str):
            raise ToolError("invalid_parameter")
        if not host:
            raise ToolError("unsupported_host")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
            raise ToolError("invalid_parameter")
        return dict(resource)

    async def _checked_server(
        self, attachment: Attachment, typed: Mapping[str, Any]
    ) -> tuple[str, int]:
        """The one checked address and the port of a typed server."""
        port = typed.get("port")
        if port is None:
            port = attachment.default_port
            assert port is not None  # `check_setup` wants one of a server
        return await self._addresses.one(typed["host"], port), port
