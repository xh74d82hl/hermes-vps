#!/usr/bin/env bash
# Install nightly encrypted restic backup of the agent's Hermes data to Backblaze B2.
# Needs /etc/hermes-backup.env (root:root 0600), created from backup.example.env.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$HERE/vars.env"
[ -f /etc/hermes-backup.env ] || { echo "create /etc/hermes-backup.env first (see backup.example.env)" >&2; exit 1; }
# DESTDIR renders the files into a throwaway tree instead of the system; the
# drift check (scripts/verify-deploy.sh) uses it to compare against what is
# actually installed without touching anything.
DESTDIR="${DESTDIR:-}"
if [ -z "$DESTDIR" ]; then
  # The backup and the monthly check wait for each other with --retry-lock, new in 0.16.
  FOUND="$(restic version 2>/dev/null | awk 'NR == 1 { print $2 }' || true)"
  if [ "$(printf '0.16\n%s\n' "${FOUND:-0}" | sort -V | head -n 1)" != 0.16 ]; then
    echo "restic 0.16 or later is needed, found ${FOUND:-none}. Nothing was changed." >&2
    echo "Install a newer one from https://github.com/restic/restic/releases and run this again." >&2
    exit 1
  fi
  chmod 600 /etc/hermes-backup.env
fi
OUT="$DESTDIR/usr/local/sbin/hermes-backup"
mkdir -p "$(dirname "$OUT")"

# Written aside and installed whole: truncating the live script would break a running backup.
GEN="$(mktemp)"
trap 'rm -f "$GEN"' EXIT
cat > "$GEN" <<EOF
#!/usr/bin/env bash
set -euo pipefail
umask 077  # the dumps hold the agent's memory and the ledger
set -a; . /etc/hermes-backup.env; set +a
# Dead-man's switch: a VPS that is off cannot send you a Telegram alert, so the backup
# checks in with an external service every night and SILENCE is the alarm.
# HEARTBEAT_URL is optional (Healthchecks.io style; the free tier allows 20 checks).
HEARTBEAT="\${HEARTBEAT_URL:-}"
hb() { [ -n "\$HEARTBEAT" ] && curl -fsS -m 10 --retry 2 "\$1" >/dev/null 2>&1 || true; }
hb "\$HEARTBEAT/start"
# EXIT, not ERR: a collected failure, a crash and a timeout all end here, exactly once.
trap '[ "\$?" -eq 0 ] || hb "\$HEARTBEAT/fail"' EXIT
trap 'exit 1' INT TERM
SRC="/home/$AGENT_USER/.hermes"
DUMP=/var/backups/hermes-dbs
mkdir -p "\$DUMP"; chmod 700 "\$DUMP"
# As the agent: opening a live database creates -wal and -shm files next to it, and root must not
# write below a home whose paths the agent controls. Root only receives the finished copy, and
# checks that before it counts. The timeout waits for a writer to finish.
dump() { # database
  sudo -u $AGENT_USER env HOME=/home/$AGENT_USER sh -c '
    set -eu
    umask 077
    copy="\$(mktemp "\$HOME/.hermes-dump.XXXXXX")"
    trap "rm -f \"\$copy\"" EXIT
    trap "exit 1" INT TERM
    sqlite3 "\$1" ".timeout 30000" ".backup \$copy" >&2
    cat "\$copy"
  ' sh "\$1"
}
# Consistent copies of live SQLite DBs (WAL-safe).
# NOTE: the copy gets a .dump suffix on purpose — the *.db exclude below would otherwise
# drop the dumps too, and you would back up the config but not the actual memory/state.
# Failures are collected, not fatal: one bad database must not cost the whole night.
failed=()
declare -A known=()
scan=ok
mapfile -d '' -t dbs < <(find "\$SRC" -name '*.db' -not -path '*/hermes-agent/*' -print0)
wait "\$!" || { scan=incomplete; failed+=("database scan"); }
new="\$DUMP/.new"
# Asked only of a file with something in it: sqlite3 would create a missing one.
tables() { if [ -s "\$1" ]; then sqlite3 "\$1" "SELECT count(*) FROM sqlite_master WHERE type='table';"; else echo 0; fi; }
for db in "\${dbs[@]}"; do
  name="\${db#\$SRC/}"
  out="\$DUMP/\$(echo "\$name" | tr '/' '_').dump"
  known["\$out"]=1
  check=""
  rm -f "\$new" "\$new"-*
  # .backup copies a damaged page and exits 0, so the copy must pass the drill's own check
  # before it replaces the last good one. An emptied database passes it too: hence the tables.
  # The rm drops the -wal/-shm of an interrupted sqlite3: beside a new dump they could spoil it.
  if dump "\$db" > "\$new" \\
    && check="\$(sqlite3 "\$new" 'PRAGMA integrity_check(1);' 2>&1)" && [ "\$check" = ok ] \\
    && { [ "\$(tables "\$new")" != 0 ] || [ "\$(tables "\$out")" = 0 ] \\
         || { check="it has no tables, and its last dump has some"; false; }; } \\
    && rm -f "\$out-wal" "\$out-shm" && mv -f "\$new" "\$out"; then
    continue
  fi
  [ -z "\$check" ] || echo "\$name: copy rejected: \${check//\$'\\n'/ }" >&2
  if [ -s "\$out" ]; then
    failed+=("database \$name (its dump is from an earlier night: \$(date -r "\$out" +%F))")
  else
    failed+=("database \$name (no earlier dump)")
  fi
