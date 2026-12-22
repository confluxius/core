#!/bin/bash
# Installs or updates confluxius as a systemd service. Run as root: sudo ./install.sh
# Run it again with a newer archive to update; configuration and data stay untouched.
#   --check   only check the requirements and exit
# On a fresh installation at a terminal it asks for the first user (CONFLUXIUS_ASK=1/0 forces it).
# For tests the places can be moved: CONFLUXIUS_PREFIX, CONFLUXIUS_ETC, CONFLUXIUS_VAR,
# CONFLUXIUS_BACKUP, CONFLUXIUS_UPDATE_BACKUP, CONFLUXIUS_UNIT_DIR; CONFLUXIUS_SKIP_SERVICE=1 leaves out root, account and systemctl.
# An update first saves program, configuration and data to $UPDATE_BACKUP/pre-update-<version>-<time>/
# (a root-only folder, default /var/backups/confluxius-update, never handed to the service account;
# the newest CONFLUXIUS_KEEP, default 2, stay) and goes back to them when the service does not come up.
# The command confluxius-update goes to CONFLUXIUS_BIN_DIR (default /usr/local/bin) after the update.
# Test hooks: CONFLUXIUS_STAMP (the time part of that name), CONFLUXIUS_FREE_KB_OVERRIDE (free space).
set -eu

PREFIX=${CONFLUXIUS_PREFIX:-/opt/confluxius}
ETC=${CONFLUXIUS_ETC:-/etc/confluxius}
VAR=${CONFLUXIUS_VAR:-/var/lib/confluxius}
BACKUP=${CONFLUXIUS_BACKUP:-/var/backups/confluxius}
UPDATE_BACKUP=${CONFLUXIUS_UPDATE_BACKUP:-/var/backups/confluxius-update}
UNIT_DIR=${CONFLUXIUS_UNIT_DIR:-/etc/systemd/system}
BIN_DIR=${CONFLUXIUS_BIN_DIR:-/usr/local/bin}
SKIP=${CONFLUXIUS_SKIP_SERVICE:-0}
HERE=$(cd "$(dirname "$0")" && pwd)

die() {
  echo "Fehler: $*" >&2
  exit 1
}

# the only argument there is is --check; a typo must not start an installation
if [ "$#" -gt 1 ] || { [ "$#" = 1 ] && [ "$1" != "--check" ]; }; then
  die "Unbekanntes Argument: $*. Erlaubt ist nur --check (prüft die Voraussetzungen und beendet sich)."
fi

# the commands printed at the end: a bare Debian container has no sudo (and the script runs as root)
if command -v sudo > /dev/null 2>&1; then
  AS_SERVICE="sudo -u confluxius"
  AS_ROOT="sudo "
else
  AS_SERVICE="runuser -u confluxius -- env"
  AS_ROOT=""
fi

check() {
  if [ "$SKIP" != 1 ] && [ "$(id -u)" != 0 ]; then
    die "Bitte mit Administratorrechten starten: als root (./install.sh) oder mit sudo ./install.sh"
  fi
  command -v python3 > /dev/null 2>&1 || die "Python 3 wurde nicht gefunden. Benötigt wird Python 3.11 oder neuer."
  [ "$(python3 -c 'import sys; print(sys.version_info >= (3, 11))')" = True ] ||
    die "Dieses System hat Python $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])'), das ist zu alt. Benötigt wird Python 3.11 oder neuer; ein neueres Betriebssystem (zum Beispiel Raspberry Pi OS auf Basis von Debian 12 oder 13) bringt es mit."
  python3 -c 'import ensurepip, venv' > /dev/null 2>&1 ||
    die "Das Python-Paket für virtuelle Umgebungen fehlt. Installieren Sie es mit: ${AS_ROOT}apt install python3-venv"
  WHEEL=$(ls "$HERE"/confluxius-*.whl 2> /dev/null | head -n 1 || true)
  [ -n "$WHEEL" ] || die "Die Programmdatei confluxius-*.whl liegt nicht neben diesem Skript."
  [ -f "$HERE/requirements.txt" ] || die "Die Datei requirements.txt liegt nicht neben diesem Skript."
}

check
if [ "${1:-}" = "--check" ]; then
  echo "Die Voraussetzungen sind erfüllt."
  exit 0
fi

SYSTEMCTL=${CONFLUXIUS_SYSTEMCTL:-systemctl}
HAVE_SERVICE=1
if [ "$SKIP" = 1 ] && [ -z "${CONFLUXIUS_SYSTEMCTL:-}" ]; then HAVE_SERVICE=0; fi
# the web probe is for a real service; CONFLUXIUS_CHECK_WEB=1 switches it on for tests
CHECK_WEB=0
if [ "$SKIP" != 1 ] || [ "${CONFLUXIUS_CHECK_WEB:-0}" = 1 ]; then CHECK_WEB=1; fi

