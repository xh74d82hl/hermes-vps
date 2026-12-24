#!/usr/bin/env bash
# Install the ops checks: weekly health digest, daily resource guard, quarterly restore
# drill, five-minute gateway watch. All root, all independent of the Hermes gateway.
#
#   sudo ./scripts/install-ops.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# DESTDIR renders the files into a throwaway tree and changes nothing else (verify-deploy.sh).
DESTDIR="${DESTDIR:+$(realpath -m "$DESTDIR")}"   # absolute, because of the cd
UNITS="$DESTDIR/etc/systemd/system"
SBIN="$DESTDIR/usr/local/sbin"
cd /

log() { printf '\n==> %s\n' "$*"; }

log "Scripts"
mkdir -p "$SBIN" "$UNITS"
install -m 700 "$HERE/scripts/notify.sh"        "$SBIN/hermes-notify"
install -m 700 "$HERE/scripts/health-digest.sh" "$SBIN/hermes-health-digest"
install -m 700 "$HERE/scripts/resource-guard.sh" "$SBIN/hermes-resource-guard"
install -m 700 "$HERE/scripts/restore-drill.sh" "$SBIN/hermes-restore-drill"
install -m 700 "$HERE/scripts/gateway-watch.sh" "$SBIN/hermes-gateway-watch"
ls -l "$SBIN/hermes-notify" "$SBIN/hermes-health-digest" \
      "$SBIN/hermes-resource-guard" "$SBIN/hermes-restore-drill" "$SBIN/hermes-gateway-watch"

log "Units"
install -m 644 "$HERE/systemd/hermes-health.service"       "$UNITS/"
install -m 644 "$HERE/systemd/hermes-health.timer"         "$UNITS/"
install -m 644 "$HERE/systemd/hermes-guard.service"        "$UNITS/"
install -m 644 "$HERE/systemd/hermes-guard.timer"          "$UNITS/"
install -m 644 "$HERE/systemd/hermes-drill.service"        "$UNITS/"
install -m 644 "$HERE/systemd/hermes-drill.timer"          "$UNITS/"
install -m 644 "$HERE/systemd/hermes-gateway-watch.service" "$UNITS/"
install -m 644 "$HERE/systemd/hermes-gateway-watch.timer"  "$UNITS/"

if [ -n "$DESTDIR" ]; then
  echo "rendered into $DESTDIR (no system changes)"
  exit 0
fi

systemctl daemon-reload
systemctl enable --now hermes-health.timer hermes-guard.timer hermes-drill.timer hermes-gateway-watch.timer

log "Next runs"
systemctl list-timers --all 'hermes-*' --no-pager | sed -n '1,7p'

cat <<'EOF'

Test now (the first and the last send one Telegram message):
  sudo systemctl start hermes-health.service
  sudo systemctl start hermes-guard.service   # silent unless a threshold is crossed
  sudo systemctl start hermes-gateway-watch.service   # silent while the gateway is up
  sudo systemctl start hermes-drill.service
EOF
