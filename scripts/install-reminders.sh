#!/usr/bin/env bash
# Install the reminders layer: one CLI, one skill, one cron job per reminder.
#
#   sudo ./scripts/install-reminders.sh
#
# Installs:
#   /home/<agent>/.local/bin/hermes-python           (finds the venv with the Google libraries)
#   /usr/local/bin/hermes-remind                     (shell wrapper: runs on the Google venv)
#   /home/<agent>/.hermes/scripts/hermes-remind.py   (the CLI + the fire path)
#   /home/<agent>/.hermes/scripts/brief-*.sh         (the voice brief)
#   /home/<agent>/.hermes/skills/productivity/{reminders,voice-brief}/SKILL.md
#
# Needs: the google-workspace skill already authenticated (SETUP.md section 5),
# ffmpeg + edge-tts only if you want --voice.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$HERE/vars.env"
AGENT_USER="${AGENT_USER:?}"
AGENT_HOME="/home/$AGENT_USER"
# DESTDIR renders the files into a throwaway tree and changes nothing else (verify-deploy.sh).
DESTDIR="${DESTDIR:+$(realpath -m "$DESTDIR")}"   # absolute, because of the cd
OUT="$DESTDIR$AGENT_HOME"   # where files are written; AGENT_HOME is what they refer to
cd /

log() { printf '\n==> %s\n' "$*"; }

log "Checking the skills for edits made on the box"
bash "$HERE/scripts/install-skill-guard.sh" "$OUT/.hermes/skills/productivity" reminders voice-brief

log "CLI"
# -T: a link to a directory planted at the destination is replaced, not followed.
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 755 "$OUT/.hermes/scripts"
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 755 \
  "$HERE/scripts/hermes-remind.py" "$OUT/.hermes/scripts/hermes-remind.py"
echo "$AGENT_HOME/.hermes/scripts/hermes-remind.py"

log "Wrapper (must run under the interpreter that has the Google libraries)"
PY="$AGENT_HOME/.local/bin/hermes-python"
# Parent too: install -d would leave a missing ~/.local owned by root.
[ -d "$OUT/.local/bin" ] || install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 755 \
  "$OUT/.local" "$OUT/.local/bin"
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 755 \
  "$HERE/examples/hermes-python" "$OUT/.local/bin/hermes-python"
mkdir -p "$DESTDIR/usr/local/bin"
# Run it, as the agent: being installed does not mean it finds a venv. A render assumes it does.
if [ -n "$DESTDIR" ] || sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" "$PY" -c '' 2>/dev/null; then
  cat > "$DESTDIR/usr/local/bin/hermes-remind" <<EOF
#!/bin/sh
exec "$PY" "$AGENT_HOME/.hermes/scripts/hermes-remind.py" "\$@"
EOF
  echo "using $PY"
else
  cat > "$DESTDIR/usr/local/bin/hermes-remind" <<EOF
#!/bin/sh
# no venv with the Google libraries: Calendar/Tasks mirrors will fail, Telegram reminders still work
exec /usr/bin/env python3 "$AGENT_HOME/.hermes/scripts/hermes-remind.py" "\$@"
EOF
  echo "WARN: $PY finds no Google venv — installed with system python3 (no Google mirror)" >&2
fi
chmod 755 "$DESTDIR/usr/local/bin/hermes-remind"

log "Skill"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 755 "$OUT/.hermes/skills/productivity/reminders"
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 644 \
  "$HERE/skills/reminders/SKILL.md" "$OUT/.hermes/skills/productivity/reminders/SKILL.md"
echo "$AGENT_HOME/.hermes/skills/productivity/reminders/SKILL.md"

log "Per-reminder wrapper dir"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 700 "$OUT/.hermes/scripts/reminders"

log "Voice brief"
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 755 \
  "$HERE/scripts/brief-speak.sh" "$OUT/.hermes/scripts/brief-speak.sh"
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 755 \
  "$HERE/scripts/brief-latest.sh" "$OUT/.hermes/scripts/brief-latest.sh"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 755 "$OUT/.hermes/skills/productivity/voice-brief"
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 644 \
  "$HERE/skills/voice-brief/SKILL.md" "$OUT/.hermes/skills/productivity/voice-brief/SKILL.md"
echo "$AGENT_HOME/.hermes/scripts/brief-speak.sh"

if [ -n "$DESTDIR" ]; then
  echo "rendered into $DESTDIR (no system changes)"
  exit 0
fi

log "Check"
sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" hermes-remind list || true
sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" hermes-remind --help >/dev/null && echo "CLI ok"

cat <<EOF

Next:
 1. Ask the agent: "ricordami di <cosa> domani alle 9"  (it should ask/confirm first)
 2. Check:  sudo -u $AGENT_USER env HOME=$AGENT_HOME hermes-remind list
 3. The job is visible with: hermes cron list   (name remind:r-xxxx)
 4. A reminder whose time passes while the gateway is down fires late, not never.
EOF
