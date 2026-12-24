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
SKILLS="$AGENT_HOME/.hermes/skills/productivity"

log() { printf '\n==> %s\n' "$*"; }

log "Checking the skill for edits made on the box"
bash "$HERE/scripts/install-skill-guard.sh" "$DESTDIR$SKILLS" google-workspace

log "Skill"
cd "$HERE/skills/google-workspace"
OUT="$DESTDIR$SKILLS/google-workspace"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 755 "$OUT" "$OUT/references" "$OUT/scripts"
# Helpers (_*.py) first: a job that starts meanwhile must not import one that is not there yet.
for file in SKILL.md references/*.md scripts/_*.py scripts/[!_]*.py; do
  mode=644; [ ! -x "$file" ] || mode=755
  # -T: a link to a directory planted at the destination is replaced, not followed.
  install -T -o "$AGENT_USER" -g "$AGENT_USER" -m "$mode" "$file" "$OUT/$file"
done
echo "$SKILLS/google-workspace"

if [ -n "$DESTDIR" ]; then
  echo "rendered into $DESTDIR (no system changes)"
  exit 0
fi

log "Check"
cd /   # neutral cwd: the agent user cannot read the admin's home
# --help loads the script and its helpers, and never opens the token.
sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" "$AGENT_HOME/.local/bin/hermes-python" \
  "$SKILLS/google-workspace/scripts/google_api.py" --help >/dev/null \
  && echo "CLI ok" || echo "WARN: hermes-python cannot run it yet (SETUP.md section 5, step 5)" >&2

cat <<EOF

Next, only if Google is not authorized yet: SETUP.md section 5, from step 6.
EOF
