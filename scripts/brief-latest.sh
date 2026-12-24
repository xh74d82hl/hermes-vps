#!/usr/bin/env bash
# Print the text of the most recent morning brief, ready to be rewritten for speech.
# Deterministic: the voice job should never have to work out which file to read.
set -uo pipefail

H="${HERMES_HOME:-$HOME/.hermes}"
[ -f "$H/cron/jobs.json" ] || exit 0

ID="$(python3 - "$H/cron/jobs.json" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1]))
except Exception:
    raise SystemExit(0)
jobs = data.get("jobs", []) if isinstance(data, dict) else data
for job in jobs:
    if job.get("name") == "morning-brief":
        print(job.get("id", ""))
        break
PY
)"
[ -n "$ID" ] || exit 0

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
