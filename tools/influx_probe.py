"""Records how real InfluxDB servers answer failed writes, for the tests of the InfluxDB export.

It starts a throwaway container of its own, bound to 127.0.0.1, with random credentials, and
removes it at the end. It talks to nothing else: there is no option for another address, it
stops if the port is taken, and it creates nothing before its own credentials worked. What was
written is read back, so that `others_written` and `rejected` do not rest on the answer's text.

    python tools/influx_probe.py --version 1 --out tests/fixtures/influxdb/v1.json
"""

from __future__ import annotations

import argparse
import base64
import csv
import io
import json
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import urlencode

HOST = "127.0.0.1"
PORTS = {1: 18086, 2: 18087}
IMAGES = {1: "influxdb:1.8", 2: "influxdb:2.7"}
MAX_BODY = 200_000  # the body limit set on version 1, for the case "too_large"
DAY = 86_400_000
HOUR = 3_600_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def escape_tag(text: str) -> str:
    return text.replace(",", "\\,").replace("=", "\\=").replace(" ", "\\ ")


def escape_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


class Server:
    def __init__(self, version: int) -> None:
        self.version = version
        self.port = PORTS[version]
        self.name = f"confluxius-probe-v{version}"
        self.user = "admin"
        self.password = secrets.token_urlsafe(18)
        self.token = secrets.token_urlsafe(32)
        self.reader = secrets.token_urlsafe(18)  # v1: password of the reader; v2: its token
        self.org_id = ""
        self.extra_secrets: list[str] = []
        self.now = int(time.time() * 1000)

    # --- transport ------------------------------------------------------------------------------

    def request(self, method, path, query=None, headers=None, body=None):
        url = f"http://{HOST}:{self.port}{path}"
        if query:
            url += "?" + urlencode(query)
        request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with _OPENER.open(request, timeout=30) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def basic(self, user, password):
        return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def login(self):
        if self.version == 1:
            return self.basic(self.user, self.password)
        return f"Token {self.token}"

    # --- container ------------------------------------------------------------------------------

    def start(self) -> None:
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex((HOST, self.port)) == 0:
                raise SystemExit(f"port {self.port} is taken: nothing is done")
        if self.version == 1:
            env = {
                "INFLUXDB_HTTP_AUTH_ENABLED": "true",
                "INFLUXDB_ADMIN_USER": self.user,
                "INFLUXDB_ADMIN_PASSWORD": self.password,
                "INFLUXDB_HTTP_MAX_BODY_SIZE": str(MAX_BODY),
            }
        else:
            env = {
                "DOCKER_INFLUXDB_INIT_MODE": "setup",
                "DOCKER_INFLUXDB_INIT_USERNAME": self.user,
                "DOCKER_INFLUXDB_INIT_PASSWORD": self.password,
                "DOCKER_INFLUXDB_INIT_ORG": "probe",
                "DOCKER_INFLUXDB_INIT_BUCKET": "probe",
                "DOCKER_INFLUXDB_INIT_ADMIN_TOKEN": self.token,
            }
        command = ["docker", "run", "-d", "--name", self.name]
        command += ["-p", f"{HOST}:{self.port}:8086"]
        for key, value in env.items():
            command += ["-e", f"{key}={value}"]
        started = subprocess.run(
            [*command, IMAGES[self.version]], capture_output=True, text=True, check=False
        )
        if started.returncode:
            raise SystemExit(f"docker run failed: {started.stderr.strip()[-300:]}")

    def remove(self) -> None:
        subprocess.run(["docker", "rm", "-f", "-v", self.name], capture_output=True, check=False)

    def wait_own(self) -> str:
        """Wait until the server accepts our random credentials; returns its version."""
        deadline = time.monotonic() + 90
        good = 0
        while time.monotonic() < deadline:
            try:
                _status, headers, _body = self.request("GET", "/ping")
                if self.version == 1:
                    status, _h, body = self.request(
                        "POST", "/query", {"q": "SHOW USERS"}, {"Authorization": self.login()}
                    )
                    own = status == 200 and self.user.encode() in body
                else:
                    status, _h, body = self.request(
                        "GET", "/api/v2/orgs", {"org": "probe"}, {"Authorization": self.login()}
                    )
                    own = status == 200
                    if own:
                        self.org_id = json.loads(body)["orgs"][0]["id"]
                # the setup of the image restarts the server: it has to answer repeatedly
                good = good + 1 if own else 0
                if good >= 5:
                    return headers.get("X-Influxdb-Version", "")
            except (OSError, ValueError, KeyError, IndexError):
                good = 0
            time.sleep(1)
        raise SystemExit("the own container did not accept its credentials")

    # --- administration -------------------------------------------------------------------------

    def query_v1(self, text, db=""):
        status, _headers, body = self.request(
            "POST",
            "/query",
            {"q": text, "db": db, "epoch": "ms"},
            {"Authorization": self.login()},
        )
        document = json.loads(body)
        errors = [r["error"] for r in document.get("results", []) if "error" in r]
        if status != 200 or errors:
            raise SystemExit(f"query failed ({status}): {errors or body[:300]!r}")
        return document["results"]

    def api_v2(self, path, document):
        status, _headers, body = self.request(
            "POST",
            path,
            headers={"Authorization": self.login(), "Content-Type": "application/json"},
            body=json.dumps(document).encode(),
        )
        if status not in (200, 201):
            raise SystemExit(f"{path} failed ({status}): {body[:300]!r}")
        return json.loads(body)

    def create_store(self, name, keep_seconds=0, shard_seconds=0):
        """A database (v1) or bucket (v2); without `keep_seconds` it keeps everything."""
        if self.version == 1:
            text = f'CREATE DATABASE "{name}"'
            if keep_seconds:
                text += f" WITH DURATION {keep_seconds}s"
                if shard_seconds:
                    text += f" SHARD DURATION {shard_seconds}s"
                text += ' NAME "kept"'
            self.query_v1(text)
        elif name != "probe":
            rules = []
            if keep_seconds:
                rule = {"type": "expire", "everySeconds": keep_seconds}
                if shard_seconds:
                    rule["shardGroupDurationSeconds"] = shard_seconds
                rules.append(rule)
            self.api_v2(
                "/api/v2/buckets", {"orgID": self.org_id, "name": name, "retentionRules": rules}
            )

    def create_reader(self):
        if self.version == 1:
            self.query_v1(f"CREATE USER reader WITH PASSWORD '{self.reader}'")
            self.query_v1('GRANT READ ON "probe" TO reader')
        else:
            made = self.api_v2(
                "/api/v2/authorizations",
                {
                    "orgID": self.org_id,
                    "permissions": [
                        {"action": "read", "resource": {"type": "buckets", "orgID": self.org_id}}
                    ],
                },
            )
            self.reader = made["token"]

    def stored(self, store) -> int:
        """How many rows a store holds at all."""
        if self.version == 1:
            results = self.query_v1("SHOW MEASUREMENTS", db=store)
            return sum(len(s["values"]) for s in results[0].get("series", []))
        flux = f'from(bucket: "{store}") |> range(start: -90d, stop: 2d)'
        status, _headers, body = self.request(
            "POST",
            "/api/v2/query",
            {"org": "probe"},
            {
                "Authorization": self.login(),
                "Content-Type": "application/vnd.flux",
                "Accept": "application/csv",
            },
            flux.encode(),
        )
        if status != 200:
            raise SystemExit(f"query failed ({status}): {body[:300]!r}")
        return sum("_time" not in line for line in body.decode().splitlines() if line.strip(", "))

    def other_bucket_token(self) -> str:
        """A token of a second bucket that may write there, and only there."""
        self.create_store("other")
        _s, _h, body = self.request(
            "GET",
            "/api/v2/buckets",
            {"name": "other", "orgID": self.org_id},
            {"Authorization": self.login()},
        )
        bucket = json.loads(body)["buckets"][0]["id"]
        resource = {"type": "buckets", "id": bucket, "orgID": self.org_id}
        made = self.api_v2(
            "/api/v2/authorizations",
            {"orgID": self.org_id, "permissions": [{"action": "write", "resource": resource}]},
        )
        self.extra_secrets.append(made["token"])
        return made["token"]

    # --- writing and reading --------------------------------------------------------------------

    def write(self, store, lines, *, login=True, auth=None, extra=None, path=None):
        headers = {"Content-Type": "text/plain; charset=utf-8"}
        if login:
            headers["Authorization"] = auth or self.login()
        if self.version == 1:
            target, query = "/write", {"db": store, "precision": "ms"}
        else:
            target, query = "/api/v2/write", {"org": "probe", "bucket": store, "precision": "ms"}
        query.update(extra or {})
        body = "\n".join(lines).encode("utf-8")
        return self.request("POST", path or target, query, headers, body)

    def read(self, store, measurement):
        """Every point of a measurement as dicts with time (ms), tags, field and value."""
        found = []
        if self.version == 1:
            results = self.query_v1(f'SELECT * FROM "{measurement}"', db=store)
            for series in results[0].get("series", []):
                for values in series["values"]:
                    row = dict(zip(series["columns"], values, strict=True))
                    point = {"time": row.pop("time")}
                    for field in ("value", "text", "state"):
                        if row.get(field) is not None:
                            point["field"], point["value"] = field, row[field]
                    point["entity"], point["unit"] = row.get("entity"), row.get("unit")
                    found.append(point)
            return found
        flux = (
            f'from(bucket: "{store}") |> range(start: -90d, stop: 2d)'
            f' |> filter(fn: (r) => r._measurement == "{measurement}")'
        )
        status, _headers, body = self.request(
            "POST",
            "/api/v2/query",
            {"org": "probe"},
            {
                "Authorization": self.login(),
                "Content-Type": "application/vnd.flux",
                "Accept": "application/csv",
            },
            flux.encode(),
        )
        if status != 200:
            raise SystemExit(f"query failed ({status}): {body[:300]!r}")
        header = None
        csv.field_size_limit(10_000_000)
        for cells in csv.reader(io.StringIO(body.decode("utf-8"), newline="")):
            if not any(cells):
                header = None
                continue
            if "_time" in cells:
                header = cells
                continue
            row = dict(zip(header, cells, strict=True))
            moment = datetime.fromisoformat(row["_time"])
            found.append(
                {
                    "time": round(moment.timestamp() * 1000),
                    "entity": row.get("entity"),
                    "unit": row.get("unit"),
                    "field": row["_field"],
                    "value": row["_value"],
                }
            )
        return found

    def times(self, store, measurement):
        return {point["time"] for point in self.read(store, measurement)}


