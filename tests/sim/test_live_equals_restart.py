"""What the platform says about devices that were set up, changed and removed while it runs is what
it says about them after a restart.

Two ways lead to the same setup: the live hooks of the integration service and the start from the
saved version. A test of one of them does not notice when the other leaves something out, so this
one compares every answer of the API, not a chosen field."""

import asyncio
from collections.abc import Iterator
from pathlib import Path

import httpx
from test_eastron_reading import EastronSlave, meter
from test_reading_end_to_end import QuietPlatform, free_port

from confluxius.app import App
from confluxius.setup_addresses import AddressCheck
from confluxius.simulator.http import HttpDevice, load_routes
from confluxius.simulator.mqtt import MqttBroker
from confluxius.simulator.tcp import serve_tcp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "shelly"
PASSWORD = "ein-langes-Kennwort-42"
PLUG = "shelly:AABBCCDDEEFF"
LISTS = (
    "health",
    "devices",
    "entities",
    "states",
    "plugins",
    "integrations",
    "balance/assignment",
    "balance/now",
    "exports",
    "outputs",
    "control",
    "automations",
    "notifications",
    "series",
    "config/master",
    "setup/plugins",
    "setup/resources",
    "setup/resources?kind=http",
    "setup/resources?taken=bus",
)
# what differs between any two moments of one run as well: times, durations and counters since the
# start. Everything else has to be the same; a new field is compared without being named here
PASSING = frozenset(
    {
        *("measured_at", "received_at", "started_at", "next_run", "last_success_at", "at"),
        *(
            "duration_seconds",
            "last_duration",
            "uptime_seconds",
            "runs",
            "errors",
            "timeouts",
            "sent",
            "coalesced",  # a value overtaken by the next one before it went out
            "tokens",
            "last_duration_seconds",
        ),
        *("loop", "load", "database", "history", "statistics"),
    }
)
# a device that has been silent since the start: what it told about itself is not known in this run
UNTIL_IT_ANSWERS = frozenset({"integrations > items > garage > profile_in_use > model"})
PATIENCE_SECONDS = 60.0
CATCH_UP_SECONDS = 25.0  # after a restart, until everything has to be said again


def facts(value: object, path: tuple[str, ...] = ()) -> Iterator[tuple[str, object]]:
    """Every single statement of an answer under a readable path, without `PASSING`."""
    if isinstance(value, dict) and value:
        for key, item in value.items():
            if key not in PASSING:
                yield from facts(item, (*path, str(key)))
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            yield from facts(item, (*path, name_of(item, index)))
    else:
        yield " > ".join(path), value


def name_of(item: object, index: int) -> str:
    if isinstance(item, dict):
        for key in ("uid", "entity_uid", "id", "group"):
            if key in item:
                return str(item[key])
    return str(index)


def differences(live: dict[str, object], after: dict[str, object]) -> dict[str, tuple]:
    gone = "(fehlt)"
    return {
        key: (live.get(key, gone), after.get(key, gone))
        for key in sorted({*live, *after} - UNTIL_IT_ANSWERS)
        if live.get(key, gone) != after.get(key, gone)
    }


class Home:
    """The devices around the platform; they live on while the platform restarts."""

    def __init__(self, tmp_path):
        self.platform = QuietPlatform(tmp_path)
        self.web, self.bus, self.plug, self.broker, self.nobody = (free_port() for _ in range(5))
        inputs, holding = meter("sdm120")
        self.slaves = {
            unit: EastronSlave(unit, inputs=dict(inputs), holding=holding) for unit in (1, 2, 3)
        }
        self.revision = None
        (self.platform.config_dir / "confluxius.yaml").write_text(
            f"web: {{port: {self.web}}}\n"
            "plugins: {allow_unverified_profiles: true}\n"
            "scheduler: {restore_grace_seconds: 1}\n",
            encoding="utf-8",
        )

    async def run(self, during):
        """One run of the platform from start to stop, `during(session)` in between."""
        plug = HttpDevice(
            auth="basic",
            username="admin",
            password="pw",
            routes=load_routes(FIXTURES / "routes_gen1_plugs.yaml"),
        )
        broker = MqttBroker()
        bus_server = await serve_tcp(list(self.slaves.values()), "127.0.0.1", self.bus)
        plug_server = await plug.serve("127.0.0.1", self.plug)
        await broker.start("127.0.0.1", self.broker)
        app = App(self.platform)
        task = asyncio.create_task(app.run())
        try:
            base = f"http://127.0.0.1:{self.web}/api/v1/"
            async with httpx.AsyncClient(base_url=base, timeout=30) as client:
                session = Session(self, client)
                await session.log_in(app)
                return await during(session)
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            for server in (bus_server, plug_server):
                server.close()
            plug.drop_connections()
            await broker.close()
            assert code == 0