# the version of the installed program, empty when there is none (a first installation)
installed_version() {
  local dist
  dist=$(ls -d "$PREFIX"/venv/lib/python*/site-packages/confluxius-*.dist-info 2> /dev/null | head -n 1 || true)
  [ -n "$dist" ] || return 0
  dist=$(basename "$dist" .dist-info)
  echo "${dist#confluxius-}"
}

# whether the web part answers; any answer counts, also a refusal (the platform only serves the
# setup, 403). Plain HTTP while only this computer is served, HTTPS (a certificate of its own, so
# not checked, and only ever asked on this computer) once the service listens on the network.
web_answers() {
  "$PREFIX/venv/bin/python" -c 'import ssl, urllib.error, urllib.request as r
def ask(url, **kw):
    try:
        r.urlopen(url, timeout=3, **kw)
    except urllib.error.HTTPError:
        pass
try:
    ask("http://127.0.0.1:8470/api/v1/health")
except Exception:
    ask("https://127.0.0.1:8470/api/v1/health", context=ssl._create_unverified_context())' > /dev/null 2>&1
}

# the three places an update may change; each is saved as one tar relative to its parent folder
save_one() { # name path
  [ -e "$2" ] || return 0
  tar --force-local -C "$(dirname "$2")" -cf "$BACKUP_DIR/$1.tar" "$(basename "$2")"
}
# puts one place back; an unreadable archive leaves the place as it is (nothing is deleted first)
restore_one() { # name path
  [ -e "$BACKUP_DIR/$1.tar" ] || return 0
  if ! tar --force-local -tf "$BACKUP_DIR/$1.tar" > /dev/null 2>&1; then
    echo "FEHLER: Die Sicherung $BACKUP_DIR/$1.tar ist nicht lesbar; $2 bleibt unverändert." >&2
    RESTORE_FAILED=1
    return 0
  fi
  rm -rf "$2"
  if ! tar --force-local -C "$(dirname "$2")" -xf "$BACKUP_DIR/$1.tar"; then
    echo "FEHLER: $2 konnte nicht aus der Sicherung $BACKUP_DIR/$1.tar wiederhergestellt werden." >&2
    RESTORE_FAILED=1
  fi
}

# the update failed after the service was stopped: back to the saved state (program,
# configuration and data) and start the old version again; every step runs even if another fails
undo_update() {
  set +e
  if [ "$BACKUP_READY" != 1 ]; then
    echo "Die Sicherung konnte nicht vollständig angelegt werden; es wurde nichts verändert." >&2
    rm -rf "$BACKUP_DIR"
    [ "$HAVE_SERVICE" = 0 ] || "$SYSTEMCTL" start confluxius
    return 0
  fi
  echo "Das Update ist fehlgeschlagen; die bisherige Version $OLD_VERSION wird wiederhergestellt ..." >&2
  [ "$HAVE_SERVICE" = 0 ] || "$SYSTEMCTL" stop confluxius
  restore_one program "$PREFIX"
  restore_one etc "$ETC"
  restore_one var "$VAR"
  if [ "$HAVE_SERVICE" = 1 ]; then
    "$SYSTEMCTL" daemon-reload
    "$SYSTEMCTL" start confluxius
  fi
  if [ "$RESTORE_FAILED" = 1 ]; then
    echo "FEHLER: Das Update konnte nicht vollständig zurückgenommen werden. Die Sicherung liegt in $BACKUP_DIR; spielen Sie sie von Hand zurück." >&2
  else
    echo "Das Update wurde zurückgenommen: Version $OLD_VERSION, Konfiguration und Daten sind wieder wie vorher." >&2
    echo "Die Sicherung bleibt erhalten: $BACKUP_DIR" >&2
  fi
}

on_exit() {
  local code=$?
  trap - EXIT
  if [ "$code" != 0 ] && [ -n "$BACKUP_DIR" ] && [ "$UPDATE_DONE" != 1 ]; then
    undo_update
    exit 1
  fi
  exit "$code"
}

# a failed start of the new version: the exit goes through on_exit
roll_back() {
  exit 1
}