def line(measurement, at, value="1.5", entity="a"):
    return f"{measurement},entity={entity} value={value} {at}"


def record(server, name, store, sent, answer):
    """One case: the answer, and by reading back what of `sent` [(line, time)] arrived."""
    status, headers, body = answer
    measurement = f"m_{name}"
    present = set()
    try:
        present = server.times(store, measurement)
    except SystemExit:
        if not name.startswith("unknown"):
            raise
    arrived = [at for _line, at in sent if at in present]
    result = {
        "case": name,
        "status": status,
        "retry_after": headers.get("Retry-After"),
        "body": body.decode("utf-8", "replace")[:4000],
        "others_written": bool(arrived) if sent else None,
        "rejected": len(sent) - len(arrived),
    }
    print(
        f"{name}: {status}, sent {len(sent)}, arrived {len(arrived)}, "
        f"body {result['body'].strip()[:600]!r}"
    )
    return result


def case(server, name, store, parts, **write):
    """`parts` is [(value, time, entity)]; writes them as one request to the measurement of
    the case and records the outcome."""
    sent = [(line(f"m_{name}", at, value, entity), at) for value, at, entity in parts]
    answer = server.write(write.pop("to", store), [text for text, _at in sent], **write)
    return record(server, name, store, sent, answer)


def seed(server, store, name, at):
    """A first point that fixes the type of `value` (a float)."""
    status, _headers, body = server.write(store, [line(f"m_{name}", at, "0.5", "seed")])
    if status != 204:
        raise SystemExit(f"seed of {name} failed ({status}): {body[:300]!r}")