class Session:
    """A logged-in operator at the running platform."""

    def __init__(self, home, client):
        self.home = home
        self.client = client

    async def log_in(self, app):
        await until(lambda: app.web is not None and app.web.started)
        code = self.home.platform.data_dir / "setup-code.txt"
        if code.exists():
            made = await self.client.post(
                "auth/setup",
                json={"code": code.read_text("utf-8"), "name": "admin", "password": PASSWORD},
            )
            assert made.status_code == 201, made.text
        reply = await self.client.post("auth/login", json={"name": "admin", "password": PASSWORD})
        self.client.headers["Authorization"] = f"Bearer {reply.json()['token']}"

    async def get(self, path):
        reply = await self.client.get(path)
        assert reply.status_code == 200, f"{path}: {reply.text}"
        return reply.json()

    async def save(self, method, path, **body):
        """A change on the newest version; it has to work without a restart."""
        body = {"base_revision": self.home.revision, **body}
        reply = await self.client.request(method, path, json=body)
        assert reply.status_code in (200, 201), f"{method} {path}: {reply.text}"
        assert reply.json()["restart_required"] is False
        self.home.revision = reply.json()["revision"]

    async def add(self, plugin, name, resource, address=None, **more):
        """A device the way the wizard adds it; `resource`: a new one, or the id of a used one."""
        fresh = isinstance(resource, dict)
        connection = {"resource": resource["id"] if fresh else resource}
        if address is not None:
            connection["address"] = address
        entry = {"id": name, "plugin": plugin, "connection": connection, **more}
        body = {"integration": entry, **({"resource": resource} if fresh else {})}
        await self.save("POST", "integrations", **body)

    async def everything(self):
        """All statements of the API at this moment."""
        said = {path: await self.get(path) for path in LISTS}
        for item in said["integrations"]["items"]:
            path = f"integrations/{item['id']}"
            said[path] = await self.get(path)
        for item in said["devices"]["items"]:
            for part in ("", "/diagnostics", "/raw-values"):
                path = f"devices/{item['uid']}{part}"
                said[path] = await self.get(path)
        return dict(facts(said))

    async def settled(self, **qualities):
        """All statements once nothing moves any more and each device named in `qualities` has only
        values of that quality."""
        wanted = {key.replace("__", ":"): value for key, value in qualities.items()}

        def calm(now, before):
            return now == before and all(
                {v for k, v in now.items() if f"> {device}:" in k and k.endswith("> quality")}
                == {quality}
                for device, quality in wanted.items()
            )

        before, now = None, await self.everything()
        end = asyncio.get_running_loop().time() + PATIENCE_SECONDS
        while not calm(now, before):
            assert asyncio.get_running_loop().time() < end, differences(before or {}, now)
            await asyncio.sleep(1.2)
            before, now = now, await self.everything()
        return now

    async def gone(self, device):
        """Until the platform has given the values of a silent device up."""
        end = asyncio.get_running_loop().time() + PATIENCE_SECONDS
        while any(
            state["value"] is not None
            for state in (await self.get("states"))["items"]
            if state["entity_uid"].startswith(f"{device}:")
        ):
            assert asyncio.get_running_loop().time() < end
            await asyncio.sleep(0.3)

    async def compared_with(self, live):
        """What differs from `live`, once nothing does or the platform had time enough."""
        end = asyncio.get_running_loop().time() + CATCH_UP_SECONDS
        while found := differences(live, await self.everything()):
            if asyncio.get_running_loop().time() > end:
                break
            await asyncio.sleep(0.3)
        return found


async def until(predicate):
    end = asyncio.get_running_loop().time() + PATIENCE_SECONDS
    while not predicate():
        assert asyncio.get_running_loop().time() < end
        await asyncio.sleep(0.05)


def sdm120(title):
    return {
        "title": title,
        "profile": "sdm120",
        "variant": "modbus",
        "settings": {"interval_seconds": 2},  # three of them fit on the bus also before a reading
    }


