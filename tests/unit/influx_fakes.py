"""Stand-ins for the plugin context, the history feed and an InfluxDB behind the HTTP
connection, for the tests of the InfluxDB export."""

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import h11

from confluxius.integrations.influxdb_export.plugin import InfluxdbExport
from confluxius.plugin_api import DeviceInfo, EntityInfo, HistoryRow, Quality
from confluxius.plugin_api.history import HistoryBacklog, HistoryBatch
from confluxius.plugin_api.http import HttpResponse
from confluxius.plugin_api.schema import validate

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
NOW_MS = int(NOW.timestamp() * 1000)
OLD_MS = NOW_MS - 30 * 86_400_000
FIXTURES = Path(__file__).parent.parent / "fixtures" / "influxdb"
DEVICE = DeviceInfo(uid="d", name="WR")


def row(number, value=None, *, entity="sensor.a", ts=OLD_MS):
    info = EntityInfo(
        entity_uid=f"sim/{entity}",
        entity_id=entity,
        name=entity,
        entity_type="sensor",
        measurement_class="power",
        unit="W",
        value_behavior="measurement",
        device=DEVICE,
    )
    value = Decimal(number) if value is None else value
    return HistoryRow(info, ts + number, value, Quality.VALID)


def rows(count, **kwargs):
    """Rows 1..count whose number is their value."""
    return [row(number, **kwargs) for number in range(1, count + 1)]


def numbers(body):
    """The values of the lines of a request body, as whole numbers."""
    return [int(found) for found in re.findall(rb" value=([0-9]+) ", body)]


def answer(status, body=b"", headers=()):
    return HttpResponse(status, "x", tuple(headers), body)


def accepted(_lines=None):
    return answer(204)


def recorded(version, case, dropped=None):
    """A recorded answer as a template: the number of dropped points becomes `dropped`."""
    cases = json.loads((FIXTURES / f"v{version}.json").read_text("utf-8"))["cases"]
    found = next(c for c in cases if c["case"] == case)
    text = found["body"]
    if dropped is not None:
        text = re.sub(r"dropped=\d+", f"dropped={dropped}", text)
        text = re.sub(r"dropped \d+ points", f"dropped {dropped} points", text)
    return answer(found["status"], text.encode())


class FakeFeed:
    """Rows numbered from 1; `hidden`, `unreadable` and `unassigned` are sets of numbers,
    `held` is a number the feed stops before."""

    def __init__(self, items, events):
        self.items = list(items)
        self.events = events
        self.position = 0
        self.hidden, self.unreadable, self.unassigned = set(), set(), set()
        self.held = None
        self.gap = None
        self.reads, self.commits = [], []

    async def read(self, limit=5000):
        self.reads.append(limit)
        self.events.append(("read", limit))
        end = min(len(self.items), self.position + limit)
        blocked = self.held is not None and end >= self.held
        if blocked:
            end = max(self.position, self.held - 1)
        looked = range(self.position + 1, end + 1)
        skipped = self.hidden | self.unreadable | self.unassigned
        return HistoryBatch(
            rows=tuple(self.items[n - 1] for n in looked if n not in skipped),
            unreadable=sum(n in self.unreadable for n in looked),
            unassigned=sum(n in self.unassigned for n in looked),
            end=end,
            more=not blocked and end < len(self.items),
        )

    async def commit(self, batch):
        self.commits.append(batch.end)
        self.position = max(self.position, batch.end)

    async def backlog(self):
        waiting = self.position < len(self.items)
        return HistoryBacklog(self.items[self.position].ts_ms if waiting else None, self.gap)


class FakeInflux:
    """The HTTP connection; `answer(lines)` returns a response or an exception to raise."""

    def __init__(self):
        self.answer = accepted
        self.has_credentials = False
        self.bodies, self.requests, self.priorities = [], [], []
        self.accepted = []  # the bodies answered with 204

    @asynccontextmanager
    async def transaction(self, priority):
        self.priorities.append(priority)
        yield self

    async def request(self, method, path, *, query=None, headers=(), body=b""):
        self.requests.append((method, path, dict(query or {}), list(headers)))
        self.bodies.append(body)
        result = self.answer(body.split(b"\n"))
        if isinstance(result, Exception):
            raise result
        if result.status == 204:
            self.accepted.append(body)
        return result


def settings(**changes):
    given = {"version": 1, "database": "db", **changes}
    result, issues = validate(InfluxdbExport.settings_schema, given)
    assert not issues, issues
    return result


