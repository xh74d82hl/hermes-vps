#!/usr/bin/env bash
# Install the finance layer: one CLI that turns statement PDFs into a reconciled
# ledger, plus the skills for what lands in the Telegram chat: statements, other files, links.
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
. "$HERE/scripts/install-agent-files.sh"
cd /

log() { printf '\n==> %s\n' "$*"; }

log "Checking the skills for edits made on the box"
guard_skills finance intake link-librarian

log "CLI"
agent_dir 755 .hermes/scripts
agent_file 755 "$HERE/scripts/finance-ledger.py" .hermes/scripts/finance-ledger.py
echo "$AGENT_HOME/.hermes/scripts/finance-ledger.py"

log "Wrapper"
mkdir -p "$DESTDIR/usr/local/bin"
cat > "$DESTDIR/usr/local/bin/finance-ledger" <<EOF
#!/bin/sh
exec /usr/bin/env python3 "$AGENT_HOME/.hermes/scripts/finance-ledger.py" "\$@"
EOF
chmod 755 "$DESTDIR/usr/local/bin/finance-ledger"

log "Skills"
for skill in finance intake link-librarian; do
  agent_dir 755 "$SKILLS/$skill"
  agent_file 644 "$HERE/skills/$skill/SKILL.md" "$SKILLS/$skill/SKILL.md"
done

log "Monthly insights shim (cron --no-agent, zero tokens)"
SHIM="$(mktemp)"; trap 'rm -f "$SHIM"' EXIT
cat > "$SHIM" <<'EOF'
#!/bin/sh
# stdout is delivered verbatim by the cron job: no model involved
exec /usr/local/bin/finance-ledger insights
EOF
agent_file 755 "$SHIM" .hermes/scripts/finance-insights.sh
echo "$AGENT_HOME/.hermes/scripts/finance-insights.sh"

log "Data dir"
agent_dir 700 .hermes/finance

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
as_agent finance-ledger list 2>&1 | head -5 || true

cat <<EOF

Next:
 1. Export a statement PDF from your bank and send it to the Telegram bot.
 2. The agent imports it, reports period/rows/reconciled and attaches the dashboard.
 3. Data: $AGENT_HOME/.hermes/finance/finance.db · dashboard.html
EOF
