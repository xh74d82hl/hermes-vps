#!/usr/bin/env bash
# Quarterly restore drill: a backup nobody restores is a hope, not a backup.
# Restores the newest snapshot into a temp dir, verifies the config and every SQLite
# dump, reports one line, then deletes everything.
set -uo pipefail

ENVF="/etc/hermes-backup.env"
[ -r "$ENVF" ] || { echo "no $ENVF" >&2; exit 1; }
# shellcheck disable=SC1090
set -a; . "$ENVF"; set +a
export HOME=/root

TMP="$(mktemp -d /tmp/hermes-drill.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
trap 'exit 1' INT TERM  # the start timeout sends TERM: still remove the restored secrets

# On stdout too, so the journal has the verdict even when the message is not delivered.
note() { printf '%s\n' "$*"; printf '%s\n' "$*" | /usr/local/sbin/hermes-notify; }

# --no-lock: nothing here ever prunes, so reading is safe, and a lock left behind stops nothing.
if ! restic snapshots --no-lock --latest 1 >/dev/null 2>&1; then
  note "Drill di ripristino FALLITO: il repository non risponde."
  exit 1
fi

if ! restic restore latest --target "$TMP" --quiet --no-lock; then
  note "Drill di ripristino FALLITO: restore non riuscito."
  exit 1
fi

FILES="$(find "$TMP" -type f | wc -l)"
CONFIG="$(find "$TMP" -name config.yaml -path '*/.hermes/*' | head -1)"
mapfile -d '' -t DUMPS < <(find "$TMP" -type f -name '*.dump' -print0)
STATE=""
FINANCE=""
problems=()

[ -n "$CONFIG" ] && [ -s "$CONFIG" ] || problems+=("config.yaml mancante")
for dump in "${DUMPS[@]}"; do
  name="$(basename "$dump")"
  case "$name" in
    state.db*.dump) STATE="$dump" ;;
    finance_finance.db.dump) FINANCE="$dump" ;;
  esac
  # sqlite reads an empty file as a valid empty database, so check the size first.
  [ -s "$dump" ] || { problems+=("$name vuoto"); continue; }
  INTEG="$(sqlite3 "$dump" 'PRAGMA integrity_check;' 2>&1 | head -1)"
  [ "$INTEG" = "ok" ] || problems+=("integrity_check di $name: $INTEG")
done
if [ "${#DUMPS[@]}" -eq 0 ]; then
  problems+=("nessun dump del database")
elif [ -z "$STATE" ]; then
  problems+=("dump di state.db mancante")
else
  TABLES="$(sqlite3 "$STATE" "SELECT count(*) FROM sqlite_master WHERE type='table';" 2>/dev/null)"
  case "${TABLES:-}" in
    ''|*[!0-9]*) problems+=("sqlite3 non ha risposto sul dump") ;;
    *) [ "$TABLES" -ge 10 ] || problems+=("solo ${TABLES} tabelle nel dump") ;;
  esac
fi
# The ledger is excluded as a live file, so without its dump it is not in the backup at all.
if [ -n "$(find "$TMP" -type d -path '*/.hermes/finance')" ] && [ -z "$FINANCE" ]; then
  problems+=("dump di finance.db mancante")
fi

if [ "${#problems[@]}" -eq 0 ]; then
  note "Drill di ripristino ok: ${FILES} file ripristinati, config.yaml presente, ${#DUMPS[@]} database integri (state.db: ${TABLES} tabelle)."
else
  note "Drill di ripristino FALLITO: $(printf '%s; ' "${problems[@]}")"
  exit 1
fi