def run_cases(server):
    now = server.now
    server.create_store("probe")
    server.create_store("kept", keep_seconds=86_400)
    server.create_store("shards", keep_seconds=86_400, shard_seconds=3600)
    server.create_reader()
    good = [("1.5", now - 60_000, "a"), ("2.5", now - 50_000, "a")]
    bad_login = server.basic(server.user, "wrong") if server.version == 1 else "Token wrong-token"
    reader = (
        server.basic("reader", server.reader) if server.version == 1 else f"Token {server.reader}"
    )
    found = [
        case(server, "ok", "probe", good),
        case(server, "bad_password", "probe", good, auth=bad_login),
        case(server, "no_credentials", "probe", good, login=False),
        case(server, "no_write_permission", "probe", good, auth=reader),
        case(server, "unknown_database", "probe", good, to="gibtesnicht"),
    ]
    if server.version == 2:
        found.append(case(server, "unknown_org", "probe", good, extra={"org": "gibtesnicht"}))
    else:
        found.append(
            case(server, "unknown_retention_policy", "probe", good, extra={"rp": "gibtesnicht"})
        )

    def conflict(name, parts, store="probe"):
        seed(server, store, name, now - 120_000)
        return case(server, name, store, parts)

    found.append(
        conflict(
            "type_conflict_mixed",
            [("1.5", now - 60_000, "a"), ('"x"', now - 50_000, "a"), ("3.5", now - 40_000, "a")],
        )
    )
    found.append(
        conflict(
            "type_conflict_all",
            [('"x"', now - 60_000, "a"), ('"y"', now - 50_000, "a"), ('"z"', now - 40_000, "a")],
        )
    )
    old = now - 30 * DAY
    found.append(
        case(
            server,
            "retention_mixed",
            "kept",
            [("1.5", now - 60_000, "a"), ("2.5", old, "a"), ("3.5", now - 40_000, "a")],
        )
    )
    found.append(
        case(
            server,
            "retention_all",
            "kept",
            [("1.5", old, "a"), ("2.5", old + 1000, "a"), ("3.5", old + 2000, "a")],
        )
    )
    # two shard groups of one hour: points on both sides of a boundary two hours back
    edge = (now // HOUR - 2) * HOUR
    name = "type_conflict_two_shards"
    seed(server, "shards", name, edge - 600_000)
    seed(server, "shards", name, edge + 600_000)
    found.append(
        case(
            server,
            name,
            "shards",
            [
                ("1.5", edge - 60_000, "a"),
                ('"x"', edge - 50_000, "a"),
                ("2.5", edge - 40_000, "a"),
                ("3.5", edge + 40_000, "a"),
                ('"y"', edge + 50_000, "a"),
                ('"z"', edge + 55_000, "a"),
                ("4.5", edge + 60_000, "a"),
            ],
        )
    )
    # too old points of two different ages among good ones in two shard groups
    found.append(
        case(
            server,
            "retention_across_shards",
            "shards",
            [
                ("1.5", old, "a"),
                ("2.5", edge - 30_000, "a"),
                ("3.5", old - 30 * DAY, "a"),
                ("4.5", edge + 30_000, "a"),
                ("5.5", old + 3 * HOUR, "a"),
            ],
        )
    )
    found.append(
        conflict(
            "type_conflict_and_retention",
            [
                ("1.5", now - 60_000, "a"),
                ('"x"', now - 50_000, "a"),
                ("2.5", old, "a"),
                ("2.6", old + 1000, "a"),
                ("3.5", now - 40_000, "a"),
            ],
            store="kept",
        )
    )
    found.append(
        conflict(
            "type_conflict_other_entity",
            [
                ("1.5", now - 60_000, "b"),
                ('"x"', now - 50_000, "a"),
                ('"y"', now - 45_000, "a"),
                ("3.5", now - 40_000, "c"),
            ],
        )
    )
    found.append(
        case(
            server,
            "unparsable_mixed",
            "probe",
            [("1.5", now - 60_000, "a"), ("oops", now - 50_000, "a"), ("3.5", now - 40_000, "a")],
        )
    )
    large = [(f"{n}.5", now - 3_000_000 + n, "a") for n in range(8000)]
    too_large = case(server, "too_large", "probe", large)
    if too_large["status"] == 204:
        print("too_large: this server took the large body; the case is left out")
    else:
        found.append(too_large)
    return found


def marker_of(headers) -> list[str]:
    """The names of the headers by which an answer shows that an InfluxDB gave it."""
    names = {name.lower() for name in headers}
    return sorted(n for n in names if n.startswith(("x-influxdb-", "x-platform-error-code")))


def run_empty_cases(server):
    """What both versions answer to a write without a single line: the connection test of the
    export sends exactly this. After each one the store is read: nothing may be in it."""
    server.create_store("empty")
    bad_login = server.basic(server.user, "wrong") if server.version == 1 else "Token wrong-token"
    reader = (
        server.basic("reader", server.reader) if server.version == 1 else f"Token {server.reader}"
    )
    wanted = [
        ("empty_ok", {}),
        ("empty_wrong_login", {"auth": bad_login}),
        ("empty_no_login", {"login": False}),
        ("empty_no_write_right", {"auth": reader}),
        ("empty_foreign_path", {"path": "/falsch"}),
    ]
    if server.version == 1:
        wanted += [
            ("empty_unknown_database", {"to": "gibtesnicht"}),
            ("empty_unknown_retention_policy", {"extra": {"rp": "gibtesnicht"}}),
        ]
    else:
        wanted += [
            ("empty_unknown_bucket", {"to": "gibtesnicht"}),
            ("empty_unknown_org", {"extra": {"org": "gibtesnicht"}}),
            ("empty_other_bucket_token", {"auth": f"Token {server.other_bucket_token()}"}),
        ]
    found = []
    for name, write in wanted:
        store = write.pop("to", "empty")
        found.append(empty_case(server, name, server.write(store, [], **write)))
    # the request of the other version, as the export would send it with the wrong setting
    if server.version == 1:
        answer = server.request(
            "POST",
            "/api/v2/write",
            {"org": "probe", "bucket": "empty", "precision": "ms"},
            {"Authorization": "Token some-token"},
            b"",
        )
    else:
        answer = server.request(
            "POST",
            "/write",
            {"db": "empty", "precision": "ms"},
            {"Authorization": server.basic(server.user, server.password)},
            b"",
        )
    found.append(empty_case(server, "empty_other_version", answer))
    return found


def empty_case(server, name, answer):
    status, headers, body = answer
    result = {
        "case": name,
        "status": status,
        "retry_after": headers.get("Retry-After"),
        "body": body.decode("utf-8", "replace")[:4000],
        "others_written": None,
        "rejected": 0,
        "marker": marker_of(headers),
        "stored": server.stored("empty"),
    }
    print(
        f"{name}: {status}, stored {result['stored']}, marker {result['marker']}, "
        f"body {result['body'].strip()[:300]!r}"
    )
    return result


def extras(server):
    """Printed only: behaviour the format of the export relies on."""
    now = server.now - 600_000
    print("--- duplicate point")
    twice = [line("dup", now, "1.5")]
    first = server.write("probe", twice)[0]
    second = server.write("probe", twice)[0]
    print(f"statuses {first} {second}, points {len(server.read('probe', 'dup'))}")

    print("--- round trips")
    tags = {
        "space": "a b",
        "comma": "a,b",
        "equals": "a=b",
        "quote": 'a"b',
        "backslash_middle": "a\\b",
        "backslash_end": "ab\\",
        "degree": "°C",
        "per_hour": "m³/h",
        "percent": "%",
    }
    for number, (name, unit) in enumerate(tags.items()):
        text = f"rt_{name},entity=a,unit={escape_tag(unit)} value=1.5 {now + number}"
        status, _headers, body = server.write("probe", [text])
        back = [p["unit"] for p in server.read("probe", f"rt_{name}")] if status == 204 else []
        print(f"tag {name}: {status} same={back == [unit]} back={back!r} {body[:200]!r}")
    texts = {
        "quotes": 'a "q" b',
        "backslash": "a\\b",
        "backslash_end": "ab\\",
        "newline": "one\ntwo",
        "carriage_return": "cr\rx",
        "empty": "",
        "long_65536": "x" * 65_536,
        "long_70000": "x" * 70_000,
        "unicode": "°C m³",
    }
    for number, (name, value) in enumerate(texts.items()):
        text = f'rx_{name},entity=a text="{escape_text(value)}" {now + number}'
        status, _headers, body = server.write("probe", [text])
        back = [p["value"] for p in server.read("probe", f"rx_{name}")] if status == 204 else []
        shown = [v if len(v) < 40 else f"{len(v)} characters" for v in back]
        print(f"text {name}: {status} same={back == [value]} back={shown!r} {body[:200]!r}")
    for name, number in {"huge": "1" + "0" * 300, "tiny": "0." + "0" * 399 + "1"}.items():
        status, _headers, body = server.write("probe", [line(f"num_{name}", now, number)])
        back = [p["value"] for p in server.read("probe", f"num_{name}")] if status == 204 else []
        print(f"number {name}: {status} back={back!r} {body[:200]!r}")

    print("--- other")
    status = server.write("probe", [line("path", now)], path="/falsch")[0]
    print(f"POST /falsch: {status}")
    if server.version == 2:
        status = server.write("probe", [line("bearer", now)], auth=f"Bearer {server.token}")[0]
        print(f"Authorization Bearer: {status} (Token is what the cases used)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", type=int, choices=(1, 2), required=True)
    parser.add_argument("--out", required=True)
    arguments = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    server = Server(arguments.version)
    server.start()
    try:
        reported = server.wait_own()
        print(f"server version {reported}")
        found = run_cases(server) + run_empty_cases(server)
        extras(server)
    finally:
        server.remove()
    document = json.dumps(
        {"server": reported, "cases": found}, ensure_ascii=False, indent=1, sort_keys=False
    )
    for secret in (server.password, server.token, server.reader, *server.extra_secrets):
        if secret in document:
            raise SystemExit("a credential is in the recording: not written")
    with open(arguments.out, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(document + "\n")


if __name__ == "__main__":
    main()