async def set_up(session):
    """Three meters on one bus, a plug with a password, a plug that never answers, a computed
    value and an export target."""
    home = session.home
    here = {"host": "127.0.0.1"}
    bus = {"id": "bus", "kind": "tcp", "adapter": "modbus_tcp", "port": home.bus, **here}
    await session.add("eastron", "netz", bus, 1, **sdm120("Netz"))
    await session.add("eastron", "keller", "bus", 2, **sdm120("Keller"))
    await session.add("eastron", "garage", "bus", 3, **sdm120("Garage"))
    http = {"kind": "http", "adapter": "http", **here}
    login = {"username": "admin", "password": "pw"}
    plug = {"id": "dose_netz", "port": home.plug, **http, **login}
    await session.add("shelly", "dose", plug, title="Dose", settings={"interval_seconds": 1})
    silent = {"id": "stumm_netz", "port": home.nobody, **http}
    await session.add("tasmota", "stumm", silent, title="Stumme Dose")
    await session.settled(eastron__netz="valid", eastron__keller="valid", eastron__garage="valid")
    total = {
        "key": "summe",
        "name": "Summe",
        "measurement_class": "power",
        "unit": "W",
        "formula": "a + b",
        "inputs": [
            {"name": "a", "source": "eastron:netz:active_power"},
            {"name": "b", "source": "eastron:keller:active_power"},
        ],
    }
    calc = {"id": "rechnung", "plugin": "computed", "title": "Rechnung"}
    await session.save(
        "POST", "integrations", integration={**calc, "settings": {"values": [total]}}
    )
    target = {"id": "broker", "kind": "mqtt", "port": home.broker, **here}
    everything = {"new_devices": True, "devices": {}}
    await session.add("mqtt_export", "ziel", target, title="Ziel", export_selection=everything)
    return {"eastron__netz": "valid", "eastron__keller": "valid", "computed__rechnung": "valid"}


async def change(session):
    """Names, a role, the shown values, an address, an output, a selection and an automation; one
    meter stops answering."""
    meter_changes = {
        "title": "Hauptzähler",
        "settings": {"interval_seconds": 3},
        "entities": {"active_power": {"role": "grid_power"}},
        "display": {"netz": ["voltage", "active_power"]},
    }
    await session.save("PATCH", "integrations/netz", changes=meter_changes)
    await session.save("PATCH", "integrations/stumm", changes={"title": "Alte Dose"})
    relay = {"allowed": True, "attached": "light", "name": "Lampe"}
    await session.save(
        "PATCH",
        "integrations/dose",
        changes={"outputs": {PLUG.partition(":")[2]: {"relay_0": relay}}},
    )
    chosen = {"ziel": {"new_devices": False, "devices": {"eastron:keller": "none"}}}
    await session.save("PUT", "exports/selection", targets=chosen)
    rule = {
        "id": "abends",
        "name": "Abends aus",
        "trigger": [{"time": {"at": "22:00"}}],
        "action": [{"output": {"device": PLUG, "output": "relay_0", "do": "off"}}],
    }
    await session.save("PUT", "automations/abends", rule=rule)
    entities = (await session.get("entities"))["items"]
    voltage = next(e for e in entities if e["uid"] == "eastron:netz:voltage")
    named = await session.client.put(
        f"entities/{voltage['entity_id']}/name", json={"name": "Spannung im Keller"}
    )
    assert named.status_code == 200, named.text
    await session.settled(eastron__garage="valid")  # read once in this run
    session.home.slaves[3].faults.silent = True
    await session.gone("eastron:garage")
    return {"eastron__netz": "valid", "eastron__garage": "unavailable"}


async def remove(session):
    """A meter others depend on, one that is silent, a plug that never answered and the target."""
    for name in ("keller", "garage", "stumm", "ziel"):
        await session.save("DELETE", f"integrations/{name}")
    # said here once: the comparison does not see what is wrong before and after alike
    devices = (await session.get("devices"))["items"]
    assert {d["uid"] for d in devices if d["orphaned"]} == {"eastron:keller", "eastron:garage"}
    return {"eastron__netz": "valid", "eastron__keller": "unavailable"}


def home_of(tmp_path, monkeypatch):
    async def one(self, host, port):  # the devices of these tests are on this machine
        return await self._netcheck(host, port, allow_loopback=True, **self._options())

    monkeypatch.setattr(AddressCheck, "one", one)
    return Home(tmp_path)


def test_every_answer_is_the_same_after_a_restart(tmp_path, monkeypatch):
    home = home_of(tmp_path, monkeypatch)

    def compare(step):
        async def live(session):
            return await session.settled(**await step(session))

        before = asyncio.run(home.run(live))
        return asyncio.run(home.run(lambda session: session.compared_with(before)))

    found = {step.__name__: compare(step) for step in (set_up, change, remove)}
    assert found == {"set_up": {}, "change": {}, "remove": {}}, "\n".join(
        f"{step} | {key}: {live!r} -> {after!r}"
        for step, items in found.items()
        for key, (live, after) in items.items()
    )
