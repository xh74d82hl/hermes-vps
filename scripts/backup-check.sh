#!/usr/bin/env bash
# Monthly: download the whole backup repository and verify every byte of it. The drill restores
# one snapshot; this also finds damage in the data only older snapshots use.
# Silent when all is well. A failure ends in the journal, and the unit's OnFailure sends it.
set -uo pipefail

ENVF="/etc/hermes-backup.env"
[ -r "$ENVF" ] || { echo "no $ENVF" >&2; exit 1; }
set -a; . "$ENVF"; set +a
export HOME=/root
STATE="${STATE_DIRECTORY:-/var/lib/hermes-backup-check}"   # root only, like the credentials

# A run that was cut off leaves its lock behind, and one such lock blocks this check for good.
# Without options this removes only locks whose process is gone, never one in use. If it fails,
# the check below says why.
restic unlock >/dev/null 2>&1

# It takes the repository's exclusive lock, so give a backup that is still running time to finish.
# Its output goes to a file: the unit's time limit ends every process, and a pipe would lose it.
how="failed"
trap 'rm -f "$STATE/output"' EXIT   # it may quote a credential
trap 'how="stopped, probably by the time limit of the unit"' TERM
restic check --read-data --retry-lock 15m > "$STATE/output" 2>&1
RC=$?
if [ "$RC" -eq 0 ]; then
  date +%s > "$STATE/last-good"   # for doctor.sh: a check that never runs does not fail either
  exit
fi
SAID="$(tail -n 15 "$STATE/output")"

# These lines go to the journal and to Telegram: remove every value of the credentials file, and
# a login inside the repository address. The address itself is what makes the error readable.
while IFS= read -r name; do
  value="${!name:-}"
  [ "$name" = RESTIC_REPOSITORY ] || [ "${#value}" -lt 8 ] || SAID="${SAID//"$value"/***}"
done < <(sed -nE 's/^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=.*/\2/p' "$ENVF")
{
  echo "restic check $how (exit $RC). Its last lines:"
  sed -E 's#//[^/[:space:]]+@#//***@#g' <<< "$SAID"
} >&2
exit "$RC"
