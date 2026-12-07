#!/bin/bash
# Browser probe for the control part of the web interface (Bedienen 1c). Starts two HTTP
# simulators (a Shelly plug and a Shelly 2.5 as roller shutter), a platform with an operator
# ("probe") and a viewer ("zuschauer"), and the two devices created through the API (so they are
# not "from_yaml" and can be released). The configuration has no `control` section, so the master
# switch is changeable. The simulators are static: buttons end "vom Gerät angenommen", "Ein" ends
# after 10 s with "keine Bestätigung". Runs until Ctrl+C. Needs the built interface
# (npm --prefix ui run build).
set -u
R=${R:-$(cd "$(dirname "$0")/.." && pwd)}; PY=${PY:-$R/.venv/bin/python}
RP=$(cygpath -m "$R" 2>/dev/null || echo "$R")
[ -x "$PY" ] || PY=$R/.venv/Scripts/python
# The API takes only addresses of the home network, not 127.0.0.1: the simulators listen on the
# LAN address of this computer (LANIP overrides the guess).
LANIP=${LANIP:-$("$PY" -c "import socket;s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.connect(('10.255.255.255',1));print(s.getsockname()[0])" 2>/dev/null)}
case "$LANIP" in 10.*|192.168.*|172.1[6-9].*|172.2?.*|172.3[01].*) ;; *) echo "No LAN address found (LANIP=$LANIP). Set LANIP=<address of this computer>." >&2; exit 1;; esac
PORT=${PORT:-8496}; SIM1=${SIM1:-5096}; SIM2=${SIM2:-5097}
OUT=${OUT:-${TMPDIR:-/tmp}/probe1c}; W=${W:-$OUT/work}
if [ ! -f "$R/src/confluxius/web/ui_dist/index.html" ]; then
  echo "The interface is not built. Run: npm --prefix ui run build" >&2; exit 1
fi
rm -rf "$OUT"; mkdir -p "$OUT" "$W/config" "$W/data"
HERE=$R/tools/probe1c
json() { "$PY" -c "import json,sys;d=json.load(sys.stdin);print($1)"; }

cat >"$W/config/confluxius.yaml" <<YAML
language: de
web: {host: 127.0.0.1, port: $PORT}
YAML

"$PY" -m confluxius.simulator http --host "$LANIP" --port "$SIM1" --routes "$HERE/routes_plug.yaml" >"$OUT/sim1.log" 2>&1 &
P1=$!
# Both fixtures carry the same MAC, and a device belongs to one instance only: the roller gets
# its own copy with another MAC.
mkdir -p "$OUT/roller"
for f in shelly settings status; do
  sed 's/AABBCCDDEEFF/AABBCCDDEE02/g' "$R/tests/fixtures/shelly/gen1_25roller_$f.json" >"$OUT/roller/$f.json"
done
cp "$HERE/ok.json" "$OUT/roller/ok.json"
printf '%s
' '/shelly: shelly.json' '/settings: settings.json' '/status: status.json' '/roller/0: ok.json' >"$OUT/roller/routes.yaml"
"$PY" -m confluxius.simulator http --host "$LANIP" --port "$SIM2" --routes "$OUT/roller/routes.yaml" >"$OUT/sim2.log" 2>&1 &
P2=$!
PID=
trap 'kill $PID $P1 $P2 2>/dev/null; wait 2>/dev/null' EXIT INT TERM
env -u INVOCATION_ID CONFLUXIUS_CONFIG_DIR="$W/config" CONFLUXIUS_DATA_DIR="$W/data" "$PY" -m confluxius >"$OUT/platform.log" 2>&1 &
PID=$!
B=http://127.0.0.1:$PORT
for i in $(seq 1 60); do curl -fs "$B/api/v1/ui/start" >/dev/null 2>&1 && break; sleep 1; done

PASS=probe-passwort-1c
CODE=$(tr -d '[:space:]' <"$W/data/setup-code.txt" 2>/dev/null)
curl -s -o /dev/null -X POST $B/api/v1/auth/setup -H 'Content-Type: application/json' \
  -d "{\"code\":\"$CODE\",\"name\":\"probe\",\"password\":\"$PASS\"}"
TOKEN=$(curl -s -X POST $B/api/v1/auth/login -H 'Content-Type: application/json' \
  -d "{\"name\":\"probe\",\"password\":\"$PASS\"}" | json 'd["token"]')
AUTH="Authorization: Bearer $TOKEN"; JSON='Content-Type: application/json'
curl -s -o /dev/null -X POST $B/api/v1/auth/users -H "$AUTH" -H "$JSON" \
  -d "{\"name\":\"zuschauer\",\"password\":\"$PASS\",\"role\":\"viewer\"}"

add() { # id port
  REV=$(curl -s -H "$AUTH" $B/api/v1/config/master | json 'json.dumps(d["revision"])')
  curl -s -o /dev/null -w "add $1: %{http_code}\n" -X POST $B/api/v1/integrations -H "$AUTH" -H "$JSON" -d \
    "{\"base_revision\":$REV,\"integration\":{\"id\":\"$1\",\"plugin\":\"shelly\",\"settings\":{\"interval_seconds\":2},\"connection\":{\"resource\":\"$1\"}},\"resource\":{\"id\":\"$1\",\"kind\":\"http\",\"host\":\"$LANIP\",\"port\":$2,\"adapter\":\"http\",\"username\":\"admin\",\"password\":\"$PASS\"}}"
}
add hof_plug "$SIM1"
add rollladen "$SIM2"
sleep 5
echo "outputs:"; curl -s -H "$AUTH" $B/api/v1/outputs | json '[(i["instance"], i["key"], i["kind"]) for i in d["items"]]'
echo
echo "URL:       $B/"
echo "Operator:  probe / $PASS"
echo "Viewer:    zuschauer / $PASS"
echo "Ctrl+C beendet alles."
wait $PID