OLD_VERSION=$(installed_version)
BACKUP_DIR=""
BACKUP_READY=0
UPDATE_DONE=0
RESTORE_FAILED=0
WEB_BEFORE=""
if [ -n "$OLD_VERSION" ]; then
  # root-only and outside what the service owns: root restores program.tar from here, so the
  # service account must never be able to swap it
  mkdir -p "$UPDATE_BACKUP"
  chmod 700 "$UPDATE_BACKUP"
  if [ "$SKIP" != 1 ]; then chown -h root:root "$UPDATE_BACKUP"; fi
  USED_KB=$(du -sk "$PREFIX" "$ETC" "$VAR" 2> /dev/null | awk '{s += $1} END {print s + 0}')
  # a fifth on top, and some room for the tar headers
  NEED_KB=$((USED_KB * 12 / 10 + 16))
  FREE_KB=${CONFLUXIUS_FREE_KB_OVERRIDE:-$(df -Pk "$UPDATE_BACKUP" | awk 'NR == 2 {print $4}')}
  if [ "$FREE_KB" -lt "$NEED_KB" ]; then
    die "Zu wenig Platz für die Sicherung vor dem Update: es fehlen etwa $(((NEED_KB - FREE_KB + 1023) / 1024)) MB auf dem Speicher von $UPDATE_BACKUP. Es wurde nichts verändert."
  fi
  if [ "$CHECK_WEB" = 1 ] && web_answers; then WEB_BEFORE=ok; fi
  BACKUP_DIR="$UPDATE_BACKUP/pre-update-$OLD_VERSION-${CONFLUXIUS_STAMP:-$(date +%Y%m%dT%H%M%S)}"
  # no -p: an existing entry (or a symlink) with this name ends the run before anything is changed
  if ! mkdir "$BACKUP_DIR"; then
    BACKUP_DIR=""
    die "Der Sicherungsordner $UPDATE_BACKUP/pre-update-$OLD_VERSION-... existiert bereits oder kann nicht angelegt werden. Es wurde nichts verändert."
  fi
  chmod 700 "$BACKUP_DIR"
  echo "Sichere die bisherige Version $OLD_VERSION nach $BACKUP_DIR ..."
  # from here on, any failure ends in on_exit: it puts the old state back (or, when the backup
  # itself is not complete, only starts the service again)
  trap on_exit EXIT
  trap 'exit 1' INT TERM HUP
  [ "$HAVE_SERVICE" = 0 ] || "$SYSTEMCTL" stop confluxius || true
  save_one program "$PREFIX"
  save_one etc "$ETC"
  save_one var "$VAR"
  BACKUP_READY=1
fi

# The command `confluxius-update` with the program path filled in. It runs after a successful
# update only and never fails: a missing wrapper must not undo a good update.
install_wrapper() {
  local source="$HERE/confluxius-update" target="$BIN_DIR/confluxius-update" escaped
  [ -f "$source" ] || return 0
  escaped=$(printf '%s' "$PREFIX" | sed 's/[\\&|]/\\&/g') || return 0
  if mkdir -p "$BIN_DIR" &&
    sed "s|@PREFIX@|$escaped|g" "$source" > "$target.new" &&
    chmod 755 "$target.new" &&
    mv -f "$target.new" "$target"; then
    return 0
  fi
  rm -f "$target.new"
  echo "Warnung: Der Befehl confluxius-update konnte nicht nach $BIN_DIR kopiert werden." >&2
  return 0
}

# pip is only heard when it fails
run_pip() {
  PIP_LOG=$(mktemp)
  if ! "$PREFIX/venv/bin/pip" "$@" > "$PIP_LOG" 2>&1; then
    cat "$PIP_LOG"
    rm -f "$PIP_LOG"
    die "Die Installation der Python-Pakete ist fehlgeschlagen. Die Meldungen stehen oben."
  fi
  rm -f "$PIP_LOG"
}

echo "Installiere confluxius nach $PREFIX ..."
echo "Python-Pakete werden geladen und installiert; das kann einige Minuten dauern."
[ -x "$PREFIX/venv/bin/pip" ] || python3 -m venv "$PREFIX/venv"
EXTRA=""
case "$(uname -m)" in
  armv6l | armv7l) EXTRA="--extra-index-url https://www.piwheels.org/simple" ;;
esac
# the libraries, only as the files whose SHA-256 the release names: with a second index pip would
# otherwise take whatever either of them serves
# shellcheck disable=SC2086
run_pip install $EXTRA --require-hashes -r "$HERE/requirements.txt"
# the program itself; a rebuilt wheel of the same version must replace the installed one
run_pip install --force-reinstall --no-deps "$WHEEL"

if [ "$SKIP" != 1 ] && ! id confluxius > /dev/null 2>&1; then
  useradd --system --user-group --no-create-home --shell /usr/sbin/nologin confluxius
