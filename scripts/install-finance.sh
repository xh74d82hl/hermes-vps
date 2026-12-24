#!/usr/bin/env bash
# Install the finance layer: one CLI that turns statement PDFs into a reconciled
# ledger, plus the skill that fires it when a PDF lands in the Telegram chat.
#
#   sudo ./scripts/install-finance.sh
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
bash "$HERE/scripts/install-skill-guard.sh" "$OUT/.hermes/skills/productivity" finance intake

log "CLI"
# -T: a link to a directory planted at the destination is replaced, not followed.
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 755 "$OUT/.hermes/scripts"
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 755 \
  "$HERE/scripts/finance-ledger.py" "$OUT/.hermes/scripts/finance-ledger.py"
echo "$AGENT_HOME/.hermes/scripts/finance-ledger.py"

log "Wrapper"
mkdir -p "$DESTDIR/usr/local/bin"
cat > "$DESTDIR/usr/local/bin/finance-ledger" <<EOF
#!/bin/sh
exec /usr/bin/env python3 "$AGENT_HOME/.hermes/scripts/finance-ledger.py" "\$@"
EOF
chmod 755 "$DESTDIR/usr/local/bin/finance-ledger"

log "Skills"
for skill in finance intake; do
  install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 755 "$OUT/.hermes/skills/productivity/$skill"
  install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 644 \
    "$HERE/skills/$skill/SKILL.md" "$OUT/.hermes/skills/productivity/$skill/SKILL.md"
done

log "Monthly insights shim (cron --no-agent, zero tokens)"
# Rendered elsewhere first: the agent owns that directory, and a redirect run by root would
# follow a symlink planted there.
SHIM="$(mktemp)"; trap 'rm -f "$SHIM"' EXIT
cat > "$SHIM" <<'EOF'
#!/bin/sh
# stdout is delivered verbatim by the cron job: no model involved
exec /usr/local/bin/finance-ledger insights
EOF
install -T -o "$AGENT_USER" -g "$AGENT_USER" -m 755 \
  "$SHIM" "$OUT/.hermes/scripts/finance-insights.sh"
echo "$AGENT_HOME/.hermes/scripts/finance-insights.sh"

log "Data dir"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 700 "$OUT/.hermes/finance"

log "Weekly bank sync (systemd, no model)"
mkdir -p "$DESTDIR/etc/systemd/system"
install -m 644 "$HERE/systemd/hermes-bank-sync.service" "$DESTDIR/etc/systemd/system/"
install -m 644 "$HERE/systemd/hermes-bank-sync.timer" "$DESTDIR/etc/systemd/system/"

if [ -n "$DESTDIR" ]; then
  echo "rendered into $DESTDIR (no system changes)"
  exit 0
fi

systemctl daemon-reload
systemctl enable --now hermes-bank-sync.timer
systemctl list-timers hermes-bank-sync.timer --no-pager | sed -n '2p'

log "Dependencies"
command -v pdftotext >/dev/null 2>&1 && echo "pdftotext ok" || echo "WARN: install poppler-utils (pdftotext)" >&2

log "Check"
sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" finance-ledger list 2>&1 | head -5 || true

cat <<EOF

Next:
 1. Export a statement PDF from your bank and send it to the Telegram bot.
 2. The agent imports it, reports period/rows/reconciled and attaches the dashboard.
 3. Data: $AGENT_HOME/.hermes/finance/finance.db · dashboard.html
EOF
