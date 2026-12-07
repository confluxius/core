#!/bin/bash
# Removes confluxius (service and program). Configuration, data and backups stay unless --purge
# is given.
set -eu

PREFIX=${CONFLUXIUS_PREFIX:-/opt/confluxius}
ETC=${CONFLUXIUS_ETC:-/etc/confluxius}
VAR=${CONFLUXIUS_VAR:-/var/lib/confluxius}
BACKUP=${CONFLUXIUS_BACKUP:-/var/backups/confluxius}
UPDATE_BACKUP=${CONFLUXIUS_UPDATE_BACKUP:-/var/backups/confluxius-update}
UNIT_DIR=${CONFLUXIUS_UNIT_DIR:-/etc/systemd/system}
BIN_DIR=${CONFLUXIUS_BIN_DIR:-/usr/local/bin}
SKIP=${CONFLUXIUS_SKIP_SERVICE:-0}

if [ "$SKIP" != 1 ] && [ "$(id -u)" != 0 ]; then
  echo "Fehler: Bitte mit Administratorrechten starten: sudo ./uninstall.sh" >&2
  exit 1
fi

if [ "$SKIP" != 1 ]; then
  systemctl disable --now confluxius > /dev/null 2>&1 || true
fi
rm -f "$UNIT_DIR/confluxius.service"
if [ "$SKIP" != 1 ]; then
  systemctl daemon-reload
fi
rm -rf "$PREFIX"
rm -f "$BIN_DIR/confluxius-update"

if [ "${1:-}" = "--purge" ]; then
  rm -rf "$ETC" "$VAR" "$BACKUP" "$UPDATE_BACKUP"
  if [ "$SKIP" != 1 ]; then
    userdel confluxius > /dev/null 2>&1 || true
  fi
  echo "confluxius wurde samt Konfiguration, Daten und Sicherungen entfernt."
else
  echo "confluxius wurde entfernt. Konfiguration ($ETC), Daten ($VAR), Sicherungen ($BACKUP) und Update-Sicherungen ($UPDATE_BACKUP) bleiben erhalten."
  echo "Mit ./uninstall.sh --purge entfernen Sie auch diese."
fi