fi
mkdir -p "$ETC" "$VAR" "$BACKUP"
if [ ! -e "$ETC/confluxius.yaml" ]; then
  cat > "$ETC/confluxius.yaml" << 'EOF'
# Startdatei von confluxius. Weitere Einstellungen siehe docs/admin/betrieb-aus-quellen.md.
# Die Oberfläche ist im Heimnetz erreichbar, sobald ein Benutzer eingerichtet ist
# (confluxius auth setup --name admin); vorher lauscht sie nur auf diesem Rechner.
web:
  host: 0.0.0.0
EOF
fi
# the folders hold the configuration with its secrets, the database and the backups: for the
# service only (the unit asks systemd for the same modes of the first two)
chmod 750 "$ETC" "$VAR" "$BACKUP"
if [ "$SKIP" != 1 ]; then
  # only what is not the service's yet, so that a repeated run does not touch every data file
  find "$ETC" "$VAR" "$BACKUP" \( ! -user confluxius -o ! -group confluxius \) -exec chown -h confluxius:confluxius {} +
fi

# `confluxius auth setup` as the service account, the password on its input (never an argument)
auth_setup() {
  if [ "$SKIP" = 1 ]; then
    env CONFLUXIUS_CONFIG_DIR="$ETC" CONFLUXIUS_DATA_DIR="$VAR"       "$PREFIX/venv/bin/confluxius" auth setup --name "$1" --password-stdin
  else
    runuser -u confluxius -- env CONFLUXIUS_CONFIG_DIR="$ETC" CONFLUXIUS_DATA_DIR="$VAR"       "$PREFIX/venv/bin/confluxius" auth setup --name "$1" --password-stdin
  fi
}

# Asks until a user exists, the question is skipped or the input ends. Sets CREATED to the name.
ask_first_user() {
  echo
  echo "Ersten Benutzer anlegen (Enter übernimmt admin, - überspringt: Einrichtung später im Browser)"
  while true; do
    printf 'Benutzername [admin]: '
    IFS= read -r NAME || return 0
    NAME=${NAME:-admin}
    [ "$NAME" != "-" ] || return 0
    printf 'Passwort (mindestens 12 Zeichen): '
    IFS= read -rs PASSWORD || return 0
    echo
    printf 'Passwort wiederholen: '
    IFS= read -rs REPEATED || return 0
    echo
    if [ "$PASSWORD" != "$REPEATED" ]; then
      echo "Die beiden Passwörter stimmen nicht überein. Bitte noch einmal." >&2
      continue
    fi
    if ANSWER=$(printf '%s
' "$PASSWORD" | auth_setup "$NAME" 2>&1); then
      CREATED=$NAME
      echo "Benutzer „$NAME“ angelegt."
      return 0
    fi
    case "$ANSWER" in
      *password_too_short*) echo "Das Passwort ist zu kurz: mindestens 12 Zeichen." >&2 ;;
      *user_exists*) echo "Diesen Benutzernamen gibt es schon." >&2 ;;
      *)
        echo "$ANSWER" >&2
        echo "Der Benutzer konnte nicht angelegt werden; die Installation läuft ohne ihn weiter." >&2
        return 0
        ;;
    esac
  done
}

CREATED=""
ASK=${CONFLUXIUS_ASK:-}
if [ -z "$ASK" ]; then
  if [ -t 0 ]; then ASK=1; else ASK=0; fi
fi
# whether somebody can log in already: auth.db with a user in it (the service also creates the file
# on a start without any user, so the file alone does not say). When in doubt: yes, do not ask.
has_user() {
  [ -e "$VAR/auth.db" ] || return 1
  [ -x "$PREFIX/venv/bin/python" ] || return 0
  "$PREFIX/venv/bin/python" -c 'import sqlite3, sys
try:
    db = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
    sys.exit(0 if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] else 1)
except Exception:
    sys.exit(0)' "$VAR/auth.db"
}
# before the first start, so that the service starts once and is reachable at once; a user
# database with users means an update
if [ "$ASK" = 1 ] && ! has_user; then
  ask_first_user
  PASSWORD="" REPEATED=""
fi

mkdir -p "$UNIT_DIR"
FRESH=0
[ -e "$UNIT_DIR/confluxius.service" ] || FRESH=1
cp "$HERE/confluxius.service" "$UNIT_DIR/confluxius.service"
chmod 644 "$UNIT_DIR/confluxius.service"
if [ "$HAVE_SERVICE" = 0 ]; then
  echo "Dienst nicht eingerichtet (Testlauf)."
  install_wrapper
  exit 0
