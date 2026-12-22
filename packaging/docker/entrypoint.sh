#!/bin/bash
# Start of the confluxius container.
# Writes the start configuration once, then starts confluxius. Started as root (the default), it
# first hands the three folders to the account confluxius (UID 1000) and leaves root with
# setpriv, without any capability: confluxius itself never runs as root. Started with another
# user (`user:` in compose.yaml), it only checks that the folders are writable.
# Sourced with CONFLUXIUS_ENTRYPOINT_LIB=1 it only defines its functions (for the tests).
set -eu

CONFIG=${CONFLUXIUS_CONFIG_DIR:-/config}
DATA=${CONFLUXIUS_DATA_DIR:-/data}
BACKUP=${CONFLUXIUS_BACKUP_DIR:-/backups}
DEVICES=${CONFLUXIUS_DEVICES_GLOB:-/dev/ttyUSB* /dev/ttyACM* /dev/ttyAMA* /dev/ttyS*}
RUN=${CONFLUXIUS_EXEC:-/opt/confluxius/venv/bin/python -m confluxius}
SERVICE_UID=1000
SERVICE_GID=1000

fail() {
  echo "confluxius: $*" >&2
  exit 1
}

# the numeric groups of the serial devices handed in, comma separated, each once: the group may
# exist on the host only, so names would not do. The root group is never handed on; a device
# whose group may not read and write is named on stderr, since confluxius cannot open it then.
device_groups() {
  local gids="" device gid mode
  for device in $DEVICES; do
    [ -e "$device" ] || continue
    gid=$(stat -c %g "$device")
    mode=$(stat -c %A "$device")
    if [ "$gid" = 0 ] || [ "${mode:4:2}" != rw ]; then
      echo "confluxius: Warnung: Die Gruppe von $device darf das Gerät nicht lesen und" \
        "schreiben (Rechte $mode, Gruppe $gid); confluxius kann es so nicht öffnen. Geben Sie" \
        "der Gruppe des Geräts auf dem Rechner Lese- und Schreibrechte." >&2
      continue
    fi
    case ",$gids," in
      *",$gid,"*) ;;
      *) gids="${gids:+$gids,}$gid" ;;
    esac
  done
  printf '%s' "$gids"
}

write_start_config() {
  [ -e "$CONFIG/confluxius.yaml" ] && return 0
  # a refusal (read-only mount, NFS with root_squash) ends in a message, not in a bare shell error
  printf '%s\n' \
    "# Startdatei von confluxius im Container. Weitere Einstellungen siehe docs/admin/docker.md." \
    "# Bis der erste Benutzer angelegt ist, bedient die Oberfläche im Netz nur die Einrichtung" \
    "# (mit dem Einmalcode aus dem Protokoll des Containers)." \
    "web:" \
    "  host: 0.0.0.0" \
    "  setup_from_network: true" 2> /dev/null > "$CONFIG/confluxius.yaml" ||
    fail "Die Startdatei $CONFIG/confluxius.yaml lässt sich nicht schreiben (UID $(id -u))." \
      "Geben Sie dem Ordner auf dem Rechner Schreibrechte, bei NFS auch für root (kein root_squash)."
}

# $1: the UID named in the message; the rest: how to run `test -w` as that user
check_writable() {
  local uid=$1 folder
  shift
  for folder in "$CONFIG" "$DATA" "$BACKUP"; do
    "$@" test -w "$folder" || fail "Der Ordner $folder ist für confluxius (UID $uid) nicht" \
      "beschreibbar. Geben Sie dieser UID auf dem Host Schreibrechte auf den Ordner, oder" \
      "starten Sie den Container ohne 'user:' in compose.yaml, dann übergibt er die Ordner selbst."
  done
}

if [ "${CONFLUXIUS_ENTRYPOINT_LIB:-}" = 1 ]; then
  return 0
fi

if [ "$(id -u)" = 0 ]; then
  as_service=(setpriv --reuid="$SERVICE_UID" --regid="$SERVICE_GID" --clear-groups)
  write_start_config
  for folder in "$CONFIG" "$DATA" "$BACKUP"; do
    # only what is not the service's yet, so that a restart does not touch every data file;
    # a refusal (ACLs of a NAS share) ends in the message of check_writable
    find "$folder" \( ! -user "$SERVICE_UID" -o ! -group "$SERVICE_GID" \) \
      -exec chown -h "$SERVICE_UID:$SERVICE_GID" {} + 2> /dev/null || true
    chmod 750 "$folder" 2> /dev/null || true
  done
  check_writable "$SERVICE_UID" "${as_service[@]}"
  groups=$(device_groups)
  if [ -n "$groups" ]; then
    group_option=(--groups="$groups")
  else
    group_option=(--clear-groups)
  fi
  # shellcheck disable=SC2086 # RUN is a command line
  exec setpriv --reuid="$SERVICE_UID" --regid="$SERVICE_GID" "${group_option[@]}" \
    --inh-caps=-all --bounding-set=-all $RUN
fi

check_writable "$(id -u)" env
write_start_config
# shellcheck disable=SC2086 # RUN is a command line
exec $RUN
