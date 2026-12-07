#!/bin/bash
# Browser probe for the automations (Automationen 2a). Starts one HTTP simulator (a Shelly plug,
# the files of tools/probe1c), a platform with an operator ("probe") and a viewer ("zuschauer"),
# the plug created through the API and released, the master switch of control on, and a rule that
# switches the plug off one minute from now (a time trigger) plus a second rule that is
# incomplete (it points at a device that does not exist). Runs until Ctrl+C. Needs the built
# interface (npm --prefix ui run build). It never touches a real device.
set -u
R=${R:-$(cd "$(dirname "$0")/.." && pwd)}; PY=${PY:-$R/.venv/bin/python}
[ -x "$PY" ] || PY=$R/.venv/Scripts/python
LANIP=${LANIP:-$("$PY" -c "import socket;s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.connect(('10.255.255.255',1));print(s.getsockname()[0])" 2>/dev/null)}
case "$LANIP" in 10.*|192.168.*|172.1[6-9].*|172.2?.*|172.3[01].*) ;; *) echo "No LAN address found (LANIP=$LANIP). Set LANIP=<address of this computer>." >&2; exit 1;; esac
PORT=${PORT:-8497}; SIM1=${SIM1:-5098}
OUT=${OUT:-${TMPDIR:-/tmp}/probe2a}; W=${W:-$OUT/work}
if [ ! -f "$R/src/confluxius/web/ui_dist/index.html" ]; then
  echo "The interface is not built. Run: npm --prefix ui run build" >&2; exit 1
fi
rm -rf "$OUT"; mkdir -p "$OUT" "$W/config" "$W/data"
HERE=$R/tools/probe1c
json() { "$PY" -c "import json,sys;d=json.load(sys.stdin);print($1)"; }

cat >"$W/config/confluxius.yaml" <<YAML
language: de
web: {host: 127.0.0.1, port: $PORT}
location: {latitude: 52.52, longitude: 13.405, timezone: Europe/Berlin}
YAML

"$PY" -m confluxius.simulator http --host "$LANIP" --port "$SIM1" --routes "$HERE/routes_plug.yaml" >"$OUT/sim1.log" 2>&1 &
P1=$!
PID=
trap 'kill $PID $P1 2>/dev/null; wait 2>/dev/null' EXIT INT TERM
env -u INVOCATION_ID CONFLUXIUS_CONFIG_DIR="$W/config" CONFLUXIUS_DATA_DIR="$W/data" "$PY" -m confluxius >"$OUT/platform.log" 2>&1 &
PID=$!
B=http://127.0.0.1:$PORT
for i in $(seq 1 60); do curl -fs "$B/api/v1/ui/start" >/dev/null 2>&1 && break; sleep 1; done

PASS=probe-passwort-2a
CODE=$(tr -d '[:space:]' <"$W/data/setup-code.txt" 2>/dev/null)
curl -s -o /dev/null -X POST $B/api/v1/auth/setup -H 'Content-Type: application/json' \
  -d "{\"code\":\"$CODE\",\"name\":\"probe\",\"password\":\"$PASS\"}"
TOKEN=$(curl -s -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' \
  -d "{\"name\":\"probe\",\"password\":\"$PASS\"}" | json 'd["token"]')
AUTH="Authorization: Bearer $TOKEN"; JSON='Content-Type: application/json'
curl -s -o /dev/null -X POST $B/api/v1/auth/users -H "$AUTH" -H "$JSON" \
  -d "{\"name\":\"zuschauer\",\"password\":\"$PASS\",\"role\":\"viewer\"}"

REV=$(curl -s -H "$AUTH" $B/api/v1/config/master | json 'json.dumps(d["revision"])')
curl -s -o /dev/null -w "add hof_plug: %{http_code}\n" -X POST $B/api/v1/integrations -H "$AUTH" -H "$JSON" -d \
  "{\"base_revision\":$REV,\"integration\":{\"id\":\"hof_plug\",\"plugin\":\"shelly\",\"settings\":{\"interval_seconds\":2},\"connection\":{\"resource\":\"hof_plug\"}},\"resource\":{\"id\":\"hof_plug\",\"kind\":\"http\",\"host\":\"$LANIP\",\"port\":$SIM1,\"adapter\":\"http\",\"username\":\"admin\",\"password\":\"$PASS\"}}"
sleep 5
ITEM=$(curl -s -H "$AUTH" $B/api/v1/outputs | json 'json.dumps(d["items"][0])')
DEV=$(echo "$ITEM" | json 'd["device_uid"]'); OUTKEY=$(echo "$ITEM" | json 'd["key"]')
echo "device $DEV output $OUTKEY"

# release the output and switch control on (one version)
REV=$(curl -s -H "$AUTH" $B/api/v1/config/master | json 'json.dumps(d["revision"])')
curl -s -o /dev/null -w "release: %{http_code}\n" -X PATCH $B/api/v1/integrations/hof_plug -H "$AUTH" -H "$JSON" \
  -d "{\"base_revision\":$REV,\"changes\":{\"outputs\":{\"$(echo "$ITEM" | json 'd["device_key"]')\":{\"$OUTKEY\":{\"allowed\":true,\"attached\":\"other\",\"confirm\":false,\"name\":\"\"}}}}}"
REV=$(curl -s -H "$AUTH" $B/api/v1/control | json 'json.dumps(d["revision"])')
curl -s -o /dev/null -w "control on: %{http_code}\n" -X PUT $B/api/v1/control -H "$AUTH" -H "$JSON" \
  -d "{\"base_revision\":$REV,\"active\":true}"

AT=$("$PY" -c "import datetime as d,zoneinfo as z;print((d.datetime.now(z.ZoneInfo('Europe/Berlin'))+d.timedelta(minutes=1)).strftime('%H:%M'))")
put() { # id body
  REV=$(curl -s -H "$AUTH" $B/api/v1/automations | json 'json.dumps(d["revision"])')
  curl -s -o /dev/null -w "put $1: %{http_code}\n" -X PUT $B/api/v1/automations/$1 -H "$AUTH" -H "$JSON" \
    -d "{\"base_revision\":$REV,\"rule\":$2}"
}
put aus_in_einer_minute "{\"id\":\"aus_in_einer_minute\",\"name\":\"Plug in einer Minute aus\",\"trigger\":[{\"time\":{\"at\":\"$AT\"}}],\"action\":[{\"output\":{\"device\":\"$DEV\",\"output\":\"$OUTKEY\",\"do\":\"off\"}}]}"
put unvollstaendig "{\"id\":\"unvollstaendig\",\"name\":\"Zeigt auf ein Geraet, das es nicht gibt\",\"trigger\":[{\"sun\":{\"event\":\"sunset\",\"offset_minutes\":15}}],\"action\":[{\"output\":{\"device\":\"shelly:000000000000\",\"output\":\"relay_0\",\"do\":\"on\"}}]}"
echo
echo "URL:       $B/automationen"
echo "Operator:  probe / $PASS"
echo "Viewer:    zuschauer / $PASS"
echo "Die erste Regel schaltet um $AT (Berlin) den simulierten Plug aus: Befehlsprotokoll prüfen."
echo "Ctrl+C beendet alles."
wait $PID