class FakeContext:
    def __init__(self, items=(), history=True, **changes):
        self.settings = settings(**changes)
        self.log = logging.getLogger("test.influxdb")
        self.events = []  # ("read", limit) and ("sleep", seconds), in order
        self.sleeps = []
        self.elapsed = 0.0
        self.feed = FakeFeed(items, self.events)
        self.history = history
        self.influx = FakeInflux()
        self.selections = []
        self.on_sleep = None

    def history_feed(self, selection=None):
        self.selections.append(selection)
        return self.feed if self.history else None

    def connection(self):
        return self.influx

    def utc_now(self):
        return NOW + timedelta(seconds=self.elapsed)

    def monotonic(self):
        return self.elapsed

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.events.append(("sleep", seconds))
        self.elapsed += seconds
        if self.on_sleep is not None:
            self.on_sleep()
        await asyncio.sleep(0)


def run_plugin(context, until, steps=20_000):
    """Run a new plugin on `context` until `until()` holds; returns the plugin."""

    async def scenario():
        plugin = InfluxdbExport()
        await plugin.setup(context)
        task = asyncio.create_task(plugin.run())
        try:
            for _ in range(steps):
                await asyncio.sleep(0)
                if task.done():
                    task.result()
                    raise AssertionError("run ended")
                if until():
                    return plugin
            raise AssertionError(f"not reached, position {context.feed.position}")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return asyncio.run(scenario())


# --- a real server on 127.0.0.1, for the tests with the running platform ------------------------


@dataclass
class Reply:
    status: int = 204
    body: bytes = b""
    delay: float = 0.0  # seconds before the status line and the headers
    pause: float = 0.0  # seconds between the headers and the body
    close: bool = False  # close the connection without an answer
    headers: tuple = ()


@dataclass(frozen=True)
class Received:
    method: str
    path: str
    query: dict
    headers: dict  # names in lower case
    lines: tuple


class ScriptedInflux:
    """Answers every POST with what `respond(request)` says. `accepted` holds the requests that
    got their 204; it can be stopped and started again on the same port."""

    def __init__(self, port):
        self.port = port
        self.respond = lambda _request: Reply()
        self.requests, self.accepted = [], []
        self._server = None
        self._open = {}  # task -> writer

    async def start(self):
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", self.port)

    async def stop(self):
        if self._server is None:
            return
        self._server.close()
        for task, writer in list(self._open.items()):
            writer.transport.abort()
            task.cancel()
        await asyncio.gather(*self._open, return_exceptions=True)
        await self._server.wait_closed()
        self._server = None

    async def _serve(self, reader, writer):
        self._open[asyncio.current_task()] = writer
        connection = h11.Connection(h11.SERVER)
        try:
            while True:
                request = await self._receive(connection, reader)
                if request is None:
                    return
                reply = self.respond(request)
                self.requests.append(request)
                if reply.close:
                    return
                await asyncio.sleep(reply.delay)
                headers = [] if reply.status == 204 else [("Content-Length", str(len(reply.body)))]
                headers += list(reply.headers)
                writer.write(
                    connection.send(h11.Response(status_code=reply.status, headers=headers))
                )
                await writer.drain()
                await asyncio.sleep(reply.pause)
                if reply.body:
                    writer.write(connection.send(h11.Data(data=reply.body)))
                connection.send(h11.EndOfMessage())
                await writer.drain()
                if reply.status == 204:
                    self.accepted.append(request)
                connection.start_next_cycle()
        except (OSError, h11.ProtocolError):
            pass  # the client gave up waiting
        finally:
            self._open.pop(asyncio.current_task(), None)
            writer.close()

    @staticmethod
    async def _receive(connection, reader):
        head, body = None, b""
        while True:
            event = connection.next_event()
            if event is h11.NEED_DATA:
                connection.receive_data(await reader.read(65536))
            elif isinstance(event, h11.Request):
                head = event
            elif isinstance(event, h11.Data):
                body += bytes(event.data)
            elif isinstance(event, h11.EndOfMessage):
                address = urlsplit(head.target.decode())
                return Received(
                    head.method.decode(),
                    address.path,
                    dict(parse_qsl(address.query)),
                    {k.decode(): v.decode() for k, v in head.headers},
                    tuple(body.split(b"\n")),
                )
            else:
                return None  # the connection was closed

    def values(self, entity_id, requests=None):
        """(value, time) of the accepted points of one entity that are the test's own (whole
        numbers from 1000), in the order they arrived; a point sent twice counts once."""
        pattern = re.compile(
            rf",entity={re.escape(entity_id)}[, ].*value=([0-9]{{4}}) ([0-9]+)$".encode()
        )
        found = {}
        for request in self.accepted if requests is None else requests:
            for line in request.lines:
                hit = pattern.search(line)
                if hit:
                    found.setdefault((int(hit[1]), int(hit[2])), None)
        return [value for value, _time in found]