fi
"$SYSTEMCTL" daemon-reload
# only the first time: whoever switched the autostart off keeps it off on an update
if [ "$FRESH" = 1 ]; then
  "$SYSTEMCTL" enable confluxius > /dev/null 2>&1 || true
fi
# with Type=notify the restart itself waits for "ready" and fails when the platform stops early
"$SYSTEMCTL" restart confluxius || true
for _ in $(seq 1 "${CONFLUXIUS_WAIT_SECONDS:-20}"); do
  "$SYSTEMCTL" is-active --quiet confluxius && break
  sleep 1
done
if ! "$SYSTEMCTL" is-active --quiet confluxius; then
  journalctl -u confluxius -n 20 --no-pager || true
  [ -z "$BACKUP_DIR" ] || roll_back
  die "Der Dienst läuft nicht. Die letzten Meldungen stehen oben."
fi

if [ "$CHECK_WEB" = 1 ]; then
  # the platform also runs without its web part, for example when another program holds the port
  WEB=""
  for _ in $(seq 1 "${CONFLUXIUS_WEB_SECONDS:-15}"); do
    if web_answers; then
      WEB=ok
      break
    fi
    sleep 1
  done
  if [ -z "$WEB" ]; then
    journalctl -u confluxius -n 20 --no-pager || true
    # the old version was reachable and the new one is not: that is a failed update
    [ "$WEB_BEFORE" != ok ] || roll_back
    echo "Warnung: confluxius läuft, aber die Weboberfläche antwortet nicht auf Port 8470." >&2
    echo "Meistens belegt ein anderes Programm den Port (die Meldungen stehen oben)." >&2
    echo "Stellen Sie in $ETC/confluxius.yaml unter web: einen anderen port ein und starten Sie neu." >&2
  fi
fi

# the update worked: keep only the newest backups (a rolled-back update never gets here)
if [ -n "$BACKUP_DIR" ]; then
  UPDATE_DONE=1
  ls -d "$UPDATE_BACKUP"/pre-update-* 2> /dev/null |
    sed 's/.*-\([^-]*\)$/\1 &/' | sort | cut -d' ' -f2- |
    awk -v keep="${CONFLUXIUS_KEEP:-2}" '{a[NR] = $0} END {for (i = 1; i <= NR - keep; i++) print a[i]}' |
    while IFS= read -r old; do rm -rf "$old"; done
fi

install_wrapper

ADDRESS=$(hostname -I 2> /dev/null | awk '{print $1}')
echo
echo "confluxius läuft."
if [ -n "$CREATED" ]; then
  echo "Melden Sie sich als „$CREATED“ an: https://${ADDRESS:-<Adresse des Geräts>}:8470/"
  echo "Der Browser warnt einmal vor dem Zertifikat, das confluxius selbst erzeugt hat; den Fingerabdruck zeigt:"
  echo "  $AS_SERVICE CONFLUXIUS_CONFIG_DIR=$ETC CONFLUXIUS_DATA_DIR=$VAR $PREFIX/venv/bin/confluxius tls"
  exit 0
fi
if has_user; then
  echo "Aktualisiert; die Benutzer und Daten sind unverändert."
  echo "Melden Sie sich mit Ihrem bisherigen Benutzer an: https://${ADDRESS:-<Adresse des Geräts>}:8470/"
  echo "(der Browser warnt einmal vor dem Zertifikat, das confluxius selbst erzeugt)."
  exit 0
fi
echo "Die Ersteinrichtung geht auf diesem Rechner im Browser: http://127.0.0.1:8470/"
echo "Den Einmalcode dafür finden Sie in: $VAR/setup-code.txt"
echo "Ohne Bildschirm legen Sie den ersten Benutzer so an:"
echo "  $AS_SERVICE CONFLUXIUS_CONFIG_DIR=$ETC CONFLUXIUS_DATA_DIR=$VAR $PREFIX/venv/bin/confluxius auth setup --name admin"
echo "und starten dann neu: ${AS_ROOT}systemctl restart confluxius"
echo "Danach erreichen Sie die Oberfläche im Heimnetz unter https://${ADDRESS:-<Adresse des Geräts>}:8470/"
echo "(der Browser warnt einmal vor dem Zertifikat, das confluxius selbst erzeugt)."
echo "Vom PC aus einrichten, ohne Bildschirm am Gerät: Tragen Sie unter web: in $ETC/confluxius.yaml"
echo "  setup_from_network: true  ein und starten Sie neu; dann geht die Ersteinrichtung im Heimnetz."