done
rm -f "\$new" "\$new"-*
# The agent's work folder is optional: unlike a listed path, its absence is not a failure.
JOBS="/home/$AGENT_USER/jobs"
extra=()
[ ! -e "\$JOBS" ] || extra+=("\$JOBS")
for d in ${BACKUP_EXTRA_PATHS:-}; do
  if [ ! -e "\$d" ]; then failed+=("missing extra path \$d")
  # Listed as well, in any spelling: do not hand restic the same path twice.
  elif [ "\$(realpath -s -- "\$d")" != "\$JOBS" ]; then extra+=("\$d"); fi
done
# The monthly check locks the repository: wait for it instead of losing the night.
# A monthly check that was killed leaves its lock, which would block this run and every later one.
# Without options this removes only locks whose process is gone. If it fails, the backup says why.
restic unlock >/dev/null 2>&1 || true
if restic backup --retry-lock 30m \${RESTIC_EXTRA_ARGS:-} --tag hermes \\
  --exclude "\$SRC/hermes-agent" --exclude "\$SRC/tools" --exclude "\$SRC/installs" \\
  --exclude "\$SRC/logs" --exclude "\$SRC/cache" --exclude "\$SRC/image_cache" \\
  --exclude "\$SRC/audio_cache" \\
  --exclude '*.db' --exclude '*.db-wal' --exclude '*.db-shm' \\
  "\$SRC" "\$DUMP" "\${extra[@]}"; then
  # Drop dumps of deleted databases, but only after a full scan and once they are in a snapshot.
  if [ "\$scan" = ok ] && [ "\${#dbs[@]}" -gt 0 ]; then
    for old in "\$DUMP"/*.dump; do
      if [ -f "\$old" ] && [ -z "\${known["\$old"]:-}" ]; then
        echo "removing \$old: its database is gone"
        rm -f -- "\$old"
      fi
    done
  fi
else
  failed+=("restic (exit \$?)")
fi
if [ "\${#failed[@]}" -gt 0 ]; then
  echo "backup FAILED:\$(printf ' %s;' "\${failed[@]}")" >&2
  exit 1
fi
hb "\$HEARTBEAT"
EOF
install -m 700 "$GEN" "$OUT"

mkdir -p "$DESTDIR/etc/systemd/system"
cp "$HERE/systemd/hermes-backup.service" "$HERE/systemd/hermes-backup.timer" "$DESTDIR/etc/systemd/system/"

if [ -n "$DESTDIR" ]; then
  echo "rendered into $DESTDIR (no system changes)"
  exit 0
fi

systemctl daemon-reload
set -a; . /etc/hermes-backup.env; set +a
restic snapshots --no-lock >/dev/null 2>&1 || restic init
systemctl enable --now hermes-backup.timer
echo "Test now: sudo systemctl start hermes-backup.service && sudo bash -c 'set -a; . /etc/hermes-backup.env; set +a; restic snapshots'"
echo "SAVE RESTIC_PASSWORD in your password manager: without it the backup is unrecoverable."
if grep -q '^HEARTBEAT_URL=.' /etc/hermes-backup.env 2>/dev/null; then
  echo "Heartbeat: configured — silence from the external service now means the VPS is dead."
else
  echo "Heartbeat: not configured. A dead VPS cannot alert you; add HEARTBEAT_URL to"
  echo "           /etc/hermes-backup.env (see SETUP.md section 8) to close that hole."
fi
