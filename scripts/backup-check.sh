#!/usr/bin/env bash
# Monthly: download the whole backup repository and verify every byte of it. The drill restores
# one snapshot; this also finds damage in the data only older snapshots use.
# Silent when all is well. A failure ends in the journal, and the unit's OnFailure sends it.
set -uo pipefail

ENVF="/etc/hermes-backup.env"
[ -r "$ENVF" ] || { echo "no $ENVF" >&2; exit 1; }
set -a; . "$ENVF"; set +a
export HOME=/root

# A run that was cut off leaves its lock behind, and one such lock blocks this check for good.
# Without options this removes only locks whose process is gone, never one in use. If it fails,
# the check below says why.
restic unlock >/dev/null 2>&1

# It takes the repository's exclusive lock, so give a backup that is still running time to finish.
SAID="$(restic check --read-data --retry-lock 15m 2>&1 | tail -n 15; exit "${PIPESTATUS[0]}")"
RC=$?
[ "$RC" -ne 0 ] || exit 0

# These lines go to the journal and to Telegram: remove every value of the credentials file, and
# a login inside the repository address. The address itself is what makes the error readable.
while IFS= read -r name; do
  value="${!name:-}"
  [ "$name" = RESTIC_REPOSITORY ] || [ "${#value}" -lt 8 ] || SAID="${SAID//"$value"/***}"
done < <(sed -nE 's/^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=.*/\2/p' "$ENVF")
{
  echo "restic check failed (exit $RC). Its last lines:"
  sed -E 's#//[^/@[:space:]]+@#//***@#g' <<< "$SAID"
} >&2
exit "$RC"
