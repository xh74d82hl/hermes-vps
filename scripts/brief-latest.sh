#!/usr/bin/env bash
# Print the text of the most recent morning brief, ready to be rewritten for speech.
# Deterministic: the voice job should never have to work out which file to read.
set -uo pipefail

H="${HERMES_HOME:-$HOME/.hermes}"

# No text and exit 0 means an empty brief, so a job that cannot be found must fail instead.
ID="$(python3 - "$H/cron/jobs.json" <<'PY'
import json, sys
path = sys.argv[1]
try:
    data = json.load(open(path))
    jobs = data["jobs"] if isinstance(data, dict) else data
    ids = [job.get("id") for job in jobs if job.get("name") == "morning-brief"]
except Exception as exc:
    raise SystemExit(f"brief-latest: cannot read {path}: {exc!r}")
if not ids or not ids[0]:
    raise SystemExit(f"brief-latest: no job called morning-brief in {path}")
print(ids[0])
PY
)" || exit 1

F="$(ls -t "$H/cron/output/$ID"/*.md 2>/dev/null | head -1)"

# Yesterday's brief read aloud as today's sounds like success. Same rule as brief-speak.sh.
TODAY="$(TZ=Europe/Rome date +%F)"
SRC_DAY="$(TZ=Europe/Rome date -r "$F" +%F 2>/dev/null || echo missing)"
if [ "$SRC_DAY" != "$TODAY" ]; then
  echo "brief-latest: ${F:-the brief} is dated $SRC_DAY, not today ($TODAY) — refusing a stale brief" >&2
  exit 1
fi
# A failed run is archived too, with an error instead of a response.
if ! grep -q '^## Response' "$F"; then
  echo "brief-latest: $F has no response — the morning brief run failed" >&2
  exit 1
fi

# Last heading wins, same rule as Hermes' own archive parser: a prompt that quotes
# "## Response" must never masquerade as the answer.
TEXT="$(awk '/^## Response/{buf=""; seen=1; next} seen{buf=buf $0 "\n"} END{printf "%s", buf}' "$F" \
  | grep -v '^MEDIA:' \
  | sed '/^[[:space:]]*$/d' \
  | head -60)"
# The caller reads the exit code: an empty brief is 0, and so is one cut by head.
[ -z "$TEXT" ] || printf '%s\n' "$TEXT"
