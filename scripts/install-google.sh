#!/usr/bin/env bash
# Install our copy of the Google skill: narrower OAuth scopes than the stock one, plus Google Tasks.
# It writes only its own files: the token and the client secret in ~/.hermes, and anything else
# kept in the skill folder, stay as they are.
#
#   sudo ./scripts/install-google.sh
#
# Needs: hermes-python, to run the scripts (SETUP.md section 5).
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$HERE/vars.env"
AGENT_USER="${AGENT_USER:?}"
AGENT_HOME="/home/$AGENT_USER"
# DESTDIR renders the files into a throwaway tree and changes nothing else (verify-deploy.sh).
DESTDIR="${DESTDIR:+$(realpath -m "$DESTDIR")}"   # absolute, because of the cd
. "$HERE/scripts/install-agent-files.sh"
SKILL="$SKILLS/google-workspace"
cd /

log() { printf '\n==> %s\n' "$*"; }

log "Checking the skill for edits made on the box"
guard_skills google-workspace

log "Skill"
SRC="$HERE/skills/google-workspace"
agent_dir 755 "$SKILL" "$SKILL/references" "$SKILL/scripts"
# Helpers (_*.py) first: a job that starts meanwhile must not import one that is not there yet.
for file in "$SRC"/SKILL.md "$SRC"/references/*.md "$SRC"/scripts/_*.py "$SRC"/scripts/[!_]*.py; do
  mode=644; [ ! -x "$file" ] || mode=755
  agent_file "$mode" "$file" "$SKILL/${file#"$SRC/"}"
done
echo "$AGENT_HOME/$SKILL"

if [ -n "$DESTDIR" ]; then
  echo "rendered into $DESTDIR (no system changes)"
  exit 0
fi

log "Check"
# --help loads the script and its helpers, and never opens the token.
as_agent "$AGENT_HOME/.local/bin/hermes-python" "$AGENT_HOME/$SKILL/scripts/google_api.py" --help >/dev/null \
  && echo "CLI ok" || echo "WARN: hermes-python cannot run it yet (SETUP.md section 5, step 5)" >&2

cat <<EOF

Next, only if Google is not authorized yet: SETUP.md section 5, from step 6.
EOF
